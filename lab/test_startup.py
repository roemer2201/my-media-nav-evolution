"""Firmware-free checks for UART1 delivery and startup diagnostics."""

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

import unicorn as uc
from unicorn import mips_const as reg

sys.path.insert(0, str(Path(__file__).resolve().parent))
from desktop import DesktopBoard, GPIC, OBSERVE_TICKS, PC_PHYS, PERIOD, SERVICES, TICKS
from startup import APP, OPEN, RETURN, ROM, StartupFiles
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
