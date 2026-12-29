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
from desktop import DesktopBoard
from display import Display, STOCK_FONT, WINDOW, pg, show
from guest import Guest
from kernel import Kernel, KSEG0


def image(code, *, entry=KSEG0):
    """Frame a single synthetic MIPS record."""
    return (b"B000FF\n" + struct.pack("<5I", KSEG0, len(code), KSEG0, len(code), sum(code))
            + code + struct.pack("<3I", 0, entry, 0))


def printer(text):
    """Frame a program that writes the text to UART2 and then spins."""
    code = struct.pack("<11I",
                       0x3c08b010, 0x35082000,  # t0 = uncached UART2
                       0x3c098000, 0x3529002c,  # t1 = text after the code
                       0x912a0000,              # loop: lbu t2, 0(t1)
                       0x11400003, 0x25290001,  # beqz t2, done / addiu t1, 1
                       0x1000fffc, 0xad0a0004,  # b loop / sw t2, 4(t0)
                       0x1000ffff, 0)           # done: spin
    data = code + text + b"\0"
    return image(data.ljust((len(data) + 3) & ~3, b"\0"))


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
        blob = printer(text)
        with patch("kernel.NK_SHA256", hashlib.sha256(blob).hexdigest()):
            result = Kernel(blob).trace(1000)
            explored = Kernel(blob).trace(1000, target="explore")
        self.assertEqual((result["stop"], result["uart"]), ("OEMInit complete", text.decode()))
        self.assertFalse(result["os_booted"])
        self.assertIn("limit", explored["stop"])

    def test_launcher_failure_and_profiles(self):
        failure = "[LAUNCHER] Launching failed. [0x00000002]"
        blob = printer(f"CCmd::Send TIMEOUT\r\nCCmd::Send OK\r\n{failure}\r\n".encode())
        digest = patch("kernel.NK_SHA256", hashlib.sha256(blob).hexdigest())
        with digest, patch("desktop.MMC"), patch("kernel.DesktopBoard", wraps=DesktopBoard) as board:
            for target, timeouts in (("launcher", None), ("services", 1)):
                with self.subTest(target=target):
                    report = Kernel(blob).trace(5000, target=target, storage=object())
                    self.assertEqual(report["stop"], failure)
                    self.assertFalse(report["os_booted"])
                    self.assertEqual(report.get("micom_timeout_lines"), timeouts)
                    self.assertEqual(board.call_args.kwargs["profile"], target)
                    for options in ({}, {"storage": object(), "disk": object()}):
                        with self.assertRaisesRegex(ValueError, "requires internal storage"):
                            Kernel(blob).trace(5000, target=target, **options)

    def test_services_usb_only_for_synthetic_boot_with_storage(self):
        from types import SimpleNamespace
        failure = "[LAUNCHER] Launching failed. [0x00000002]"
        blob = printer((failure + "\r\n").encode())
        disk = SimpleNamespace(sectors=11)
        with patch("kernel.NK_SHA256", hashlib.sha256(blob).hexdigest()), patch("desktop.MMC"):
            kernel = Kernel(blob)
            for mode, storage in ((None, object()), ("ack", object()), ("boot", None)):
                with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, "requires internal storage"):
                    kernel.trace(5000, target="services", storage=storage, micom=mode, disk=disk)
            report = kernel.trace(5000, target="services", storage=object(), micom="boot", disk=disk)
            self.assertEqual(report["stop"], failure)
            self.assertFalse(report["os_booted"])
            self.assertNotIn("usb", report)  # No status handler before startup failure.

    def test_usb_profile_uses_exact_boot_modes(self):
        from types import SimpleNamespace
        failure = "[LAUNCHER] Launching failed. [0x00000002]"
        blob = printer((failure + "\r\n").encode())
        options = dict(target="services", storage=object(), disk=SimpleNamespace(sectors=11))
        with patch("kernel.NK_SHA256", hashlib.sha256(blob).hexdigest()), patch("desktop.MMC"):
            kernel = Kernel(blob)
            with self.assertRaisesRegex(ValueError, "USB.*boot-poll"):
                kernel.trace(5000, micom="boot-extra", **options)
            report = kernel.trace(5000, micom="boot-poll", **options)
            self.assertEqual(report["micom"]["mode"], "boot-poll")
            self.assertEqual(report["stop"], failure)
            self.assertNotIn("usb", report)

    def test_serial_limit_spares_open_window(self):
        code = struct.pack("<5I", 0x3c08b010, 0x35082000, 0xad0a0004, 0x1000fffe, 0)  # sw in a loop
        blob = image(code.ljust(64, b"\0"))
        with patch("kernel.NK_SHA256", hashlib.sha256(blob).hexdigest()):
            headless = Kernel(blob).trace(900_000, target="desktop")
            window = Kernel(blob).trace(900_000, target="desktop", view=lambda pixels, buttons: True)
        self.assertEqual(headless["stop"], "serial output limit")
        self.assertIn("execution limit", window["stop"])
        self.assertLess(len(window["uart"]), 262144)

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
        demo = Display(self.app)
        pg.display.init()
        pg.event.post(pg.event.Event(pg.MOUSEBUTTONUP, pos=(714, 22), button=1))
        pg.event.post(pg.event.Event(pg.QUIT))
        show(demo)
        self.assertFalse(demo.waiting)
        self.assertEqual(demo.status, 0)

    def test_release_outside_window_is_ignored(self):
        demo = Display(self.app)
        pg.display.init()
        for pos in ((-1, 150), (800, 150), (710, -1), (710, 480), (711, 145)):
            pg.event.post(pg.event.Event(pg.MOUSEBUTTONUP, pos=pos, button=1))
        pg.event.post(pg.event.Event(pg.QUIT))
        show(demo)
        self.assertTrue(demo.waiting)
        self.assertEqual(demo.labels[4], "98.5")  # Only the last release counts.

    def test_release_outside_bench_is_ignored(self):
        # The host tabs extend below the guest display. Exercise the larger
        # window and require that no out-of-range event reaches Bench.tap.
        kernel = {"records": 1, "named_exports": 0, "uart": "", "stop": "OEMInit complete"}
        with patch("bench.players", return_value={}):
            bench = Bench(self.app, kernel, b"")
        pg.display.init()
        for pos in ((-1, 500), (800, 500), (700, -1), (700, 544),
                    (750, 500), (711, 145)):
            pg.event.post(pg.event.Event(pg.MOUSEBUTTONUP, pos=pos, button=1))
        pg.event.post(pg.event.Event(pg.QUIT))
        with patch.object(bench, "tap", wraps=bench.tap) as tap:
            show(bench)
            self.assertEqual([call.args for call in tap.call_args_list], [(750, 500), (711, 145)])
        self.assertEqual(bench.page, 2)
        self.assertEqual(bench.demo.labels[4], "98.5")

    @staticmethod
    def gdi_call(demo, name, *args):
        names = {name: key for key, name in GUI_API.items()}
        with patch.object(demo, "arg", (*args, 0, 0, 0, 0).__getitem__):
            return demo.api("coredll.dll", names[name])

    def test_wrong_gdi_handles_are_reported(self):
        demo = Display(self.app)
        dc = self.gdi_call(demo, "GetDC", WINDOW)
        brush, font = demo.handle((0, 0, 0)), demo.handle(pg.font.Font(None, 20))
        for name, args, message in (("SelectObject", (dc, brush), "expected a font handle"),
                                    ("SelectObject", (dc, 999), "expected a font handle"),
                                    ("FillRect", (dc, 0, font), "expected a solid brush handle"),
                                    ("FillRect", (dc, 0, 0), "expected a solid brush handle"),
                                    ("DeleteObject", (999,), "unknown handle"),
                                    ("DeleteObject", (dc,), "unknown handle"),
                                    ("DeleteObject", (STOCK_FONT,), "cannot delete the stock font")):
            with self.subTest(name=name, args=args), self.assertRaisesRegex(ValueError, message):
                self.gdi_call(demo, name, *args)
        old = self.gdi_call(demo, "SelectObject", dc, font)
        with self.assertRaisesRegex(ValueError, "cannot delete selected font"):
            self.gdi_call(demo, "DeleteObject", font)
        self.assertEqual(demo.current, font)
        self.gdi_call(demo, "SelectObject", dc, old)
        self.gdi_call(demo, "DeleteObject", font)
        self.gdi_call(demo, "DeleteObject", brush)
        self.gdi_call(demo, "ReleaseDC", WINDOW, dc)
        self.assertEqual(len(demo.objects), 1)

    def test_stale_object_handles_do_not_alias(self):
        demo = Display(self.app)
        original = self.gdi_call(demo, "CreateSolidBrush", 0x112233)
        self.gdi_call(demo, "DeleteObject", original)
        replacement = self.gdi_call(demo, "CreateSolidBrush", 0x445566)
        self.assertNotEqual(original, replacement)
        with self.assertRaisesRegex(ValueError, "unknown handle"):
            self.gdi_call(demo, "DeleteObject", original)
        self.assertIn(replacement, demo.objects)

    def test_display_context_handle_validation(self):
        demo = Display(self.app)
        with self.assertRaisesRegex(ValueError, "window or desktop handle"):
            self.gdi_call(demo, "GetDC", 999)
        first = self.gdi_call(demo, "GetDC", WINDOW)
        self.assertNotIn(first, demo.objects)
        # Match nested acquisitions to the window used to acquire them.
        self.assertEqual(self.gdi_call(demo, "GetDC", 0), first)
        self.gdi_call(demo, "ReleaseDC", WINDOW, first)
        with self.assertRaisesRegex(ValueError, "no acquisition"):
            self.gdi_call(demo, "ReleaseDC", WINDOW, first)
        self.gdi_call(demo, "SetTextColor", first, 0x112233)
        self.gdi_call(demo, "ReleaseDC", 0, first)
        second = self.gdi_call(demo, "GetDC", WINDOW)
        self.assertNotEqual(first, second)
        for name, args in (("SelectObject", (first, STOCK_FONT)),
                           ("FillRect", (first, 0, 0)),
                           ("DrawTextW", (first, 0, 0xffffffff, 0, 0x25)),
                           ("SetTextColor", (first, 0x334455)),
                           ("SetBkMode", (first, 1)),
                           ("ReleaseDC", (WINDOW, first)),
                           ("SetTextColor", (STOCK_FONT, 1))):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "acquired display context"):
                self.gdi_call(demo, name, *args)
        self.assertEqual(self.gdi_call(demo, "SetTextColor", second, 0x123456), 0)
        self.gdi_call(demo, "ReleaseDC", WINDOW, second)
        with self.assertRaisesRegex(ValueError, "acquired display context"):
            self.gdi_call(demo, "SetTextColor", second, 0)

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

    def test_guest_stale_handle_error(self):
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "stale.c"
            source.write_text(
                '#include "ce.h"\n'
                'int start(void) {\n'
                '    UINT first = CreateSolidBrush(0);\n'
                '    DeleteObject(first);\n'
                '    CreateSolidBrush(1);\n'
                '    DeleteObject(first);\n'
                '    return 0;\n'
                '}\n'
            )
            result = self.cli("demo", "--input", source)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("DeleteObject got unknown handle", result.stderr)
            self.assertNotIn("Traceback", result.stderr)

    def test_desktop_output_checked_before_boot(self):
        with tempfile.TemporaryDirectory() as work:
            existing = Path(work) / "old.png"
            existing.write_bytes(b"keep")
            for output in (existing, Path(work) / "missing" / "new.png"):
                result = self.cli("desktop", "--input", HERE / "test_lab.py", "--output", output)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("--output must be a new file", result.stderr)
            self.assertEqual(existing.read_bytes(), b"keep")

    def test_no_accidental_firmware_execution(self):
        for args in (("firmware",), ("boot", "--input", HERE / "test_lab.py"),
                     ("blue", "--input", HERE / "test_lab.py"), ("demo", "-s", "-v")):
            result = self.cli(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("Traceback", result.stderr)

    def test_services_usb_cli_and_window_share_the_selected_disk(self):
        import io
        import main
        command = ["main.py", "services", "--input", __file__, "--storage", "internal.img", "-s"]
        with patch.dict(os.environ, {"MEDIANAV_LAB_USB": "a.iso"}), patch("main.open_disk") as media, \
                patch("main.open_storage"), patch("main.Window") as window, patch("main.boot") as boot, \
                patch("sys.stderr", io.StringIO()):
            with patch.object(sys, "argv", command + ["--micom", "ack"]), self.assertRaises(SystemExit) as err:
                main.main()
            self.assertEqual(err.exception.code, 2)
            media.assert_not_called()
            disk = media.return_value.__enter__.return_value
            boot.return_value = {"stop": main.HOME}
            command += ["--micom", "boot"]
            with patch.object(sys, "argv", command):
                main.main()
            media.assert_called_once_with(Path("a.iso"), progress=None)
            self.assertIs(boot.call_args.kwargs["disk"], disk)
            window.assert_not_called()
            with patch.object(sys, "argv", command + ["--usb", "b.img", "--window"]):
                main.main()
            media.assert_called_with(Path("b.img"), progress=None)
            window.assert_called_once_with(disk)
            self.assertIs(boot.call_args.kwargs["disk"], disk)
            self.assertIs(boot.call_args.kwargs["view"], window.return_value)
            window.return_value.close.assert_called_once_with()

    def test_usb_and_boot_poll_reach_the_same_guest(self):
        import main
        command = ["main.py", "services", "--input", __file__, "--storage", "internal.img",
                   "--usb", "stick.img", "--micom", "boot-poll", "-s"]
        with patch.object(sys, "argv", command), patch("main.open_disk") as media, \
                patch("main.open_storage"), patch("main.boot", return_value={"stop": main.HOME}) as boot:
            main.main()
        media.assert_called_once_with(Path("stick.img"), progress=None)
        self.assertIs(boot.call_args.kwargs["disk"], media.return_value.__enter__.return_value)
        self.assertEqual(boot.call_args.kwargs["micom"], "boot-poll")

    def test_launcher_requires_storage_and_excludes_usb_and_display(self):
        cases = (([], "requires --storage"),
                 (["--storage", "disk.img", "--usb", "stick.img"], "--usb is for desktop or services --micom boot or boot-poll only"),
                 (["--output", "file.png"], "--output is for desktop"))
        for command in ("launcher", "services"):
            for options, message in cases:
                result = self.cli(command, "--input", "missing.bin", *options)
                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)


@unittest.skipUnless(os.environ.get("MEDIANAV_LAB_TEST_IMAGE"), "optional local firmware")
class FirmwareTests(unittest.TestCase):
    def test_local_image_and_interactive_queue(self):
        nk, data = firmware_files(Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"]))
        report = boot(nk, "boot", True)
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
