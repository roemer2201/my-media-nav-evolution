"""No game data or installed game engine required."""
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

os.environ["SDL_VIDEODRIVER"] = os.environ["SDL_AUDIODRIVER"] = "dummy"
sys.path.insert(0, str(Path(__file__).resolve().parent))
import main
from doom_launcher import doom_command, play
from navmenu import DOOM, NavWindow, pg
from test_navmenu import FRAME, gesture


class LaunchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "game $ test.wad"
        self.header = struct.pack("<4sII", b"IWAD", 1, 12) + bytes(16)
        self.file.write_bytes(self.header)

    def test_explicit_archive_and_separate_arguments(self):
        with patch("doom_launcher.shutil.which", return_value="/usr/games/chocolate-doom"):
            argv = doom_command(self.file)
            self.assertEqual(argv, ("/usr/games/chocolate-doom", "-iwad", str(self.file.resolve()),
                                    "-window", "-nomusic"))
            for invalid in (b"", b"PWAD" + self.header[4:], self.header[:-1],
                            b"IWAD" + bytes(24), b"IWAD" + bytes([255]) * 24):
                self.file.write_bytes(invalid)
                with self.assertRaises(ValueError):
                    doom_command(self.file)
        self.file.write_bytes(self.header)
        with patch("doom_launcher.shutil.which", return_value=None), self.assertRaisesRegex(ValueError, "install"):
            doom_command(self.file)
        with self.assertRaises(ValueError):
            doom_command(self.file.parent)

    def test_return_errors_and_close(self):
        with patch("doom_launcher.subprocess.Popen") as start:
            child = start.return_value
            child.poll.return_value = child.returncode = 0
            self.assertEqual(play(("engine",), pg), "back")
            self.assertEqual(start.call_args.args[0], ("engine",))
            self.assertFalse(start.call_args.kwargs.get("shell"))
            child.poll.return_value = child.returncode = 1
            self.assertEqual(play(("engine",), pg), "error")
            child.poll.return_value = None
            window = Mock()
            window.event.wait.return_value.type = window.QUIT
            self.assertEqual(play(("engine",), window), "quit")
            child.kill.assert_not_called()
            start.side_effect = OSError()
            self.assertEqual(play(("engine",), pg), "error")

    def test_menu_only_starts_on_deliberate_tap_and_never_touches_ce(self):
        with patch("navmenu.compile_app"), patch("navmenu.has_home", return_value=True), \
                patch("doom_launcher.play", return_value="error") as run:
            view = NavWindow(None, doom=("engine",))
            self.addCleanup(view.close)
            guest = []
            gesture((400, 330))
            gesture((400, 390), DOOM.center)
            gesture(DOOM.center, (400, 390))
            gesture(DOOM.center)
            gesture((700, 51))
            self.assertTrue(view(FRAME, guest))
            run.assert_called_once_with(("engine",), pg)
            self.assertTrue(view.doom_error)
            self.assertEqual(guest, [])
            run.return_value = "quit"
            gesture((400, 330))
            gesture(DOOM.center)
            self.assertFalse(view(FRAME, guest))
            self.assertEqual(guest, [])

    def test_lab_audio_pauses_during_the_game_and_always_resumes(self):
        for failure in (None, RuntimeError("engine")):
            with self.subTest(failure=failure), patch("navmenu.compile_app"), \
                    patch("navmenu.has_home", return_value=True), patch("doom_launcher.play") as run:
                view = NavWindow(None, doom=("engine",))
                self.addCleanup(view.close)
                with patch("navmenu.pg.mixer") as mixer:
                    def play(command, pygame):
                        self.assertEqual(mixer.method_calls[-2:], [call.pause(), call.music.pause()])
                        mixer.unpause.assert_not_called()
                        if failure:
                            raise failure
                        return "back"

                    run.side_effect = play
                    gesture((400, 330))
                    gesture(DOOM.center)
                    gesture((700, 51))
                    if failure:
                        with self.assertRaises(RuntimeError):
                            view(FRAME, [])
                        pg.event.clear()
                    else:
                        self.assertTrue(view(FRAME, []))
                    mixer.unpause.assert_called_once_with()
                    mixer.music.unpause.assert_called_once_with()

    def test_cli_profiles_and_kernel_view(self):
        from test_lab import printer
        from kernel import Kernel
        import hashlib
        blob = printer(b"[LAUNCHER] Launching failed. [0x00000002]\\r\\n")
        nk = self.file.parent / "NK.bin"
        nk.write_bytes(blob)
        args = ["main.py", "services", "--input", str(nk), "--storage", "disk",
                "--micom", "boot-poll", "--window", "--doom-iwad", str(self.file)]
        views = []

        def boot(data, target, verbose, **kwargs):
            views.append(kwargs["view"].doom)
            result = Kernel(data).trace(5000, target=target, **kwargs)
            result["stop"] = main.HOME
            return result

        with patch.dict(os.environ, {"SDL_VIDEODRIVER": "dummy"}, clear=True), patch("sys.stderr"), patch("builtins.print"), \
                patch("kernel.NK_SHA256", hashlib.sha256(blob).hexdigest()), patch("desktop.MMC"), \
                patch("main.open_storage"), patch("navmenu.compile_app"), patch("main.boot", side_effect=boot), \
                patch("doom_launcher.shutil.which", return_value="/usr/games/chocolate-doom"), \
                patch("main.json.dumps", return_value=""), patch("doom_launcher.play") as launch:
            with patch.object(sys, "argv", args), self.assertRaises(SystemExit):
                main.main()
            self.assertFalse(views)
            with patch.object(sys, "argv", args + ["--nav-menu"]):
                main.main()
            self.assertEqual(views, [doom_command(self.file)])
            launch.assert_not_called()
