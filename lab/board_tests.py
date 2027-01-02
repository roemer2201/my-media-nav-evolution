"""Firmware-free checks for the optional native board build, plus local 9.1.3."""

import os
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import unicorn as uc
from unicorn import mips_const as reg

sys.path.insert(0, str(Path(__file__).resolve().parent))
from board import BOARD, MAC, PSC3, PSC_MILESTONE, StartupBoard
from kernel import KSEG0
from main import boot, firmware_files


# A guest that refreshes its display every 200000 instructions for about two seconds.
SUSPEND = """
import struct, sys, time
sys.path.insert(0, sys.argv[1])
import unicorn as uc
from desktop import DesktopBoard
cpu = uc.Uc(uc.UC_ARCH_MIPS, uc.UC_MODE_MIPS32)
cpu.mem_map(0, 0x100000)
stop = []
board = DesktopBoard(cpu, stop, None, lambda pixels, buttons: True)
cpu.mem_write(0x180, struct.pack("<8I", 0x3c08b060, 0x3c090001, 0x2529ffff, 0x1520fffe, 0,
                                 0xad00000c, 0x1000fffa, 0))
end = time.monotonic() + 3
def refresh(machine, *_):
    if not board.ticks:
        print("running", flush=True)
    board.ticks = board.ticks % 3200 + 32
    board.refresh(machine)
    if time.monotonic() > end:
        machine.emu_stop()
cpu.hook_add(uc.UC_HOOK_MEM_WRITE, refresh, begin=0x1060000c, end=0x1060000f)
board.run_interactive(cpu, 0x80000180, 1 << 40, stall_seconds=1)
print(stop)
"""


def words(*instructions):
    return struct.pack(f"<{len(instructions)}I", *instructions)


