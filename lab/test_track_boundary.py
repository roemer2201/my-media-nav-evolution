"""Firmware-free negative controls for the isolated transport boundary report."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tools")]
from guest import RETURN
from latency import MESSAGE
from track_boundary import check_callbacks, check_early_callback, check_start, check_status, check_suspend_pair


class BoundaryTests(unittest.TestCase):
    def assert_rejects_changed_field(self, check, observation, *args):
        check(observation, *args)
        for i in range(len(observation)):
            with self.subTest(field=i):
                bad = list(observation)
                bad[i] = None
                with self.assertRaises(ValueError):
                    check(tuple(bad), *args)

    def test_start_requires_response_or_bounded_stop_and_guards(self):
        rejected = (RETURN, (0x1ad98, 0x1aff4, 0x1b02c), [],
                    [(26, 9, 17, 1, MESSAGE + 8, 49)], [], 3, True, 3, 4)
        restart = (0x1adf0, (0x1ad98, 0x1ada8, 0x1adc0, 0x27028, 0x1adf0),
                   [("waveOutReset", 3), ("waveOutPause", 3)], [], [], 2, False, 3, 4)
        accepted = (0x1afc8, (0x1ad98, 0x1ada8, 0x1aecc, 0x1af88, 0x1afc8), [],
                    [(26, 9, 0, 1, MESSAGE + 8, 0)],
                    [(2, 0x8066, 0x3070801, 0), (2, 0x8066, 0x3071101, 1)], 3, True, 3, 4)
        for state, flag, obs in ((False, 0, rejected), (False, 1, rejected),
                                 (True, 0, accepted), (True, 1, restart)):
            self.assert_rejects_changed_field(check_start, obs, state, flag, 3)
        self.assertFalse(check_start(accepted, True, 0, 3)["reset_requested"])
        self.assertTrue(check_start(restart, True, 1, 3)["stopped_before_teardown"])

    def test_suspend_rejection_is_not_a_new_boundary(self):
        accepted = (2, [(28, 9, 0, 1, MESSAGE + 8, 0)], [(2, 0x8066, 0x3070901, 0)])
        rejected = (2, [(28, 9, 17, 1, MESSAGE + 8, 49)], [])
        observation = (accepted, rejected, True, 3, 4, [])
        self.assert_rejects_changed_field(lambda obs: check_suspend_pair(*obs, 3), observation)
        with self.assertRaises(ValueError):
            check_suspend_pair(accepted, accepted, True, 3, 4, [], 3)

    def test_status_is_not_a_track_boundary(self):
        for status in (0, 1, 2):
            observation = (status, [(2, 0x8066, 0x3070801 if status == 1 else 0x3070901, 0)],
                           [], True, 3, 4)
            self.assert_rejects_changed_field(check_status, observation, status, 3)

    def test_valid_and_duplicate_late_callbacks(self):
        self.assert_rejects_changed_field(lambda obs: check_early_callback(3, obs),
                                          (False, 4, 3, True, 4, 3, 3, 255))
        values = (0, 4, 25, 24, True)
        self.assertEqual(check_callbacks(*values)["guest_pending_after_duplicate"], 24)
        for i in range(len(values)):
            bad = list(values)
            bad[i] = None
            with self.assertRaises(ValueError):
                check_callbacks(*bad)

    def test_notification_and_stereo_evidence(self):
        from track_event import OLD, NEW, UID, check_signal, check_stereo
        token = UID[::-1]
        evidence = ([0x821e], [token, token], [(0x20c, token)], [], [], 4096, (1, 1), True, 5)
        self.assert_rejects_changed_field(check_signal, evidence, 0x821e, token, True, 5)
        for primitive in (None, 0x821f, 0x8220):
            observation = ([primitive] if primitive else [], [bytes(8)] * 2, [], [], [], 4096, (1, 1), True, 5)
            self.assert_rejects_changed_field(check_signal, observation, primitive, bytes(8), False, 5)
        mixed = OLD * 1024 + NEW * 5121
        self.assertEqual(check_stereo(mixed, len(mixed), False)["old_frames"], 1024)
        self.assertEqual(check_stereo(NEW * 5121, 20484, True)["old_frames"], 0)
        for buf, size, cleared in ((mixed, len(mixed), True), (mixed, len(mixed) - 4, False),
                                   (mixed[::-1], len(mixed), False), (NEW * 5121, 20484, False)):
            with self.assertRaises(ValueError):
                check_stereo(buf, size, cleared)

    def test_cli_wires_boundary_report_into_blue_timing(self):
        import main
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "Blue.exe"
            source.write_bytes(b"fixture")
            with patch.dict(os.environ, {}, clear=True), patch("latency.players", return_value={}), \
                    patch("latency.stop_trials", return_value={}), patch("pause_cycle.pause_trials", return_value={}), \
                    patch("track_boundary.boundary_trials", return_value={"safe_track_boundary_proven": False}) as run, \
                    patch.object(sys, "argv", ["main.py", "blue-timing", "--input", str(source)]), \
                    patch("main.json.dumps", return_value="") as output, patch("builtins.print"):
                main.main()
            run.assert_called_once_with(b"fixture")
            self.assertEqual(output.call_args.args[0]["boundary_trials"], {"safe_track_boundary_proven": False})
