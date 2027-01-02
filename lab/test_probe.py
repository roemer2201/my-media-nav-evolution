"""Exercise the actual MIPS probe with controlled CE calls and no firmware."""

import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pefile
from unicorn import UC_HOOK_MEM_READ

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from display import Display, WINDOW
from guest import RW

BASE = 0x3000000
SIZE = 16 << 20


class Probe(Display):
    """Check the probe's calls by ordinal, independently of the link table."""

    def __init__(self, app, data=b"\x08\xab\x00\xff", fail=None):
        self.data, self.fail = data, fail
        self.closed = self.released = self.killed = False
        self.frames = []
        self.presented = []
        self.ticks = 678
        self.time = (9, 41, 5)
        super().__init__(app)

    def api(self, dll, key):
        args = tuple(self.arg(i) for i in range(4))
        a, b, c, d = args
        if key == 524 and args == (0, SIZE, 0x3000, 4):
            if self.fail == "memory":
                return 0
            self.cpu.mem_map(BASE, SIZE, RW)
            if self.fail == "corrupt":
                # Damage the last page just before the probe reads it back.
                last = BASE + SIZE - 4096
                self.cpu.hook_add(UC_HOOK_MEM_READ, lambda *args: self.put(last, 0),
                                  begin=last, end=last + 3)
            return BASE
        if key == 525 and args[:3] == (BASE, 0, 0x8000):
            self.cpu.mem_unmap(BASE, SIZE)
            self.released = True
            return 1
        if key == 168 and self.string(a) == r"\MD\PROBE.BIN" and b == 0x80000000 and self.arg(4) == 3:
            # Inspect the allocation before the DIB reuses the first pages.
            self.stamps = [self.word(BASE + offset) for offset in range(0, SIZE, 4096)]
            return 0xffffffff if self.data is None else 42
        if key == 170 and a == 42 and c == 4:
            self.cpu.mem_write(b, self.data[:c])
            self.put(d, len(self.data[:c]))
            return int(self.fail != "read")
        if key == 553 and a == 42:
            self.closed = True
            return 1
        if key == 875 and args == (WINDOW, 1, 250, 0):
            return int(self.fail != "timer")
        if key == 876 and (a, b) == (WINDOW, 1):
            self.killed = True
            return 1
        if key == 23:
            self.cpu.mem_write(a, struct.pack("<8H", 2027, 1, 5, 1, *self.time, 0))
            return 0
        if key == 535:
            return self.ticks
        # A window DC (101) and a memory DC with a selected bitmap (102).
        if key == 262 and a == WINDOW:
            return 101
        if key == 263 and (a, b) == (WINDOW, 101):
            return 1
        if key == 910 and a == 101:
            self.dc = self.allocate_handle()
            return self.dc
        if key == 902 and args[:3] == (101, 800, 480):
            return 0 if self.fail == "buffer" else 102
        if key == 921 and a == self.dc and b in (102, 103):
            return 103 if b == 102 else 102
        if key == 903:
            if tuple(self.arg(i) for i in range(9)) == (101, 0, 0, 800, 480, self.dc, 0, 0, 0xcc0020):
                self.presented.append(tuple(self.labels))
                return int(self.fail != "copy")
        if key == 911 and a == self.dc:
            self.dc = None
            return 1
        if key == 912 and a == 102:
            return 1
        if key == 1667:
            self.require_dc(a)
            self.labels.clear()
            self.frames.append((tuple(self.arg(i) for i in range(1, 13)),
                                struct.unpack("<13I", self.cpu.mem_read(self.arg(10), 52)),
                                bytes(self.cpu.mem_read(self.arg(9), 320 * 200 * 2))))
            return int(self.fail != "draw")
        return super().api(dll, key)


class ProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as work:
            exe = Path(work) / "Probe.exe"
            env = {k: v for k, v in os.environ.items() if not k.startswith("MEDIANAV_LAB_")}
            subprocess.run([sys.executable, "-I", str(HERE / "main.py"), "build", "--silent",
                            "--input", str(HERE / "apps/probe.c"), "--output", str(exe)], check=True, env=env)
            cls.app = exe.read_bytes()

    def test_ce_image_and_live_inputs(self):
        with pefile.PE(data=self.app) as pe:
            opt = pe.OPTIONAL_HEADER
            self.assertEqual((pe.FILE_HEADER.Machine, opt.Subsystem, opt.MajorSubsystemVersion), (0x166, 9, 6))
            dll, = pe.DIRECTORY_ENTRY_IMPORT
            self.assertEqual(dll.dll.lower(), b"coredll.dll")
            self.assertLessEqual(len(dll.imports), 32)
        app = Probe(self.app)
        self.assertCountEqual(app.presented[0], ("MIPS CE   /   320 x 200", "16 MiB OK", "MD  08AB00FF",
                                                 "09:41:05   0000000678 ms", "EXIT", "TOUCH  --- / ---"))
        self.assertEqual(app.stamps, [0xceed0000 ^ (i // 4) for i in range(0, SIZE, 4096)])
        self.assertTrue(app.closed)
        args, header, pixels = app.frames[0]
        self.assertEqual(args[:9], (0, 0, 800, 480, 0, 0, 320, 200, BASE))
        self.assertEqual(args[10:], (0, 0xcc0020))
        self.assertEqual(header[:6], (40, 320, 200, 0x100001, 3, 128000))
        self.assertEqual(header[10:], (0xf800, 0x7e0, 0x1f))
        app.ticks = 4294967295
        app.time = (23, 59, 58)
        app.messages.append((0x113, 0, 0))
        app.resume()
        self.assertIn("23:59:58   4294967295 ms", app.presented[1])
        self.assertNotEqual(pixels, app.frames[1][2])
        app.tap(0, 479)
        self.assertIn("TOUCH  000 / 479", app.presented[2])
        app.tap(799, 60)
        self.assertIn("TOUCH  799 / 060", app.debug)
        app.tap(700, 59)
        self.assertFalse(app.waiting)
        self.assertEqual(app.status, 0)
        self.assertTrue(app.released and app.killed)
        self.assertIsNone(app.dc)
        self.assertEqual(len(app.objects), 1)

    def test_stick_errors_are_visible(self):
        for data, fail, error in ((None, None, "OPEN"), (b"abc", None, "READ"), (b"1234", "read", "READ")):
            with self.subTest(data=data):
                app = Probe(self.app, data, fail)
                self.assertEqual(app.closed, data is not None)
                self.assertIn(f"MD  {error} FAILED", app.labels)
                app.tap(740, 30)
                self.assertEqual(app.status, 1)
                self.assertTrue(app.released and app.killed)

    def test_startup_failures(self):
        for failure, message in (("memory", "memory"), ("corrupt", "memory"),
                                 ("draw", "drawing"), ("timer", "timer"),
                                 ("buffer", "buffer"), ("copy", "drawing")):
            with self.subTest(failure=failure):
                app = Probe(self.app, fail=failure)
                self.assertFalse(app.waiting)
                self.assertIn(f"Probe {message} failed", app.debug)
                self.assertEqual(app.status, 1)
                self.assertEqual(app.released, failure != "memory")
                self.assertEqual(app.killed, failure in ("draw", "copy"))
                self.assertIsNone(app.dc)
                self.assertEqual(len(app.objects), 1)
