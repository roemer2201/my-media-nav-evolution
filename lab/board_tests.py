"""Firmware-free checks for the optional native board build, plus local 9.1.3."""

import os
import struct
import sys
import unittest
from pathlib import Path

import unicorn as uc
from unicorn import mips_const as reg

sys.path.insert(0, str(Path(__file__).resolve().parent))
from board import BOARD, MAC, PSC3, PSC_MILESTONE, StartupBoard
from kernel import KSEG0
from main import boot, firmware_files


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

    def test_nested_exception_stops(self):
        self.cpu.mem_write(0, words(0x8d090000))  # another unmapped lw in the vector
        with self.assertRaises(uc.UcError) as raised:
            self.execute(0x8d090000)
        self.assertEqual(raised.exception.errno, uc.UC_ERR_READ_UNMAPPED)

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
