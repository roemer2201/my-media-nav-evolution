"""Offline tests with synthetic images and our own cross-compiled example."""

import hashlib
import os
import struct
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["SDL_VIDEODRIVER"] = "dummy"
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tools")]

import blue
from main import Bench, boot, firmware_files
from build import GUI_API, compile_app
from display import Display, pg, show
from guest import Guest
from kernel import Kernel, KSEG0


def image(code, *, entry=KSEG0):
    """Frame a single synthetic MIPS record."""
    return (b"B000FF\n" + struct.pack("<5I", KSEG0, len(code), KSEG0, len(code), sum(code))
            + code + struct.pack("<3I", 0, entry, 0))


class KernelTests(unittest.TestCase):
    def test_records_and_limit(self):
        blob = image(struct.pack("<II", 0x1000ffff, 0))  # spin
        kernel = Kernel(blob)
        self.assertEqual(kernel.records, 1)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            kernel.trace()
        with patch("kernel.NK_SHA256", hashlib.sha256(blob).hexdigest()):
            result = kernel.trace(64)
        self.assertIn("limit", result["stop"])
        self.assertFalse(result["os_booted"])

    def test_uart_and_oem_milestone(self):
        text = b"boot\n-OEMInit\r\n"
        code = struct.pack("<11I",
                           0x3c08b010, 0x35082000,  # t0 = uncached UART2
                           0x3c098000, 0x3529002c,  # t1 = text after the code
                           0x912a0000,              # loop: lbu t2, 0(t1)
                           0x11400003, 0x25290001,  # beqz t2, done / addiu t1, 1
                           0x1000fffc, 0xad0a0004,  # b loop / sw t2, 4(t0)
                           0x1000ffff, 0)           # done: spin
        blob = image((code + text).ljust(64, b"\0"))
        with patch("kernel.NK_SHA256", hashlib.sha256(blob).hexdigest()):
            result = Kernel(blob).trace(1000)
            explored = Kernel(blob).trace(1000, explore=True)
        self.assertEqual((result["stop"], result["uart"]), ("OEMInit complete", text.decode()))
        self.assertFalse(result["os_booted"])
        self.assertIn("limit", explored["stop"])

    def test_invalid_images(self):
        blob = image(bytes(16))
        for bad in (b"ULC2", blob[:-1], blob + b"x", image(bytes(16), entry=KSEG0 + 16),
                    blob[:27] + b"X" + blob[28:], blob[:11] + bytes(4) + blob[15:],
                    blob[:-12] + blob[15:]):
            with self.subTest(length=len(bad)), self.assertRaises(ValueError):
                Kernel(bad)
        with self.assertRaisesRegex(ValueError, "signature"):
            Kernel(blob).coredll()

    def test_firmware_identity(self):
        fake = bytearray(blue.OFFSET + 4)
        fake[blue.OFFSET:] = blue.PREIMAGE
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            blue.compare(fake)


class AppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = compile_app(HERE / "apps" / "radio.c")

    def test_radio(self):
        demo = Display(self.app)
        self.assertTrue(demo.waiting)
        self.assertEqual(list(demo.debug), ["FM demo started"])
        self.assertEqual(demo.labels[4], "98.4")
        self.assertEqual(demo.frame.get_at((332, 300))[:3], (100, 225, 196))
        demo.tap(711, 145)
        self.assertEqual(demo.labels[4], "98.5")
        demo.tap(234, 353)
        self.assertEqual(demo.labels[4], "92.4")
        demo.tap(667, 430)
        self.assertEqual(demo.labels[-1], "UNMUTE")
        self.assertEqual(len(demo.objects), 1)
        demo.tap(721, 25)
        self.assertFalse(demo.waiting)
        self.assertEqual(demo.status, 0)

    def test_desktop_loop(self):
        pg.display.init()
        pg.event.post(pg.event.Event(pg.MOUSEBUTTONUP, pos=(714, 22), button=1))
        pg.event.post(pg.event.Event(pg.QUIT))
        show(Display(self.app))

    def test_release_outside_window_is_ignored(self):
        demo = Display(self.app)
        pg.display.init()
        for pos in ((-1, 150), (800, 150), (710, -1), (710, 480), (711, 145)):
            pg.event.post(pg.event.Event(pg.MOUSEBUTTONUP, pos=pos, button=1))
        pg.event.post(pg.event.Event(pg.QUIT))
        show(demo)
        self.assertTrue(demo.waiting)
        self.assertEqual(demo.labels[4], "98.5")  # Only the last release counts.

    def test_wrong_gdi_handles_are_reported(self):
        demo = Display(self.app)
        brush, font = demo.handle((0, 0, 0)), demo.handle(pg.font.Font(None, 20))
        names = {name: key for key, name in GUI_API.items()}
        for name, args, message in (("SelectObject", (1, brush), "expected a font handle"),
                                    ("SelectObject", (1, 999), "expected a font handle"),
                                    ("FillRect", (1, 0, font), "expected a solid brush handle"),
                                    ("FillRect", (1, 0, 6), "expected a solid brush handle"),
                                    ("DeleteObject", (999,), "unknown handle")):
            values = (*args, 0, 0, 0)
            with self.subTest(name=name, args=args), patch.object(demo, "arg", values.__getitem__):
                with self.assertRaisesRegex(ValueError, message):
                    demo.api("coredll.dll", names[name])

    def test_reject_wrong_pe(self):
        for offset, value in ((0x84, 0x14c), (0x98 + 68, 3), (0x98 + 56, 0)):
            wrong = bytearray(self.app)
            struct.pack_into("<H", wrong, offset, value)
            with self.assertRaises(ValueError):
                Guest(bytes(wrong))

    def test_unimplemented_calls_stop(self):
        guest = Guest(self.app)
        with self.assertRaisesRegex(ValueError, "unimplemented guest call"):
            guest.invoke(guest.entry)

    def test_bounded_execution(self):
        guest = Guest(self.app)
        guest.cpu.mem_write(guest.entry, struct.pack("<II", 0x1000ffff, 0))
        with self.assertRaisesRegex(ValueError, "budget"):
            guest.invoke(guest.entry)


class CommandTests(unittest.TestCase):
    def cli(self, *args, **values):
        env = {k: v for k, v in os.environ.items() if not k.startswith("MEDIANAV_LAB_")}
        return subprocess.run([sys.executable, "-I", HERE / "main.py", *args],
                              env={**env, **values}, text=True, capture_output=True, timeout=30)

    def test_build_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "mine.exe"
            source = Path(work) / "mine.c"
            source.write_text('#include "ce.h"\nint start(void) { return GetSystemMetrics(0) == 800 ? 0 : 1; }\n')
            result = self.cli("build", "--input", source, "--output", output)
            self.assertEqual(result.returncode, 0, result.stderr)
            expected = output.read_bytes()
            self.assertEqual(Display(expected).status, 0)
            again = self.cli("build", "--output", output)
            self.assertNotEqual(again.returncode, 0)
            self.assertEqual(output.read_bytes(), expected)
            result = self.cli("run", "--input", output, "-s", MEDIANAV_LAB_VERBOSE="1")
            self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)

    def test_no_accidental_firmware_execution(self):
        for args in (("firmware",), ("boot", "--input", HERE / "test_lab.py"),
                     ("blue", "--input", HERE / "test_lab.py"), ("demo", "-s", "-v")):
            result = self.cli(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("Traceback", result.stderr)


@unittest.skipUnless(os.environ.get("MEDIANAV_LAB_TEST_IMAGE"), "optional local firmware")
class FirmwareTests(unittest.TestCase):
    def test_local_image_and_interactive_queue(self):
        nk, data = firmware_files(Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"]))
        report = boot(nk, False, True)
        self.assertEqual(report["stop"], "OEMInit complete")
        self.assertEqual((report["records"], report["named_exports"]), (106, 1934))
        self.assertIn("LGE ULC2", report["uart"])
        self.assertFalse(report["os_booted"])
        self.assertEqual(blue.compare(data)["BT5"]["writes"], 28)
        bench = Bench(compile_app(HERE / "apps" / "radio.c"), report, data)
        bench.tap(405, 500)
        for count in range(1, 26):
            bench.tap(100, 411)
            for threshold, player in bench.players.items():
                self.assertEqual(player.playing, count >= threshold)
        bench.tap(100, 411)  # capacity limit
        bench.tap(375, 415)
        self.assertTrue(all(len(p.queue) == 24 for p in bench.players.values()))
        bench.tap(671, 415)
        self.assertTrue(all(not p.playing and not p.queue for p in bench.players.values()))
        bench.tap(751, 512)
        bench.tap(733, 139)
        self.assertEqual(bench.demo.labels[4], "98.5")
        bench.tap(720, 42)
        self.assertFalse(bench.waiting)
        self.assertEqual(bench.status, 0)