class BoardTests(unittest.TestCase):
    def setUp(self):
        self.cpu = uc.Uc(uc.UC_ARCH_MIPS, uc.UC_MODE_MIPS32 | uc.UC_MODE_LITTLE_ENDIAN)
        self.cpu.ctl_set_cpu_model(reg.UC_CPU_MIPS32_74KF)
        self.cpu.mem_map(0, 0x4000)
        self.cpu.reg_write(reg.UC_MIPS_REG_CP0_STATUS, 0)
        self.cpu.reg_write(reg.UC_MIPS_REG_T0, 0xc0004000)
        self.stop = []
        self.board = StartupBoard(self.cpu, self.stop)

    def execute(self, *code):
        self.cpu.mem_write(0x1000, words(*code))
        self.cpu.emu_start(KSEG0 + 0x1000, KSEG0 + 0x1000 + 4 * len(code),
                           timeout=1_000_000, count=128)

    def install_handler(self, vector=0):
        self.cpu.mem_write(vector, words(
            0x40106800, 0x40117000, 0x40124000,  # s0..s2 = Cause, EPC, BadVAddr
            0x241a009f, 0x409a1000,              # EntryLo0: valid writable PA 0x2000
            0x40801800, 0x42000002, 0x42000018))  # clear EntryLo1, tlbwi, eret

    def check_return(self, cause, epc, bad=0xc0004000):
        self.assertEqual(self.cpu.reg_read(reg.UC_MIPS_REG_S0) & 0x8000007c, cause)
        self.assertEqual(self.cpu.reg_read(reg.UC_MIPS_REG_S1), epc)
        self.assertEqual(self.cpu.reg_read(reg.UC_MIPS_REG_S2), bad)
        self.assertEqual(self.cpu.reg_read(reg.UC_MIPS_REG_CP0_STATUS) & 2, 0)

    def test_tlb_size_and_load(self):
        self.install_handler()
        self.cpu.mem_write(0x2000, words(123))
        self.execute(0x40098001, 0x8d0a0000)  # mfc0 t1, Config1 / lw t2, 0(t0)
        self.assertEqual((self.cpu.reg_read(reg.UC_MIPS_REG_T1) >> 25) & 63, 31)
        self.check_return(2 << 2, KSEG0 + 0x1004)
        self.assertEqual(self.cpu.reg_read(reg.UC_MIPS_REG_T2), 123)

    def test_store_in_branch_delay_slot(self):
        self.install_handler()
        self.execute(0x2409002a, 0x10000002, 0xad090000, 0x24090000, 0x8d0a0000)
        self.check_return(0x80000000 | (3 << 2), KSEG0 + 0x1004)
        self.assertEqual(self.cpu.mem_read(0x2000, 4), words(42))
        self.assertEqual(self.cpu.reg_read(reg.UC_MIPS_REG_T1), 42)
        self.assertEqual(self.cpu.reg_read(reg.UC_MIPS_REG_T2), 42)

    def test_hooked_store_in_jalr_delay_slot(self):
        # A memory hook synchronises PC in the delay slot. The next block
        # must not treat the first instruction of the callee as a second slot.
        self.cpu.reg_write(reg.UC_MIPS_REG_T0, KSEG0 + 0x2000)
        self.cpu.reg_write(reg.UC_MIPS_REG_T1, KSEG0 + PSC3)
        self.cpu.mem_write(0x2000, words(0x24420001, 0x03e00008, 0))  # v0++ / jr ra / nop
        self.execute(0x240a0005, 0x0100f809, 0xad2a0000, 0)  # jalr t0 / sw t2, 0(t1)
        self.assertTrue(self.board.smbus)
        self.assertEqual(self.cpu.reg_read(reg.UC_MIPS_REG_V0), 1)

    def test_instruction_fetch(self):
        self.install_handler()
        self.cpu.mem_write(0x2000, words(0x2402002a, 0x03e00008, 0))  # return 42
        self.execute(0x0100f809, 0, 0)  # jalr t0 / nop / nop
        self.check_return(2 << 2, 0xc0004000)
        self.assertEqual(self.cpu.reg_read(reg.UC_MIPS_REG_V0), 42)

    def test_invalid_entry_uses_general_vector(self):
        self.install_handler(0x180)
        self.execute(0x40885000, 0x40801000, 0x42000002, 0x8d090000)
        self.check_return(2 << 2, KSEG0 + 0x100c)

    def test_count_and_external_interrupt(self):
        from desktop import TICKS
        self.cpu.mem_write(0x180, words(0x40106800, 0x40117000, 0x42000018))
        self.cpu.reg_write(reg.UC_MIPS_REG_CP0_STATUS, 0x401)
        self.cpu.reg_write(TICKS, 8)
        # Read Count twice and repeatedly branch until the interrupt fires.
        self.execute(0x40094800, 0x400a4800, 0x1000fffe, 0, 0)
        self.assertGreater(self.cpu.reg_read(reg.UC_MIPS_REG_T2), self.cpu.reg_read(reg.UC_MIPS_REG_T1))
        self.assertTrue(self.cpu.reg_read(reg.UC_MIPS_REG_S0) & 0x400)
        self.assertGreater(self.cpu.reg_read(TICKS), 0)

    def timer(self, period, *code):
        """Prepare a fresh machine whose handler only acknowledges the timer."""
        from desktop import TICKS
        self.setUp()
        self.cpu.mem_map(0x10200000, 4096)
        self.cpu.hook_add(uc.UC_HOOK_MEM_READ, lambda cpu, *_: cpu.reg_write(TICKS, period),
                          begin=0x10200030, end=0x10200033)
        self.cpu.mem_write(0x180, words(0x3c1ab020, 0x8f5b0030, 0x42000018))  # lui k0 / lw k1 / eret
        self.cpu.mem_write(0x1000, words(*code))
        self.cpu.reg_write(reg.UC_MIPS_REG_CP0_STATUS, 0x401)
        self.cpu.reg_write(TICKS, period)
        return lambda: self.cpu.reg_read(TICKS)

    def test_timer_interrupts_chained_loops(self):
        # Guest code can loop in translated blocks without a memory hook,
        # system call or exception. The timer must still get through.
        for name, code in {"spin": (0x1000ffff, 0),
                           "wait for flag": (0x3c088000, 0x8d093000, 0x1120fffe, 0),
                           "calls": (0x0c000404, 0, 0x1000fffd, 0, 0x03e00008, 0x24420001)}.items():
            with self.subTest(loop=name):
                ticks = self.timer(6000, *code)
                self.cpu.emu_start(KSEG0 + 0x1000, 0, count=600_000)
                self.assertGreaterEqual(ticks(), 95)

    def test_dma_in_a_hook_keeps_the_device_access(self):
        # The interrupt controller hook performs DMA. Dropping code from page
        # 0x100000 refills the TLB slot that the interrupted access is using.
        from desktop import GPIC
        from usb import dma_write
        for page in (0x100000, 0x101000):
            cpu = uc.Uc(uc.UC_ARCH_MIPS, uc.UC_MODE_MIPS32)
            cpu.mem_map(0, 0x200000)
            cpu.mem_map(GPIC, 4096)

            def access(machine, access, addr, width, value, _, page=page):
                dma_write(machine, page, bytes(512))
                if access == uc.UC_MEM_READ:
                    machine.mem_write(addr, words(90))

            cpu.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, access,
                         begin=GPIC + 0x30, end=GPIC + 0x37)
            code = words(0x3c08b020, 0x240a002a, 0x8d090030, 0xad0a0034)  # lw t1 / sw t2
            cpu.mem_write(0x1000, code)
            cpu.emu_start(KSEG0 + 0x1000, KSEG0 + 0x1000 + len(code), count=8)
            with self.subTest(page=hex(page)):
                self.assertEqual(cpu.reg_read(reg.UC_MIPS_REG_T1), 90)
                self.assertEqual(cpu.mem_read(GPIC + 0x34, 4), words(42))

    def test_dma_during_protection_and_mapping_faults(self):
        from desktop import GPIC
        from usb import dma_write
        address = GPIC + 0x30
        for write in (False, True):
            for mapped in (False, True):
                for recover in (False, True):
                    with self.subTest(write=write, mapped=mapped, recover=recover):
                        cpu = uc.Uc(uc.UC_ARCH_MIPS, uc.UC_MODE_MIPS32)
                        cpu.mem_map(0, 0x200000)
                        if mapped:
                            cpu.mem_map(GPIC, 4096, uc.UC_PROT_READ if write else uc.UC_PROT_WRITE)
                            cpu.mem_write(address, words(90))
                        faults = []

                        def fault(machine, access, addr, width, value, _):
                            faults.append(access)
                            if recover:
                                if mapped:
                                    machine.mem_protect(GPIC, 4096, uc.UC_PROT_ALL)
                                else:
                                    machine.mem_map(GPIC, 4096)
                                machine.mem_write(address, words(90))
                            dma_write(machine, 0x100000, bytes(512))
                            return recover

                        cpu.hook_add(uc.UC_HOOK_MEM_INVALID, fault, begin=address, end=address + 3)
                        code = words(0x3c08b020, 0x240a002a, 0xad0a0030 if write else 0x8d090030)
                        cpu.mem_write(0x1000, code)
                        start = KSEG0 + 0x1000
                        if recover:
                            cpu.emu_start(start, start + len(code), count=8)
                            self.assertEqual(cpu.mem_read(address, 4), words(42 if write else 90))
                            if not write:
                                self.assertEqual(cpu.reg_read(reg.UC_MIPS_REG_T1), 90)
                        else:
                            with self.assertRaises(uc.UcError) as error:
                                cpu.emu_start(start, start + len(code), count=8)
                            if mapped:
                                expected = uc.UC_ERR_WRITE_PROT if write else uc.UC_ERR_READ_PROT
                                self.assertEqual(cpu.mem_read(address, 4), words(90))
                            else:
                                expected = uc.UC_ERR_WRITE_UNMAPPED if write else uc.UC_ERR_READ_UNMAPPED
                            self.assertEqual(error.exception.errno, expected)
                        self.assertEqual(len(faults), 1)
                        self.assertEqual(cpu.mem_read(0x100030, 4), words(0))

    def test_com2_burst_shares_timer(self):
        from desktop import DesktopBoard, GPIC
        cpu = uc.Uc(uc.UC_ARCH_MIPS, uc.UC_MODE_MIPS32)
        cpu.ctl_set_cpu_model(reg.UC_CPU_MIPS32_74KF)
        cpu.mem_map(0, 0x100000)
        cpu.mem_map(GPIC, 4096)
        board = DesktopBoard(cpu, self.stop, None, None)
        interrupts = []

        def gpic(machine, access, addr, width, value, _):
            board.interrupt(machine, access, addr, value)
            if access == uc.UC_MEM_READ and addr == GPIC + 0x30:
                interrupts.append(board.irq)
                if len(interrupts) == 99:
                    machine.emu_stop()

        cpu.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, gpic,
                     begin=GPIC, end=GPIC + 0xff)
        # t0 = GPIC, t1 = UART1, t2/t3 = UART/RTC masks, s0 = bytes left.
        cpu.mem_write(0x1000, words(
            0x3c08b020, 0x3c09b010, 0x35291000, 0x3c0a0002, 0x3c0b0010,
            0x241002e2, 0x240c0002, 0xad2c0008, 0xad0a0040, 0xad0b0048,
            0x1000ffff, 0))
        cpu.mem_write(0x180, words(
            0x8d1a0030, 0x241b0054, 0x135b000e, 0,  # RTC -> acknowledge
            0x8d2c000c, 0x240d0010,                # clear IIR, burst of 16
            0xad200004, 0x2610ffff, 0x12000005, 0x25adffff,
            0x15a0fffb, 0, 0x10000002, 0,
            0xad200008,                            # disable TX after last byte
            0xad0a0020, 0x42000018,                # acknowledge UART1
            0xad0b0028, 0x42000018))               # acknowledge RTC
        cpu.reg_write(reg.UC_MIPS_REG_CP0_STATUS, 0x401)
        cpu.emu_start(KSEG0 + 0x1000, 0, timeout=2_000_000, count=800_000)
        self.assertEqual(len(interrupts), 99)
        self.assertEqual(board.com2.sent, 738)
        self.assertEqual(interrupts.count(17), 47)
        self.assertGreaterEqual(interrupts[:49].count(84), 24)
        self.assertGreaterEqual(interrupts[:49].count(17), 24)

    def test_com2_transmit_and_acknowledge(self):
        from uart import Transmitter, UART1
        self.cpu.mem_map(UART1, 4096)
        serial = Transmitter(self.cpu)
        # Send two bytes, enable TX interrupts, then read IIR twice and LSR.
        self.cpu.mem_write(UART1 + 0x1c, words(0x60))
        self.cpu.reg_write(reg.UC_MIPS_REG_T0, 0xb0101000)
        self.execute(0x24090041, 0xad090004, 0xad090004, 0x24090007, 0xad090008,
                     0x8d10000c, 0x8d11000c, 0x8d12001c)
        self.assertEqual([self.cpu.reg_read(reg.UC_MIPS_REG_S0 + i) for i in range(3)], [2, 1, 0x60])
        self.assertFalse(serial.pending)
        self.assertEqual(serial.report(), {"tx_bytes": 2, "tx_interrupts_acknowledged": 1, "rx_bytes": 0})

    def test_timer_preserves_interrupted_code(self):
        # Mix t0, t1 and t3, count with ll/sc and use both branch delay slots.
        code = (0x01285821, 0x01695826, 0x01680019, 0x00004012, 0x00294a02, 0x25080003,
                0xc20c0000, 0x258c0001, 0xe20c0000, 0x1180fffc, 0xae080004,
                0x2631ffff, 0x1620fff3, 0x25290007, 0)
        results = []
        for period in (0, 17, 64, 97):
            ticks = self.timer(period, *code)
            for name, value in (("T0", 0x1234567), ("T1", 0x89abcdef), ("S0", KSEG0 + 0x3000), ("S1", 5000)):
                self.cpu.reg_write(getattr(reg, "UC_MIPS_REG_" + name), value)
            self.cpu.emu_start(KSEG0 + 0x1000, KSEG0 + 0x1000 + 4 * len(code), count=1_000_000)
            self.assertEqual(ticks() > 500, period > 0)
            results.append([bytes(self.cpu.mem_read(0x3000, 8))] + [
                self.cpu.reg_read(getattr(reg, "UC_MIPS_REG_" + name)) for name in ("T0", "T1", "T3", "S1")])
        self.assertEqual(results[0][0][:4], words(5000))
        self.assertEqual(results[1:], results[:1] * 3)

    def test_nested_exception_stops(self):
        self.cpu.mem_write(0, words(0x8d090000))  # another unmapped lw in the vector
        with self.assertRaises(uc.UcError) as raised:
            self.execute(0x8d090000)
        self.assertEqual(raised.exception.errno, uc.UC_ERR_READ_UNMAPPED)

    def test_guest_stall_stops_interactive_session(self):
        from desktop import DesktopBoard
        cpu = uc.Uc(uc.UC_ARCH_MIPS, uc.UC_MODE_MIPS32)
        cpu.mem_map(0, 0x100000)
        stop = []
        board = DesktopBoard(cpu, stop, None, None)
        cpu.mem_write(0x180, words(0x1000ffff, 0))  # spin without clock progress
        board.run_interactive(cpu, KSEG0 + 0x180, 500_000_000, stall_seconds=0.1)
        self.assertEqual(stop, ["no guest display refresh for 0.1 seconds"])

    def test_suspended_session_is_no_stall(self):
        # Stop the whole process for longer than the stall limit, as Ctrl-Z does.
        with subprocess.Popen([sys.executable, "-I", "-c", SUSPEND, str(Path(__file__).resolve().parent)],
                              stdout=subprocess.PIPE, text=True) as child:
            try:
                self.assertTrue(select.select([child.stdout], [], [], 20)[0], "guest did not start")
                self.assertEqual(child.stdout.readline(), "running\n")
                child.send_signal(signal.SIGSTOP)
                time.sleep(1.5)
                child.send_signal(signal.SIGCONT)
                self.assertEqual(child.communicate(timeout=20)[0], "[]\n")
                self.assertEqual(child.returncode, 0)
            finally:
                if child.poll() is None:
                    child.kill()

    def test_physical_bus_error_stops(self):
        self.cpu.reg_write(reg.UC_MIPS_REG_T0, 0xb4003000)
        with self.assertRaises(uc.UcError) as raised:
            self.execute(0x24090007, 0xad090000)
        self.assertEqual(raised.exception.errno, uc.UC_ERR_WRITE_UNMAPPED)
        self.assertEqual(self.board.fault["address"], "0x14003000")
        self.assertEqual(self.board.fault["write_value"], "0x7")

    def test_board_identity_limits(self):
        self.cpu.reg_write(reg.UC_MIPS_REG_T0, KSEG0 + BOARD)
        self.execute(0x95090008, 0x950a000a, 0x950b000c)  # three lhu
        data = struct.pack("<HHH", *(self.cpu.reg_read(reg.UC_MIPS_REG_T1 + n) for n in range(3)))
        self.assertEqual(data, MAC)
        self.assertEqual(self.board.mac_words, {8, 10, 12})
        self.assertFalse(self.stop)
        self.execute(0x8d090008)  # lw instead of lhu
        self.assertIn("unsupported board", self.stop[0])

    def test_controller_state_and_unhandled_transfers(self):
        self.cpu.reg_write(reg.UC_MIPS_REG_T0, KSEG0 + PSC3)
        self.execute(0x8d090014, 0x240a0005, 0xad0a0000, 0x240a0003, 0xad0a0004,
                     0x8d0b0014, 0x3c0a0400, 0xad0a0008, 0x8d0c0014)
        self.assertEqual(self.cpu.reg_read(reg.UC_MIPS_REG_T1), 0)
        self.assertEqual(self.cpu.reg_read(reg.UC_MIPS_REG_T3), 1)
        self.assertEqual(self.cpu.reg_read(reg.UC_MIPS_REG_T4), 0x1203)
        self.assertTrue(self.board.ready_seen)
        self.assertFalse(self.stop)
        self.execute(0xad09001c)
        self.assertIn("unsupported board", self.stop[0])


