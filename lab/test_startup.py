"""Firmware-free checks for UART1 delivery and startup diagnostics."""

import hashlib
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import unicorn as uc
from unicorn import mips_const as reg

sys.path.insert(0, str(Path(__file__).resolve().parent))
from desktop import (APPLICATIONS, DesktopBoard, GPIC, LAUNCHER, OBSERVE_TICKS, PC_PHYS, PERIOD,
                     SERVICES, STARTUP_TICKS, TICKS)
from startup import APP, MICOM, OPEN, RETURN, ROM, UPGRADE, StartupFiles
from uart import IER, IIR, IRQ, TX


class SerialTests(unittest.TestCase):
    def setUp(self):
        self.cpu = Mock()
        self.board = DesktopBoard(self.cpu, [], None, None, profile="services")
        self.cpu.reg_read.return_value = 1

    def enable(self, mask):
        self.board.com2.access(self.cpu, uc.UC_MEM_WRITE, IER, 4, mask, None)

    def interrupt(self, offset, value=0):
        access = uc.UC_MEM_READ if offset == 0x30 else uc.UC_MEM_WRITE
        self.board.interrupt(self.cpu, access, GPIC + offset, value)
        return self.board.irq

    def test_irq_masks_and_bank_specific_ack(self):
        self.assertEqual(IRQ, 17)  # AU1300_UART1_INT in the Linux Alchemy headers
        self.interrupt(0x48, 1 << 20)
        self.board.com2.access(self.cpu, uc.UC_MEM_WRITE, TX, 4, 65, None)
        self.assertEqual(self.interrupt(0x30), 84)
        self.enable(7)
        self.assertEqual(self.interrupt(0x30), 84)
        self.interrupt(0x40, 1 << IRQ)
        self.assertEqual(self.interrupt(0x30), IRQ)
        self.cpu.reg_write.reset_mock()
        self.assertEqual(self.interrupt(0x28, 1 << IRQ), IRQ)
        self.cpu.reg_write.assert_not_called()
        self.assertIsNone(self.interrupt(0x50, 1 << IRQ))
        self.cpu.reg_write.assert_called_once_with(TICKS, PERIOD)
        self.assertEqual(self.interrupt(0x30), 84)
        self.interrupt(0x40, 1 << IRQ)
        self.assertEqual(self.interrupt(0x30), IRQ)
        self.board.com2.access(self.cpu, uc.UC_MEM_READ, IIR, 4, 0, None)
        self.assertIsNone(self.interrupt(0x20, 1 << IRQ))
        self.enable(7)  # rewriting an already enabled IER cannot create a new event
        self.assertEqual(self.interrupt(0x30), 84)
        self.enable(5)
        self.enable(7)
        self.assertEqual(self.interrupt(0x30), IRQ)

    def test_com2_does_not_replace_a_storage_irq(self):
        self.enable(7)
        self.interrupt(0x40, 1 << IRQ)
        self.board.mmc = Mock()
        self.board.mmc.interrupt.return_value = 75
        self.assertEqual(self.interrupt(0x30), 75)
        self.assertTrue(self.board.com2.pending)

    def test_sustained_device_interrupts_leave_room_for_rtc(self):
        for source in (17, 75, 89, 90):
            with self.subTest(source=source):
                self.board = DesktopBoard(self.cpu, [], None, None, profile="services")
                self.interrupt(0x48, (1 << 20) | (1 << 26) | (1 << 11) | (1 << 25))
                self.interrupt(0x40, 1 << IRQ)
                if source == 17:
                    self.enable(7)
                elif source == 90:
                    self.board.usb = Mock(enabled=1, pending=1)
                else:
                    self.board.mmc = Mock()
                    self.board.mmc.interrupt.return_value = source
                delivered = []
                for tick in range(1, 49):
                    self.cpu.reg_read.return_value = tick
                    irq = self.interrupt(0x30)
                    delivered.append(irq)
                    self.interrupt(0x20 + (irq // 32) * 4, 1 << (irq % 32))
                self.assertGreaterEqual(delivered.count(84), 24)
                self.assertEqual(delivered.count(source), 12 if source == 90 else 24)

    def test_usb_deferred_by_rtc_is_delivered_on_the_next_free_tick(self):
        self.interrupt(0x48, (1 << 20) | (1 << 26))
        self.interrupt(0x40, 1 << IRQ)
        self.enable(7)
        self.board.usb = Mock(enabled=1, pending=1)
        for tick, expected in enumerate((17, 84, 17, 84, 90, 84, 17, 84, 90), 1):
            self.cpu.reg_read.return_value = tick
            self.assertEqual(self.interrupt(0x30), expected)
            self.interrupt(0x20 + (expected // 32) * 4, 1 << (expected % 32))

    def test_alternating_dma_and_command_ready_cannot_starve_clock(self):
        self.interrupt(0x48, (1 << 20) | (1 << 11) | (1 << 25))
        self.board.mmc = Mock()
        self.board.mmc.interrupt.side_effect = [75, 89] * 4
        for tick, expected in enumerate((75, 89, 75, 84, 89, 75, 89, 84), 1):
            self.cpu.reg_read.return_value = tick
            self.assertEqual(self.interrupt(0x30), expected)
            self.interrupt(0x28, 1 << (expected - 64))

    def test_busy_storage_and_usb_cannot_hold_back_com2(self):
        self.interrupt(0x48, (1 << 20) | (1 << 26) | (1 << 11) | (1 << 25))
        self.interrupt(0x40, 1 << IRQ)
        self.enable(7)
        self.board.usb = Mock(enabled=1, pending=1)
        self.board.mmc = Mock()
        self.board.mmc.interrupt.side_effect = [75, 89] * 200
        self.board.buttons.extend([(7, 1, 1)] * 8)
        delivered = []
        for tick in range(1, 401):
            self.cpu.reg_read.return_value = tick
            delivered.append(self.interrupt(0x30))
            self.board.sample = None
            self.interrupt(0x20 + (delivered[-1] // 32) * 4, 1 << (delivered[-1] % 32))
        for source, slots in ((84, 4), (90, 8), (17, 9)):
            for start in range(0, len(delivered) - slots + 1):
                self.assertIn(source, delivered[start:start + slots], (source, start))
        self.assertGreater(delivered.count(75) + delivered.count(89), 100)

    def test_com4_cannot_bypass_other_pending_sources(self):
        # All devices remain busy. Acknowledge each IRQ through its own bank.
        for with_usb, dma_only in ((False, False), (True, False), (True, True)):
            with self.subTest(usb=with_usb, dma_only=dma_only):
                self.board = DesktopBoard(self.cpu, [], None, None, profile="services")
                self.interrupt(0x48, (1 << 20) | (1 << 11) | (1 << 25) | (1 << 26) | 8)
                self.interrupt(0x40, (1 << IRQ) | (1 << 27))
                self.enable(7)
                self.board.com4 = Mock(pending=True)
                self.board.mmc = Mock()
                if dma_only:
                    self.board.mmc.interrupt.return_value = 89
                else:
                    self.board.mmc.interrupt.side_effect = [75, 89] * 500
                self.board.usb = Mock(enabled=1, pending=with_usb)
                self.board.buttons.extend([(7, 100, 100)] * 16)
                delivered = []
                for tick in range(1, 901):
                    self.cpu.reg_read.return_value = tick
                    source = self.interrupt(0x30)
                    delivered.append(source)
                    self.interrupt(0x20 + (source // 32) * 4, 1 << (source % 32))
                    self.assertIsNone(self.board.irq)
                    if source == 67:
                        self.assertIsNotNone(self.board.sample)
                        self.board.sample = None
                limits = {84: 4, 17: 9, 27: 12, 75: 32, 89: 32, 67: 80}
                if dma_only:
                    del limits[75]
                if with_usb:
                    limits[90] = 8
                else:
                    self.assertNotIn(90, delivered)
                for source, width in limits.items():
                    for start in range(len(delivered) - width + 1):
                        self.assertIn(source, delivered[start:start + width], (source, start))

    def test_service_entry_alone_is_insufficient(self):
        self.board.applications = {"UpgradeManager.exe": {"rtc_ticks": 1},
                                   "MicomManager.exe": {"rtc_ticks": 2}}
        self.board.ticks = OBSERVE_TICKS
        self.board.refresh(self.cpu)
        self.assertFalse(self.board.stop)
        self.board.ticks += 2
        self.board.refresh(self.cpu)
        self.assertEqual(self.board.stop, ["incomplete COM2 or service startup"])
        self.assertNotIn(SERVICES, self.board.stop)


class StartupOrderTests(unittest.TestCase):
    """The exit status must not depend on a program or ROM module that never ran."""

    def play(self, profile, *events):
        cpu = Mock()
        cpu.mem_read.return_value = bytes(128)
        digest = hashlib.sha256(bytes(128)).hexdigest()
        programs = {pc: (name, digest) for pc, (name, _) in APPLICATIONS.items()}
        board = DesktopBoard(cpu, [], None, None, profile=profile)
        with patch.dict(APPLICATIONS, programs):
            for board.ticks, event in enumerate(events, 1):
                if event == "rom":
                    for pc, (address, _) in board.rom.items():
                        cpu.reg_read.return_value = address
                        board.entry(cpu, pc, 4, None)
                elif event in ("sent", "ack", "serial"):
                    board.com2.sent = int(event != "ack")
                    board.com2.acknowledged = int(event != "sent")
                else:
                    pc = next(pc for pc, (name, _) in programs.items() if name == event)
                    cpu.reg_read.return_value = 0x1000000 | pc & 4095
                    board.application(cpu, pc, 4, None)
                if cpu.emu_stop.called:
                    break
                board.refresh(cpu)
                if cpu.emu_stop.called:
                    break
        while not cpu.emu_stop.called and board.ticks <= STARTUP_TICKS:
            board.ticks += 32
            board.refresh(cpu)
        cpu.emu_stop.assert_called_once_with()
        return board.stop

    def test_only_the_verified_sequence_succeeds(self):
        for profile, events, stop in (
                ("launcher", ("rom", UPGRADE), LAUNCHER),
                ("launcher", (UPGRADE, "rom"), "incomplete ULC startup"),
                ("launcher", ("rom", MICOM), "ULC launcher startup limit"),
                ("services", ("rom", UPGRADE, "serial", MICOM), SERVICES),
                ("services", (UPGRADE, "rom", "serial", MICOM), "incomplete ULC startup"),
                ("services", ("rom", "serial", MICOM, UPGRADE), "incomplete COM2 or service startup"),
                ("services", ("rom", "serial", MICOM), "incomplete COM2 or service startup"),
                ("services", ("rom", UPGRADE, "sent", MICOM), "incomplete COM2 or service startup"),
                ("services", ("rom", UPGRADE, "ack", MICOM), "incomplete COM2 or service startup"),
                ("services", ("rom", UPGRADE, MICOM), "incomplete COM2 or service startup"),
                ("services", ("rom", UPGRADE, "serial"), "ULC launcher startup limit")):
            with self.subTest(profile=profile, events=events):
                self.assertEqual(self.play(profile, *events), [stop])


class FileTraceTests(unittest.TestCase):
    def setUp(self):
        self.cpu = Mock()
        self.apps = {}
        self.trace = StartupFiles(self.cpu, PC_PHYS, self.apps)

    def event(self, pc, *, literal=0x178c14, sp=0x12300, phys=None, result=0xffffffff):
        values = {PC_PHYS: ROM[pc] if phys is None else phys, reg.UC_MIPS_REG_RA: 0xe2730,
                  reg.UC_MIPS_REG_SP: sp if pc == OPEN else sp - 40, reg.UC_MIPS_REG_A0: literal,
                  reg.UC_MIPS_REG_A1: 0x80000000, reg.UC_MIPS_REG_V0: result}
        self.cpu.reg_read.side_effect = values.__getitem__
        self.trace.observe(self.cpu, pc, 4, None)

    def test_only_match_a_verified_program_literal_and_return(self):
        self.event(OPEN)
        self.apps[APP] = {}
        self.event(RETURN)
        self.event(OPEN, phys=0x200000)
        self.event(RETURN)
        self.event(OPEN, literal=0x1234)
        self.event(RETURN)
        self.assertFalse(self.trace.results)
        self.event(OPEN)
        self.event(RETURN, sp=0x12400)
        self.event(RETURN, phys=0x200000)
        self.assertFalse(self.trace.results)
        self.event(RETURN)
        self.assertEqual(self.trace.results[0xe2730],
                         {"program": APP, "path": r"\Storage Card2\MgrSys.cfg", "access": "read", "opened": False})
        self.cpu.mem_read.assert_not_called()
        self.cpu.mem_write.assert_not_called()

    def test_reused_stack_does_not_complete_an_abandoned_open(self):
        self.apps[APP] = {}
        self.event(OPEN)
        self.event(OPEN, literal=0x1234)
        self.event(RETURN, result=0x600803)
        self.assertFalse(self.trace.results)

    def test_repeated_opens_preserve_first_result(self):
        self.apps[APP] = {}
        self.event(OPEN)
        self.event(RETURN, result=0x600803)
        self.event(OPEN)
        self.event(RETURN)
        self.assertTrue(self.trace.results[0xe2730]["opened"])
