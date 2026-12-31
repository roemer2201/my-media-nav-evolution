"""Negative controls for the isolated LG hub experiment, without firmware."""
import hashlib
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from unicorn import mips_const as reg
from desktop import HOME, PC_PHYS, TOUCH_PHYS
from lg_mount_check import IMAGES, MountTrace, SITES, scan_root, summarize


class MountTests(unittest.TestCase):
    def test_require_the_correct_image_and_live_code(self):
        with self.assertRaisesRegex(ValueError, "unsupported MgrUSB"):
            MountTrace(b"wrong")
        sample = b"fixture"
        with patch.dict(IMAGES, {"MgrUSB": (hashlib.sha256(sample).hexdigest(), {})}), \
                patch("lg_mount_check.signature", return_value=b"code"):
            probe = MountTrace(sample)
        cpu, board = Mock(), Mock(ticks=42)
        probe.attach(cpu, board)
        self.assertEqual(cpu.hook_add.call_count, len(SITES))
        values = {PC_PHYS: 4095, reg.UC_MIPS_REG_A2: 1, reg.UC_MIPS_REG_A3: 0,
                  reg.UC_MIPS_REG_S3: 1, reg.UC_MIPS_REG_S0: 1}
        cpu.reg_read.side_effect = values.__getitem__
        probe.observe(cpu, 0x206c4, 4, board)
        cpu.mem_read.assert_not_called()
        values[PC_PHYS] = 8192
        cpu.mem_read.return_value = b"oops"
        probe.observe(cpu, 0x206c4, 4, board)
        self.assertEqual(probe.report(board), {})
        cpu.mem_read.return_value = b"code"
        probe.observe(cpu, 0x206c4, 4, board)
        board.ticks = 50
        probe.observe(cpu, 0x206c4, 4, board)
        probe.observe(cpu, 0x20cf8, 4, board)
        values[reg.UC_MIPS_REG_A2] = 0
        values[reg.UC_MIPS_REG_A3] = 1
        probe.observe(cpu, 0x206c4, 4, board)
        values[reg.UC_MIPS_REG_S0] = values[reg.UC_MIPS_REG_S3] = 123456
        probe.observe(cpu, 0x20cf8, 4, board)
        self.assertEqual(set(probe.counts), {"post.MD.attach", "dispatch.MD2.attach",
                                             "post.MD2.remove", "dispatch.other.other"})
        self.assertEqual(probe.counts["post.MD.attach"], {"count": 2, "first_tick": 42, "last_tick": 50})
        cpu.mem_write.assert_not_called()

    def test_scan_root_is_bounded_and_distinguishes_md2(self):
        values = {reg.UC_MIPS_REG_FP: 8, reg.UC_MIPS_REG_SP: 9, TOUCH_PHYS: 8192}
        cpu = Mock()
        cpu.reg_read.side_effect = values.__getitem__
        self.assertEqual(scan_root(cpu), "unknown")
        values[reg.UC_MIPS_REG_FP] = 9
        for address in (0, 0x10000000, 0x1fff):
            values[TOUCH_PHYS] = address
            self.assertEqual(scan_root(cpu), "unknown")
        cpu.mem_read.assert_not_called()
        values[TOUCH_PHYS] = 8192
        for name, result in (("MD", "MD"), ("MD2", "MD2"), ("MD3", "other"), ("MD22", "other")):
            for lead in ("", "\\"):
                cpu.mem_read.return_value = f"{lead}{name}\\*.*".encode("utf-16le")[:10]
                self.assertEqual(scan_root(cpu), result)
                cpu.mem_read.assert_called_with(8192 + 0x230, 10)

    def test_usb_reads_do_not_count_as_lg_mounts_or_scans(self):
        port = {"configured": True, "read_only": True, "sectors_read": 42}
        hub = {"configured": True, "ports": [port, port.copy()]}
        result = {"stop": HOME, "rtc_ticks": 300, "touch_samples": 0, "usb_hub": hub,
                  "lg_resume_trace": {}, "uart": "ignored"}
        self.assertEqual(summarize(result), {"ticks": 300, "port_reads": [42, 42], "observations": {}})
        for change in ({"stop": "limit"}, {"bus_fault": 1}, {"touch_samples": 1},
                       {"usb_hub": {}}, {"usb_hub": {**hub, "ports": [port]}}):
            with self.assertRaises(ValueError):
                summarize({**result, **change})
        for key in port:
            with patch.dict(port, {key: 0}), self.assertRaises(ValueError):
                summarize(result)


if __name__ == "__main__":
    unittest.main()
