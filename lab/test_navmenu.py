"""Offline checks for the menu, isolated game and board snapshot."""
import hashlib
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ["SDL_VIDEODRIVER"] = os.environ["SDL_AUDIODRIVER"] = "dummy"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from navmenu import NavWindow, pg, snapshot
from window import Window

FRAME = bytes(800 * 480 * 2)


def gesture(pos, end=None):
    pg.event.post(pg.event.Event(pg.MOUSEBUTTONDOWN, button=1, pos=pos))
    pg.event.post(pg.event.Event(pg.MOUSEBUTTONUP, button=1, pos=end or pos))


class MenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from build import compile_app
        cls.data = compile_app(Path(__file__).resolve().parent / "apps" / "Farbjagd.c")

    def setUp(self):
        with patch("navmenu.compile_app", return_value=self.data):
            self.view = NavWindow(None)
        self.addCleanup(self.view.close)
        self.view.bind_report(self.board)
        self.buttons = []
        # Recognize this fixture only. Altering a pixel must break the match.
        digest = hashlib.sha256(FRAME[116 * 1600:398 * 1600]).hexdigest()
        self.enter_patch(patch("desktop.HOME_DIGEST", digest))
        self.enter_patch(patch("navmenu.pg.event.wait", side_effect=AssertionError("menu did not return")))

    def enter_patch(self, context):
        context.start()
        self.addCleanup(context.stop)

    def board(self):
        return {"rtc_ticks": 125, "touch_samples": 3, "micom": {"mode": "boot", "raw": "private"},
                "com2": {"tx_bytes": 4, "rx_bytes": 5}, "usb": {"configured": True, "sectors_read": 22},
                "storage": {"sectors_read": 17, "sectors_written": 2}, "file_opens": ["private"]}

    def test_only_a_complete_tap_on_home_opens_the_menu(self):
        nav = (396, 318)
        gesture(nav, (297, 318))
        self.view(FRAME, self.buttons)
        self.assertFalse(self.buttons)
        changed = bytearray(FRAME)
        changed[320000] = 1
        changed = bytes(changed)
        gesture(nav)
        self.view(changed, self.buttons)
        self.assertEqual(self.buttons, [(7, *nav), (13, *nav)])
        self.buttons.clear()
        gesture((297, 318))
        self.view(FRAME, self.buttons)
        self.assertEqual(self.buttons, [(7, 297, 318), (13, 297, 318)])
        self.buttons.clear()
        pg.event.post(pg.event.Event(pg.MOUSEBUTTONDOWN, button=1, pos=nav))
        self.view(FRAME, self.buttons)
        pg.event.post(pg.event.Event(pg.MOUSEBUTTONUP, button=1, pos=nav))
        self.view(changed, self.buttons)
        self.assertFalse(self.buttons)

    def test_original_and_default_preserve_one_down_up_pair(self):
        gesture((298, 265), (501, 395))
        gesture((150, 260))
        self.view(FRAME, self.buttons)
        self.assertEqual(self.buttons, [(7, 298, 265), (13, 501, 395)])
        gesture((400, 333))
        self.buttons.clear()
        view = Window(None)
        try:
            view(FRAME, self.buttons)
            self.assertEqual(self.buttons, [(7, 400, 333), (13, 400, 333)])
        finally:
            view.close()

    def test_game_and_hardware_never_touch_the_guest(self):
        gesture((400, 330))
        gesture((380, 240))
        for cell in (4, 2, 6, 1, 8, 3, 5, 0, 7):
            gesture((373 + 160 * (cell % 3), 152 + 118 * (cell // 3)))
        gesture((711, 44))
        gesture((654, 300))
        gesture((608, 410))
        gesture((700, 51))
        gesture((700, 51))
        with patch.object(self.view, "paint", wraps=self.view.paint) as paint:
            self.assertTrue(self.view(FRAME, self.buttons))
        game = paint.call_args_list[1].args[0]
        self.assertEqual(list(game.debug), ["Farbjagd ready", "Farbjagd first hit",
                                            "Farbjagd complete", "Farbjagd exit"])
        self.assertFalse(self.buttons)
        self.assertNotIn("private", str(self.view.saved))
        self.assertEqual(self.view.saved["usb_read"], 22)
        self.assertEqual(self.view.saved["mmc_written"], 2)
        self.assertIsNone(self.view.saved["pcm_frames"])

    def test_back_quit_and_no_implicit_snapshot(self):
        gesture((400, 330))
        gesture((654, 300))
        for _ in range(2):
            pg.event.post(pg.event.Event(pg.KEYDOWN, key=pg.K_ESCAPE))
        self.assertTrue(self.view(FRAME, self.buttons))
        self.assertIsNone(self.view.saved)
        gesture((400, 330))
        pg.event.post(pg.event.Event(pg.QUIT))
        self.assertFalse(self.view(FRAME, self.buttons))
        self.assertFalse(self.buttons)

    def test_tiles_need_press_and_release_and_standby_blocks_the_menu(self):
        gesture((400, 330))
        gesture((400, 430), (654, 300))  # slide onto Hardware
        gesture((654, 300), (400, 430))  # slide off Hardware
        gesture((700, 51))
        with patch.object(self.view, "paint", wraps=self.view.paint) as paint:
            self.assertTrue(self.view(FRAME, self.buttons))
        self.assertTrue(all(call.args in ((), (None, None)) for call in paint.call_args_list))
        self.view.control("power")
        gesture((400, 330))
        with patch.object(self.view, "menu") as menu:
            self.assertTrue(self.view(FRAME, self.buttons))
        menu.assert_not_called()
        self.assertFalse(self.buttons)

    def test_kernel_attaches_a_report_the_snapshot_can_read(self):
        from kernel import Kernel
        from test_lab import printer
        blob = printer(b"[LAUNCHER] Launching failed. [0x00000002]\r\n")
        view = Mock(return_value=True)
        with patch("kernel.NK_SHA256", hashlib.sha256(blob).hexdigest()), patch("desktop.MMC") as card:
            card.return_value.report.return_value = {"sectors_read": 6, "sectors_written": 1}
            Kernel(blob).trace(5000, target="services", micom="boot-poll", storage=object(), view=view)
            (report,), _ = view.bind_report.call_args
            result = snapshot(report())
        self.assertEqual(result["micom_profile"], "boot-poll")
        self.assertEqual(result["mmc_read"], 6)
        self.assertFalse(result["usb_configured"])

    def test_cli_rejects_non_lg_and_headless(self):
        import main
        for args in (["desktop"], ["services", "--storage", "disk", "--micom", "boot"]):
            with patch.dict(os.environ, {}, clear=True), patch("sys.stderr"), patch("main.boot") as boot, \
                    patch.object(sys, "argv", ["main.py", "--input", __file__, "--nav-menu", *args]), \
                    self.assertRaises(SystemExit):
                main.main()
            boot.assert_not_called()

    def test_cli_selects_window_and_only_adds_requested_measurement(self):
        import main
        args = ["main.py", "services", "--input", __file__, "--storage", "disk",
                "--micom", "boot-poll", "--window"]
        with patch.dict(os.environ, {"MEDIANAV_LAB_NAV_MENU": "1"}, clear=True), \
                patch("main.open_storage"), patch("main.Window") as ordinary, \
                patch("main.boot", side_effect=lambda *a, **k: {"stop": main.HOME}), \
                patch("navmenu.NavWindow") as custom, patch("main.json.dumps", return_value="") as output, \
                patch("builtins.print"):
            for saved in (None, {"rtc_ticks": 4}):
                custom.return_value.saved = saved
                with patch.object(sys, "argv", args):
                    main.main()
                result = output.call_args.args[0]["kernel"]
                self.assertEqual("lab_snapshot" in result, saved is not None)
                self.assertEqual(result.get("lab_snapshot"), saved)
            ordinary.assert_not_called()
            self.assertEqual(custom.return_value.close.call_count, 2)
            with patch.object(sys, "argv", args + ["--no-nav-menu"]):
                main.main()
            ordinary.assert_called_once_with(None)

    def test_quit_after_back_is_not_swallowed(self):
        gesture((390, 350))
        gesture((710, 50))
        pg.event.post(pg.event.Event(pg.QUIT))
        self.assertFalse(self.view(FRAME, self.buttons))
        self.assertFalse(self.buttons)
