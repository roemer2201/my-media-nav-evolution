"""Private USB writes, reset boundaries and the default write protection."""
import hashlib
import os
import struct
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from media import open_disk
from test_storage import check_unreserved
from usb import Stick


def command(stick, op=0x2a, start=6, count=2, length=1024, flags=0, size=10):
    cdb = struct.pack(">BBIxHB", op, 0, start, count, 0)
    packet = struct.pack("<4sIIBBB16s", b"USBC", 72, length, flags, 0, size, cdb)
    stick.transfer(2, 0, packet, 31)


def status(stick):
    return struct.unpack("<4sIIB", stick.transfer(1, 1, b"", 13))


class SessionTests(unittest.TestCase):
    def setUp(self):
        from pyfatfs.PyFat import PyFat
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "media.img"
        self.path.touch()
        volume = PyFat()
        volume.mkfs(str(self.path), 32, size=64 << 20)
        volume.close()

    def test_fragmented_write_readback_is_private_and_reset_safe(self):
        digest = hashlib.sha256(self.path.read_bytes()).digest()
        data = b"A" * 511 + b"B" * 513
        with open_disk(self.path, session_writes=True) as disk, \
                open_disk(self.path, session_writes=True) as other:
            stick = Stick(disk)
            old = disk.read(6, 2)
            command(stick)
            stick.transfer(2, 0, data[:511], 511)
            self.assertEqual(disk.read(6, 2), old)
            with self.assertRaisesRegex(ValueError, "incomplete"):
                status(stick)
            stick.transfer(2, 0, data[511:], 513)
            self.assertEqual(status(stick), (b"USBS", 72, 0, 0))
            stick.reset()
            command(stick, 0x28, flags=128)
            self.assertEqual(stick.transfer(1, 1, b"", 1024), data)
            self.assertEqual(status(stick), (b"USBS", 72, 0, 0))
            self.assertEqual(other.read(6, 2), old)
            self.assertEqual(Stick(other).report()["sectors_written"], 0)
            for reset in (stick.reset, lambda: stick.setup(bytes.fromhex("21ff000000000000"))):
                command(stick)
                stick.transfer(2, 0, bytes(512), 512)
                reset()
                self.assertEqual(disk.read(6, 2), data)
            self.assertEqual(stick.report()["write_commands"], 3)
            self.assertEqual(stick.report()["writes_completed"], 1)
            self.assertEqual(stick.report()["sectors_written"], 2)
        with open_disk(self.path) as disk:
            self.assertEqual(disk.read(6, 2), old)
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).digest(), digest)

    def test_protection_and_both_mode_sense_layouts(self):
        for writable in (False, True):
            with open_disk(self.path, session_writes=writable) as disk:
                stick = Stick(disk)
                self.assertEqual(stick.report()["read_only"], not writable)
                for op, length, wp in ((0x1a, 4, 2), (0x5a, 8, 3)):
                    command(stick, op, length=length, flags=128)
                    self.assertEqual(stick.transfer(1, 1, b"", length)[wp], 0 if writable else 128)
                    self.assertEqual(status(stick)[-1], 0)
                if not writable:
                    with self.assertRaises(ValueError):
                        disk.write(6, bytes(512))
                    command(stick)
                    stick.transfer(2, 0, bytes(1024), 1024)
                    self.assertEqual(status(stick), (b"USBS", 72, 1024, 1))
                    self.assertEqual(stick.sense, (7, 0x27))
                    self.assertEqual(stick.report()["writes_completed"], 0)

    def test_iso_has_disposable_view_even_on_failure(self):
        import pycdlib
        iso = pycdlib.PyCdlib()
        iso.new()
        iso.add_directory(iso_path="/EMPTY")
        path = self.path.with_suffix(".iso")
        iso.write(str(path))
        iso.close()
        original = path.read_bytes()
        with self.assertRaisesRegex(RuntimeError, "end session"):
            with open_disk(path, session_writes=True) as disk:
                temp = Path(disk.stream.name)
                self.assertFalse(disk.stream.writable())
                disk.write(0, b"Z" * 512)
                self.assertEqual(disk.read(0, 1), b"Z" * 512)
                disk.stream.seek(0)
                self.assertNotEqual(disk.stream.read(512), disk.read(0, 1))
                raise RuntimeError("end session")
        self.assertFalse(temp.exists())
        self.assertEqual(path.read_bytes(), original)

    def test_large_images_need_no_memory_reservation(self):
        # A stick image can exceed RAM and swap. Only modified pages cost memory.
        with open_disk(self.path, session_writes=True):
            check_unreserved(self, self.path)

    def test_bad_writes_do_not_commit(self):
        with open_disk(self.path, session_writes=True) as disk:
            for start, n in ((-1, 512), (disk.sectors, 512), (1, 513), (1, 0)):
                with self.assertRaises(ValueError):
                    disk.write(start, bytes(n))
            stick = Stick(disk)
            before = disk.read(6, 2)
            for change in (dict(start=disk.sectors - 1), dict(count=1), dict(flags=128),
                           dict(size=6), dict(op=0x8a)):
                command(stick, **change)
                if change.get("flags"):
                    self.assertEqual(stick.transfer(1, 1, b"", 1024), bytes(1024))
                else:
                    stick.transfer(2, 0, bytes(1024), 1024)
                self.assertEqual(status(stick), (b"USBS", 72, 1024, 1))
            command(stick)
            for size in (1, 1025):
                with self.assertRaisesRegex(ValueError, "length"):
                    stick.transfer(2, 0, bytes(1025), size)
            self.assertEqual(stick.report()["sectors_written"], 0)
            self.assertEqual(disk.read(6, 2), before)

    def test_cli_policy_and_hub(self):
        import main
        args = ["main.py", "desktop", "-s", "--input", __file__]
        with patch.dict(os.environ, {}, clear=True), patch.object(sys, "argv", args + ["--usb-session-writes"]), \
                patch("sys.stderr"), patch("main.open_disk") as opened, self.assertRaises(SystemExit):
            main.main()
        opened.assert_not_called()
        for flags, env, enabled in ((["--usb-session-writes"], {}, True),
                                    ([], {"MEDIANAV_LAB_USB_SESSION_WRITES": "1"}, True),
                                    (["--no-usb-session-writes"], {"MEDIANAV_LAB_USB_SESSION_WRITES": "1"}, False)):
            with patch.dict(os.environ, env, clear=True), patch.object(sys, "argv", args + flags +
                    ["--usb", "one.img", "--usb-second", "two.iso"]), patch("main.Window"), \
                    patch("main.open_disk", side_effect=[nullcontext(1), nullcontext(2)]) as opened, \
                    patch("main.boot", return_value={"stop": main.DESKTOP}):
                main.main()
            self.assertEqual([c.kwargs.get("session_writes", False) for c in opened.call_args_list],
                             [enabled, enabled])