def has_tone(data):
    """Check both channels in two steady seconds, ignoring MP3 lead/trail padding."""
    if len(data) % 4 or not 3.8 * 44100 * 4 <= len(data) <= 4.2 * 44100 * 4:
        return False
    for start in (22050, 66150):
        chunk = data[start * 4:(start + 44100) * 4]
        for samples in zip(*struct.iter_unpack("<hh", chunk)):
            crossings = sum(a < 0 <= b for a, b in zip(samples, samples[1:]))
            if not 994 <= crossings <= 1000 or max(samples) < 50 or min(samples) > -50:
                return False
    return True


class SignalTests(unittest.TestCase):
    def test_tone_requires_duration_level_frequency_and_both_channels(self):
        import math

        def signal(hz, scale=500, right=1):
            values = (round(scale * math.sin(i * hz * 2 * math.pi / 44100)) for i in range(44100))
            return b"".join(struct.pack("<hh", v, v * right) for v in values) * 4

        stereo = signal(997)
        self.assertTrue(has_tone(stereo))
        for bad in (stereo[:-1], stereo[:44100 * 4], bytes(len(stereo)), signal(400),
                    signal(997, 4), signal(997, right=0)):
            self.assertFalse(has_tone(bad))


@unittest.skipUnless(os.environ.get("MEDIANAV_LAB_TEST_IMAGE"), "optional local firmware")
class BootTests(unittest.TestCase):
    def test_psc_startup(self):
        nk, _ = firmware_files(Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"]))
        report = boot(nk, "boot-psc", False)
        self.assertEqual(report["stop"], PSC_MILESTONE)
        self.assertFalse(report["os_booted"])
        self.assertEqual(report["first_tlb_miss"], "0xd001fef8")
        self.assertGreater(report["refill_handler_entries"], 1)
        self.assertIn("file pool:", report["uart"])
        self.assertTrue(report["psc3_ready_seen"])
        self.assertNotIn("bus_fault", report)

    def test_ce_desktop(self):
        from desktop import DESKTOP, has_logo
        nk, _ = firmware_files(Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"]))
        frames = []
        report = boot(nk, "desktop", False, capture=frames.append)
        self.assertEqual(report["stop"], DESKTOP)
        self.assertTrue(report["os_booted"])
        self.assertTrue(report["explorer_taskbar"])
        self.assertIn("explorer.exe", report["entered"])
        self.assertTrue(has_logo(frames[0]))
        self.assertNotIn("bus_fault", report)

    def test_ulc_launcher(self):
        from desktop import LAUNCHER
        from storage import build_storage, open_storage
        source = Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"])
        if source.is_dir() and not (source / "System" / "UpgradeManager.exe").is_file():
            self.skipTest("optional local UpgradeManager.exe")
        nk, manager = firmware_files(source, ("NK.bin", "System/UpgradeManager.exe"))
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            system = root / "Storage Card" / "System"
            system.mkdir(parents=True)
            (system / "UpgradeManager.exe").write_bytes(manager)
            internal = root / "internal.img"
            build_storage(root, internal)
            with open_storage(internal) as storage:
                report = boot(nk, "launcher", False, storage=storage)
        self.assertEqual(report["stop"], LAUNCHER)
        self.assertTrue(report["os_booted"])
        self.assertFalse(report["explorer_taskbar"])
        self.assertIn("ulc_launcher.exe", report["entered"])
        self.assertNotIn("explorer.exe", report["entered"])
        self.assertIn("bRunExplorer 0", report["uart"])
        self.assertEqual(report["applications"]["UpgradeManager.exe"]["entry"], "0x2be20")
        self.assertNotIn("bus_fault", report)

    @unittest.skipUnless(os.environ.get("MEDIANAV_LAB_TEST_STORAGE"), "optional full 9.1.3 storage")
    def test_full_startup_services(self):
        from desktop import SERVICES
        from storage import open_storage
        nk, = firmware_files(Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"]), ("NK.bin",))
        with open_storage(Path(os.environ["MEDIANAV_LAB_TEST_STORAGE"])) as storage:
            report = boot(nk, "services", False, storage=storage)
            self.assertEqual(report["stop"], SERVICES)
            # A second CE boot shares only the first boot's private card writes.
            second = boot(nk, "services", False, storage=storage)
        self.assertEqual(second["stop"], SERVICES)
        apps = report["applications"]
        self.assertLess(apps["UpgradeManager.exe"]["rtc_ticks"], apps["MicomManager.exe"]["rtc_ticks"])
        self.assertIn("Start MicomManager", report["uart"])
        self.assertGreater(report["com2"]["tx_bytes"], 9)
        self.assertGreater(report["com2"]["tx_interrupts_acknowledged"], 1)
        self.assertEqual(report["com2"]["rx_bytes"], 0)
        self.assertGreater(report["micom_timeout_lines"], 0)
        opens = {(item["program"], item["path"], item["access"]): item["opened"]
                 for item in report["file_opens"]}
        reopened = {item["path"]: item["opened"] for item in second["file_opens"]
                    if item["program"] == "MicomManager.exe" and item["access"] == "read"}
        for program in ("UpgradeManager.exe", "MicomManager.exe"):
            self.assertTrue(opens[program, "COM2:", "read/write"])
            self.assertFalse(opens[program, r"\Storage Card2\MgrSys.cfg", "read"])
        for name in ("mgrmcm2.cfg", "mgrmcm2_backup.cfg"):
            path = "\\Storage Card2\\" + name
            self.assertFalse(opens["MicomManager.exe", path, "read"])
            self.assertTrue(opens["MicomManager.exe", path, "write"])
            self.assertTrue(reopened[path])
        self.assertFalse(reopened[r"\Storage Card2\MgrSys.cfg"])
        self.assertFalse(report["storage"]["persistent"])
        self.assertNotIn("bus_fault", report)

    @unittest.skipUnless(os.environ.get("MEDIANAV_LAB_TEST_STORAGE"), "optional full 9.1.3 storage")
    def test_micom_boot_reaches_lg_home(self):
        from desktop import HOME, has_home
        from storage import open_storage
        nk, = firmware_files(Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"]), ("NK.bin",))
        frames = []
        with open_storage(Path(os.environ["MEDIANAV_LAB_TEST_STORAGE"])) as storage:
            report = boot(nk, "services", False, storage=storage, micom="boot", capture=frames.append)
        self.assertEqual(report["stop"], HOME)
        self.assertIn("bRunExplorer 0", report["uart"])
        self.assertIn("ulc_launcher.exe", report["entered"])
        self.assertNotIn("bus_fault", report)
        self.assertFalse(report["storage"]["persistent"])
        self.assertFalse(report["settings_nor"]["persistent"])
        self.assertGreater(report["settings_nor"]["programmed_words"], 0)
        self.assertGreater(report["com4"]["tx_interrupts_acknowledged"], 0)
        self.assertEqual(report["com2"]["rx_bytes"], 8)
        self.assertEqual(report["micom"]["replies"], 1)
        self.assertTrue(report["micom"]["synthetic"])
        app = report["applications"]["AppMain.exe"]
        self.assertEqual(app["entry"], "0x1356d4")
        sites = report["micom"]["checkpoints"]
        self.assertEqual(sites["appmain_return"]["result"], 1)
        order = [sites[key]["rtc_ticks"] for key in
                 ("boot_status", "com4_return", "appmain_call", "appmain_return")]
        order += [app["rtc_ticks"], report["micom"]["home_ticks"]]
        self.assertEqual(order, sorted(order))
        self.assertEqual(len(frames), 1)
        self.assertTrue(has_home(frames[0]))

    @unittest.skipUnless(os.environ.get("MEDIANAV_LAB_TEST_STORAGE"), "optional full 9.1.3 storage")
    def test_lg_home_with_read_only_usb(self):
        from desktop import HOME, has_home
        from media import open_disk
        from pyfatfs.PyFat import PyFat
        from storage import open_storage
        nk, = firmware_files(Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"]), ("NK.bin",))
        frames = []
        with tempfile.TemporaryDirectory() as work:
            usb = Path(work) / "stick.img"
            usb.touch()
            fat = PyFat()
            fat.mkfs(str(usb), 32, size=64 << 20)
            fat.close()
            with open_storage(Path(os.environ["MEDIANAV_LAB_TEST_STORAGE"])) as storage, open_disk(usb) as disk:
                report = boot(nk, "services", False, disk=disk, storage=storage,
                              micom="boot", capture=frames.append)
        self.assertEqual(report["stop"], HOME)
        self.assertEqual(len(frames), 1)
        self.assertTrue(has_home(frames[0]))
        self.assertTrue(report["usb"]["configured"])
        self.assertTrue(report["usb"]["read_only"])
        self.assertGreater(report["usb"]["sectors_read"], 0)
        self.assertGreater(report["com4"]["tx_interrupts_acknowledged"], 0)
        self.assertFalse(report["storage"]["persistent"])
        self.assertNotIn("bus_fault", report)

    def test_ulc_missing_manager(self):
        from storage import build_storage, open_storage
        nk, = firmware_files(Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"]), ("NK.bin",))
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "Storage Card").mkdir()
            internal = root / "internal.img"
            build_storage(root, internal)
            with open_storage(internal) as storage:
                report = boot(nk, "launcher", False, storage=storage)
        self.assertIn("ulc_launcher.exe", report["entered"])
        self.assertEqual(report["stop"], "[LAUNCHER] Launching failed. [0x00000002]")
        self.assertEqual(report["applications"], {})

    def test_class_nine_hub_descriptor_request(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from test_hub import HubProbe
        from usb import Host

        nk, = firmware_files(Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"]), ("NK.bin",))
        disk = SimpleNamespace(sectors=0)
        probes = []

        def host(cpu, media):
            controller = Host(cpu, media)
            controller.stick = HubProbe(media, cpu.emu_stop)
            probes.append(controller.stick)
            return controller

        with patch("desktop.Host", host):
            report = boot(nk, "desktop", False, disk=disk)
        probe, = probes
        self.assertTrue(probe.requested)
        self.assertTrue(report["usb"]["configured"])
        self.assertEqual(report["usb"]["sectors_read"], 0)
        self.assertNotIn("bus_fault", report)

    def test_two_high_speed_hub_children(self):
        from desktop import DESKTOP
        from media import open_disk
        from pyfatfs.PyFat import PyFat
        nk, = firmware_files(Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"]), ("NK.bin",))
        with tempfile.TemporaryDirectory() as work:
            images = [Path(work) / name for name in ("one.img", "two.img")]
            for index, disk in enumerate(images):
                disk.touch()
                fat = PyFat()
                fat.mkfs(str(disk), 32, size=(64 + 8 * index) << 20, volume_id=100 + index)
                fat.close()
            with open_disk(images[0]) as first, open_disk(images[1]) as second:
                report = boot(nk, "desktop", False, disk=(first, second))
        self.assertEqual(report["stop"], DESKTOP)
        self.assertNotIn("bus_fault", report)
        hub = report["usb_hub"]
        self.assertTrue(hub["configured"])
        self.assertGreater(hub["descriptors"], 0)
        self.assertGreater(hub["notifications"], 0)
        self.assertEqual([p["sectors"] for p in hub["ports"]], [131072, 147456])
        addresses = {hub["address"]}
        for port in hub["ports"]:
            self.assertTrue(port["configured"])
            self.assertGreater(port["sectors_read"], 0)
            addresses.add(port["address"])
        self.assertEqual(len(addresses), 3)
        self.assertTrue(all(addresses))

    def test_internal_storage_and_usb(self):
        from desktop import DESKTOP
        from media import open_disk
        from pyfatfs.PyFat import PyFat
        from storage import build_storage, open_storage
        nk, = firmware_files(Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"]), ("NK.bin",))
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "Storage Card4" / "NNG").mkdir(parents=True)
            internal = root / "internal.img"
            build_storage(root, internal)
            usb = root / "usb.img"
            usb.touch()
            fat = PyFat()
            fat.mkfs(str(usb), 32, size=64 << 20)
            fat.close()
            with open_storage(internal) as storage, open_disk(usb) as disk:
                report = boot(nk, "desktop", False, disk=disk, storage=storage)
        self.assertEqual(report["stop"], DESKTOP)
        self.assertEqual(report["storage"]["partitions_read"], [1, 2, 3, 4])
        self.assertFalse(report["storage"]["persistent"])
        self.assertTrue(report["usb"]["configured"])
        self.assertGreater(report["usb"]["sectors_read"], 0)
        self.assertNotIn("bus_fault", report)

    @unittest.skipUnless(os.environ.get("MEDIANAV_LAB_TEST_STORAGE"), "optional full 9.1.3 storage")
    def test_periodic_poll_acks_follow_boot_status(self):
        from desktop import HOME
        from storage import open_storage
        nk, = firmware_files(Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"]), ("NK.bin",))
        with open_storage(Path(os.environ["MEDIANAV_LAB_TEST_STORAGE"])) as storage:
            report = boot(nk, "services", False, storage=storage, micom="boot-poll")
        self.assertEqual(report["stop"], HOME)
        self.assertNotIn("bus_fault", report)
        micom = report["micom"]
        self.assertTrue(micom["synthetic"])
        self.assertIn("boot_status", micom["checkpoints"])
        self.assertGreater(micom["periodic_polls"], 0)
        self.assertEqual(micom["periodic_polls"], micom["periodic_acks"])
        self.assertEqual(report["com2"]["rx_bytes"], 8 + micom["periodic_acks"])
        self.assertIn("SendReadCmd", report["uart"])
        self.assertGreater(report["micom_timeout_lines"], 0)

    def run_usb_app(self, source, limit, *, files=(), observe=None, audio=None):
        from build import compile_app
        from desktop import DESKTOP
        from media import open_disk
        from pyfatfs.PyFat import PyFat
        from pyfatfs.PyFatFS import PyFatFS
        nk, = firmware_files(Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"]), ("NK.bin",))
        frames = 0

        def tap(pixels, buttons):
            nonlocal frames
            if pixels:
                frames += 1
                # My Device -> MD -> Demo.exe in a new, private FAT image.
                x = {90: 35, 630: 187, 1350: 35}.get(frames)
                if x:
                    buttons.extend((flag, x, 22 if frames == 90 else 68) for flag in (7, 13, 7, 13))
                if observe:
                    observe(frames, pixels, buttons)
            return frames < limit

        app = compile_app(Path(__file__).parent / "apps" / source)
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "stick.img"
            path.touch()
            fat = PyFat()
            fat.mkfs(str(path), 32, size=64 << 20, volume_id=121)
            fat.close()
            with PyFatFS(str(path)) as volume:
                volume.writebytes("/Demo.exe", app)
                for name, data in files:
                    volume.writebytes(name, data)
            with open_disk(path) as disk:
                report = boot(nk, "desktop", False, disk=disk, view=tap, audio=audio)
        self.assertEqual(report["stop"], DESKTOP)
        self.assertNotIn("bus_fault", report)
        return report

    def test_ce_runtime_probe(self):
        stripes = set()
        touch_labels = {}
        explorer = []
        colors = (0x13ba, 0x265c, 0x2e96, 0xb70b, 0xfda6, 0xf34b, 0xc234, 0x739c)

        def observe(frame, pixels, buttons):
            if frame in (2330, 3250):
                x, y = (327, 176) if frame == 2330 else (745, 31)
                buttons.extend((flag, x, y) for flag in (7, 13))
            if frame in (1300, 3900):
                # Explorer's MD address bar before launch and after EXIT.
                explorer.append(pixels[30 * 1600:47 * 1600])
            if 2000 <= frame <= 3200 and frame % 10 == 0:
                # Scaling directly into the window used to erase the text.
                header = pixels[20 * 1600:40 * 1600]
                self.assertIn(b"\xff\xff", header)
                self.assertIn(b"\x97\x67", header)  # EXIT, RGB565
                footer = b"".join(pixels[y * 1600 + 800:(y + 1) * 1600] for y in range(440, 460))
                self.assertIn(b"\x97\x67", footer)
                if frame in (2300, 3200):
                    touch_labels[frame] = footer
            if 1600 <= frame <= 2300 and frame % 10 == 0:
                # Check both edges of all eight 40-pixel bars after scaling.
                def pixel(x, y):
                    return struct.unpack_from("<H", pixels, 2 * (800 * y + x))[0]

                if all(pixel(100 * i + dx, 235) == color
                       for i, color in enumerate(colors) for dx in (2, 97)):
                    white = [y for y in range(60, 420) if pixel(50, y) == pixel(750, y) == 0xffff]
                    if len(white) in (7, 8):  # Three source rows scaled by 480 / 200.
                        stripes.add(white[0])

        report = self.run_usb_app("probe.c", 3900, files=[("/PROBE.BIN", b"\x00\x5a\xc3\xff")],
                                  observe=observe)
        self.assertGreaterEqual(len(stripes), 2)
        self.assertNotEqual(touch_labels[2300], touch_labels[3200])
        self.assertEqual(explorer[0], explorer[1])
        uart = report["uart"]
        self.assertIn("Probe 16 MiB OK", uart)
        self.assertIn("MD  005AC3FF", uart)
        ticks = re.findall(r"\d\d:\d\d:\d\d   (\d{10}) ms", uart)
        self.assertGreaterEqual(len(set(ticks)), 2)
        self.assertIn("TOUCH  327 / 176", uart)
        self.assertIn("Probe closed", uart)
        self.assertNotIn("Probe drawing failed", uart)

    def run_audio_app(self, source, limit, clip=False):
        output = []
        files = []
        if clip:
            with tempfile.TemporaryDirectory() as work:
                track = Path(work) / "TONE16.MP3"
                subprocess.run(["ffmpeg", "-nostdin", "-n", "-loglevel", "error", "-f", "lavfi",
                                "-i", "sine=frequency=997:sample_rate=44100:duration=4", "-ac", "2",
                                "-b:a", "128k", "-map_metadata", "-1", "-write_xing", "0",
                                "-id3v2_version", "0", str(track)], check=True)
                files.append(("/TONE16.MP3", track.read_bytes()))
        report = self.run_usb_app(source, limit, files=files, audio=lambda rate, pcm: output.append(pcm))
        data = b"".join(output)
        self.assertEqual(len(data), report["guest_audio"]["pcm_frames"] * 4)
        return report, data

    @unittest.skipUnless(shutil.which("ffmpeg"), "optional local MP3 encoder")
    def test_ce_mp3_to_i2s(self):
        report, data = self.run_audio_app("mp3test.c", 3050, clip=True)
        self.assertIn("Lab graph closed", report["uart"])
        self.assertEqual(report["guest_audio"]["rates_hz"], [44100])
        self.assertTrue(has_tone(data))

    def test_ce_driver_to_i2s(self):
        report, data = self.run_audio_app("speaker.c", 1900)
        self.assertIn("Lab speaker completed", report["uart"])
        self.assertEqual(report["guest_audio"]["rates_hz"], [48000])
        self.assertEqual(len(data), 48000)
        # Compare cycles across page boundaries after the CE mixer gain.
        left, right = zip(*struct.iter_unpack("<hh", data[:48000]))
        self.assertTrue(all(0 < abs(r) < abs(l) for l, r in zip(left, right)))
        for channel in (left, right):
            self.assertTrue(all((sample > 0) == (i % 48 < 24)
                                for i, sample in enumerate(channel)))

    def test_open_compiled_app_in_explorer(self):
        from build import compile_app
        from desktop import DESKTOP
        from kernel import Kernel
        from main import EXAMPLE
        from storage import build_storage, open_storage
        nk, = firmware_files(Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"]), ("NK.bin",))
        frames = 0
        colors = []

        def tap(pixels, buttons):
            # Use the known 9.1.3 icon layout without a USB stick. Wait in
            # virtual display refreshes so results do not depend on host speed.
            nonlocal frames
            if not pixels:
                return True
            frames += 1
            actions = {90: (35, 22, 2), 530: (487, 68, 2), 960: (35, 68, 2),
                       1530: (710, 158, 1), 1900: (740, 24, 1)}
            if frames in actions:
                x, y, clicks = actions[frames]
                buttons.extend((flag, x, y) for flag in (7, 13) * clicks)
            if frames in (1400, 1800, 2200):
                colors.append(struct.unpack_from("<H", pixels, 2 * (300 * 800 + 332))[0])
            return frames < 2200

        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "Storage Card2").mkdir()
            (root / "Storage Card2" / "VirtualRadio.exe").write_bytes(compile_app(EXAMPLE))
            disk = root / "internal.img"
            build_storage(root, disk)
            with open_storage(disk) as storage:
                report = Kernel(nk).trace(1_500_000_000, target="desktop", view=tap, storage=storage)
        self.assertEqual(report["stop"], DESKTOP)
        self.assertIn("FM demo started", report["uart"])
        # 98.4 preset selected, unselected after +, Explorer after Exit.
        self.assertEqual(colors, [0x6718, 0x1987, 0xffff])

    def check_application(self, name, drive_x):
        """Use the unmodified 9.1.3 icon layout, with no USB stick attached."""
        from desktop import DESKTOP
        from kernel import Kernel
        from storage import open_storage
        nk, = firmware_files(Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"]), ("NK.bin",))
        frames = 0
        paths = []
        # My Device, drive, first folder, application, then the Back arrow.
        taps = {90: (35, 22, 2), 530: (drive_x, 68, 2), 1500: (35, 68, 2),
                2850: (337, 68, 2), 5300: (251, 12, 1)}

        def tap(pixels, buttons):
            nonlocal frames
            if not pixels:
                return True
            frames += 1
            if frames in (1450, 5100, 6200):
                # Only compare the path text in the Explorer address bar.
                paths.append(b"".join(pixels[y * 1600 + 124:y * 1600 + 600] for y in range(30, 47)))
            if frames in taps:
                x, y, clicks = taps[frames]
                buttons.extend((flag, x, y) for flag in (7, 13) * clicks)
            return frames < 6200

        with open_storage(Path(os.environ["MEDIANAV_LAB_TEST_STORAGE"])) as storage:
            report = Kernel(nk).trace(4_000_000_000, target="desktop", view=tap, storage=storage)
        self.assertEqual(report["stop"], DESKTOP)
        self.assertIn(name, report["applications"])
        self.assertEqual(report["touch_samples"], 18)
        self.assertNotEqual(paths[0], paths[1])
        self.assertEqual(paths[0], paths[2], "Back did not return to the parent folder")
        return report

    @unittest.skipUnless(os.environ.get("MEDIANAV_LAB_TEST_STORAGE"), "optional full 9.1.3 storage")
    def test_appmain_and_back(self):
        report = self.check_application("AppMain.exe", 412)
        opens = {(item["path"], item["access"]): item["opened"] for item in report["file_opens"]
                 if item["program"] == "AppMain.exe"}
        for name in ("MgrSys.cfg", "Navi_Time.cfg", "AppBt_setting.cfg", "EcoDrive.cfg"):
            self.assertFalse(opens["\\Storage Card2\\" + name, "read"])
        self.assertTrue(opens[r"\Storage Card2\EcoDrive.cfg", "write"])

    @unittest.skipUnless(os.environ.get("MEDIANAV_LAB_TEST_STORAGE"), "optional full 9.1.3 storage")
    def test_navigation_and_back(self):
        self.check_application("nngnavi.exe", 637)
