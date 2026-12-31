"""Private USB FAT audit tests: no firmware and no regular file reads."""
import hashlib
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tools")]
from media import open_disk
from usb import Stick
from test_usb_writes import command, status
from test_lab import printer
from kernel import Kernel


class AuditTests(unittest.TestCase):
    def setUp(self):
        from pyfatfs.PyFat import PyFat
        from pyfatfs.PyFatFS import PyFatFS
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "stick.img"
        self.path.touch()
        f = PyFat()
        f.mkfs(str(self.path), 32, size=64 << 20)
        f.close()
        with PyFatFS(str(self.path)) as fs:
            fs.makedir("/child")
            fs.writebytes("/file", b"private" * 100)

    def test_regions_only_completed_writes_and_no_file_data(self):
        digest = hashlib.sha256(self.path.read_bytes()).digest()
        with open_disk(self.path, session_writes=True, write_regions=True) as disk:
            audit = disk.write_audit
            dirs, complete = audit.directories()
            self.assertTrue(complete)
            self.assertGreaterEqual(len(dirs), 2)
            data = audit.data_base + 10
            self.assertNotIn(data, dirs)
            payload = disk.read(data, 1)
            stick = Stick(disk)
            command(stick, start=data, count=1, length=512)
            stick.transfer(2, 0, payload[:100], 100)
            self.assertEqual(stick.report()["write_regions"]["sectors_written"], 0)
            stick.transfer(2, 0, payload[100:], 412)
            status(stick)
            for lba in (0, audit.fat_base, audit.fat_base + audit.fat_size, *sorted(dirs)):
                disk.write(lba, disk.read(lba, 1))
            old_read = disk.read
            def read(lba, n):
                # Reporting may read boot, FAT and reachable directories, never a regular file sector.
                self.assertTrue(all(i < audit.data_base or i in dirs for i in range(lba, lba + n)))
                return old_read(lba, n)
            with patch.object(disk, "read", side_effect=read):
                report = stick.report()["write_regions"]
            self.assertEqual(report["sectors_by_region"], {"reserved": 1, "fat_1": 1, "fat_2": 1,
                                                          "directory": len(dirs), "data_or_unidentified": 1})
            self.assertEqual(sum(report["sectors_by_region"].values()), report["sectors_written"])
            self.assertEqual(report["tracked_distinct"], report["sectors_written"])
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).digest(), digest)
        with open_disk(self.path) as disk:
            self.assertNotIn("write_regions", Stick(disk).report())

    def test_bounded_counters_corrupt_chain_and_changed_layout(self):
        with open_disk(self.path, session_writes=True, write_regions=True) as disk:
            audit = disk.write_audit
            with patch("fat_audit.MAX_TRACKED", 1):
                audit.record(0, 3)
                audit.record(0, 1)
            report = audit.report()
            self.assertEqual(report["sectors_by_region"], {"reserved": 2, "untracked": 2})
            self.assertEqual(report["tracked_distinct"], 1)
            # Make the root FAT link point back to itself.
            lba, offset = divmod(audit.root * 4, 512)
            content = bytearray(disk.read(audit.active_fat + lba, 1))
            struct.pack_into("<I", content, offset, audit.root)
            disk.write(audit.active_fat + lba, content)
            self.assertFalse(audit.report()["directory_scan_complete"])
            boot = bytearray(disk.read(0, 1))
            boot[13] ^= 1
            disk.write(0, boot)
            report = audit.report()
            self.assertFalse(report["initial_layout_unchanged"])
            self.assertFalse(report["directory_scan_complete"])

    def test_ignore_stale_children_past_end_and_include_hidden_directories(self):
        with open_disk(self.path, session_writes=True, write_regions=True) as disk:
            audit = disk.write_audit
            root = audit.root
            extra, stale, hidden = root + 15, root + 16, root + 17
            fat = bytearray(disk.read(audit.active_fat, 1))
            for cluster, link in ((root, extra), (extra, 0xfffffff), (hidden, 0xfffffff)):
                struct.pack_into("<I", fat, 4 * cluster, link)
            disk.write(audit.active_fat, fat)
            def lba(cluster):
                return audit.data_base + (cluster - 2) * audit.spc
            for parent, child in ((root, hidden), (extra, stale)):
                entry = bytearray(512)
                entry[0] = 65
                entry[11] = 0x12
                struct.pack_into("<H", entry, 26, child)
                disk.write(lba(parent), entry)
            dirs, complete = audit.directories()
            self.assertTrue(complete)
            self.assertIn(lba(hidden), dirs)
            self.assertIn(lba(extra), dirs)
            self.assertNotIn(lba(stale), dirs)

    def test_kernel_report_and_cli_binding(self):
        import main
        with self.assertRaisesRegex(ValueError, "private writable"):
            with open_disk(self.path, write_regions=True):
                pass
        blob = printer(b"")
        with open_disk(self.path, session_writes=True, write_regions=True) as disk:
            with patch("kernel.NK_SHA256", hashlib.sha256(blob).hexdigest()):
                result = Kernel(blob).trace(5000, target="desktop", disk=disk)
            self.assertEqual(result["usb"]["write_regions"]["sectors_written"], 0)
        args = ["main.py", "desktop", "--input", __file__, "--usb", str(self.path), "--usb-write-regions"]
        with patch.dict(os.environ, {}, clear=True), patch("main.Window"), patch("main.open_disk") as opened, \
                patch("main.boot", return_value={"stop": main.DESKTOP}), patch("sys.stderr"), patch("builtins.print"):
            with patch.object(sys, "argv", args), self.assertRaises(SystemExit):
                main.main()
            opened.assert_not_called()
            with patch.object(sys, "argv", args + ["--usb-session-writes"]):
                main.main()
            self.assertTrue(opened.call_args.kwargs["write_regions"])
            self.assertTrue(opened.call_args.kwargs["session_writes"])
