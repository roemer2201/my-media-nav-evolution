"""Offline pass-through and virtual time tests, plus an opt-in 9.1.3 run."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tools")]
from latency import (Control, FRAMES, HEAP, MESSAGE, Peer, Suspend, check_toggle,
                     measure, receive_suspend, request, suspend_trial, trial)


class Stub:
    """Independent queue oracle with a three-block water mark."""
    def __init__(self):
        self.queue = []
        self.events = []
        self.playing = False

    def dispatch(self, command):
        handler, operation = {"play": (0x2084c, 68), "pause": (0x1efbc, 70),
                              "next": (0x1f1bc, 75), "previous": (0x1f224, 76)}[command]
        self.sites = {handler: 4, 0x1ed00: 12}
        self.timers = []
        return [(operation, 21)]

    def submit(self, n):
        if n != 20484:
            raise ValueError("wrong PCM size")
        self.queue.append(n)
        if len(self.queue) >= 3:
            self.playing = True

    def complete(self):
        self.queue.pop(0)
        self.playing = bool(self.queue)


class ModelTests(unittest.TestCase):
    def test_equal_deadline_keeps_audio_and_gap_recovers(self):
        p = Peer(Stub(), 48000, 0)
        with self.assertRaises(ValueError):
            p.feed(1)
        p.accept(68)
        p.feed(8)
        self.assertEqual(p.starts, [3 * 5121])
        self.assertEqual(len(p.player.queue), 3)
        p.feed(1, 350)
        self.assertEqual(p.empty, [11 * 5121])
        self.assertFalse(p.player.playing)
        p.feed(2)
        self.assertEqual(p.starts[-1], 11 * 5121 + 16800)
        p.accept(70)
        p.advance(p.now + 3 * FRAMES)
        self.assertFalse(p.player.playing)

    def test_last_whole_millisecond_before_underrun(self):
        for rate, edge in ((48000, 213), (44100, 232)):
            with self.subTest(rate=rate):
                steady = trial(Stub(), 3, rate, 0, edge)
                stalled = trial(Stub(), 3, rate, 0, edge + 1)
                self.assertEqual(steady["model_underruns_ms"], [])
                self.assertEqual(len(stalled["model_underruns_ms"]), 1)
                # A non-starving gap consumes headroom. Starvation refills it.
                delay = 3 * 5121 * 1000 / rate
                self.assertAlmostEqual(steady["model_pause_to_empty_ms"], delay - edge, places=1)
                self.assertAlmostEqual(stalled["model_pause_to_empty_ms"], delay, places=1)

    def test_regular_track_queue_pause_and_restart(self):
        r = trial(Stub(), 3, 48000, 100, 0)
        self.assertAlmostEqual(r["model_start_ms"], 420.0625, places=2)
        self.assertFalse(r["model_underruns_ms"])
        self.assertFalse(r["model_restarts_ms"])
        self.assertEqual(r["pending_after_pause"], 3)
        self.assertAlmostEqual(r["model_pause_to_empty_ms"], 320.0625, places=2)
        for key, index in (("next", 1), ("previous", 0)):
            e = r["commands"][key]
            self.assertEqual(e["model_track"], index)
            self.assertAlmostEqual(e["model_first_block_ms"] - e["model_input_ms"], 320.0625, places=2)
        e = r["commands"]["resume"]
        self.assertAlmostEqual(e["model_first_block_ms"] - e["model_input_ms"], 420.0625, places=2)

    def test_reject_early_start_and_incomplete_request(self):
        with self.assertRaisesRegex(ValueError, "startup"):
            trial(Stub(), 5, 48000, 0, 0)
        for sent in ([], [(68, 20)], [(70, 20)] * 2, [(70, 9)]):
            p = Stub()
            p.dispatch("pause")
            p.dispatch = lambda cmd: sent
            with self.assertRaises(ValueError):
                request(p, "pause")
        p = Stub()
        dispatch = p.dispatch

        def sync_stop(cmd):
            p.events.append(("waveOutReset", 0))
            return dispatch(cmd)

        p.dispatch = sync_stop
        with self.assertRaisesRegex(ValueError, "synchronously"):
            request(p, "pause")

    def test_real_packet_decoder_checks_kind_operation_state_and_queue(self):
        p = Control.__new__(Control)
        p.steps, p.sent, p.cursor = 77, [], HEAP + 16
        p.cpu = Mock()
        p.arg = [0, 0x11b, HEAP].__getitem__
        p.word = lambda ptr: 0x202
        p.cpu.mem_read.return_value = b"\x46\x02"
        p.api("lab", "enqueue")
        p.cpu.mem_read.assert_called_once_with(HEAP + 5, 2)
        self.assertEqual(p.sent, [(70, 77)])
        p.cpu.mem_read.return_value = b"\x44\0"
        with self.assertRaisesRegex(ValueError, "state"):
            p.api("lab", "enqueue")
        p.word = lambda ptr: 0
        with self.assertRaisesRegex(ValueError, "primitive"):
            p.api("lab", "enqueue")
        p.arg = [0, 0, HEAP].__getitem__
        with self.assertRaisesRegex(ValueError, "queue"):
            p.api("lab", "enqueue")

    def test_stop_requires_reset_before_pause(self):
        p = Control.__new__(Control)
        p.queue = []
        p.events = []
        for events in ([], [("waveOutPause", 0), ("waveOutReset", 0)],
                       [("waveOutReset", 0), ("waveOutPause", 0)]):
            p.invoke = lambda *a: p.events.extend(events) or 1
            with patch.object(Control, "playing", False):
                if events and events[0][0] == "waveOutReset":
                    p.stop_output()
                else:
                    with self.assertRaises(ValueError):
                        p.stop_output()

    def test_second_pause_toggle(self):
        with self.assertRaisesRegex(ValueError, "toggle"):
            check_toggle(Stub())
        p = Stub()
        original = p.dispatch
        messages = []

        def toggle(command):
            messages.append(command)
            return original("play" if messages == ["play", "pause", "pause"] else command)

        p.dispatch = toggle
        check_toggle(p)
        self.assertEqual(messages, ["play", "pause", "pause"])

    def test_cli_routes_selected_peer_parameters(self):
        import main
        args = ["main.py", "blue-timing", "--input", __file__, "--peer-ms", "80", "-s"]
        with patch.dict(os.environ, {"MEDIANAV_LAB_RATE": "44100", "MEDIANAV_LAB_PEER_MS": "1",
                                     "MEDIANAV_LAB_GAP_MS": "600"}), patch.object(sys, "argv", args), \
                patch("latency.measure", return_value={}) as run:
            main.main()
        run.assert_called_once_with(Path(__file__).read_bytes(), 44100, 80, 600)

    def test_suspend_handler_and_repeated_indication(self):
        accepted = (2, [(28, 9, 0, 1, MESSAGE + 8, 0)], [(2, 0x8066, 0x3070901, 0)])
        rejected = (2, [(28, 9, 17, 1, MESSAGE + 8, 49)], [])

        def run(first=accepted, repeat=rejected, flush_at=0, missing_pause=False):
            p = Stub()
            p.activate = Mock()
            replies = iter((first, repeat))
            calls = []

            def indicate():
                calls.append(True)
                if len(calls) == flush_at:
                    p.events.append(("waveOutReset", len(p.queue)))
                return next(replies)

            def done():
                p.queue.pop(0)
                p.playing = bool(p.queue)
                if not p.playing and not missing_pause:
                    p.events.append(("waveOutPause", 0))

            p.indicate, p.complete = indicate, done
            return suspend_trial(p, 3)

        self.assertEqual(run()["pending_after_indication"], 3)
        for args in ({"first": rejected}, {"first": (3, *accepted[1:])},
                     {"first": (2, accepted[1], [])}, {"repeat": accepted},
                     {"flush_at": 1}, {"flush_at": 2}, {"missing_pause": True}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                run(**args)
        with self.assertRaisesRegex(ValueError, "running"):
            player = Stub()
            player.activate = Mock()
            suspend_trial(player, 2)

    def test_suspend_response_layout_and_target(self):
        p = Suspend.__new__(Suspend)
        p.cpu = Mock()
        p.responses, p.posts, p.cursor = [], [], HEAP + 16
        p.arg = [0, 0x11a, HEAP].__getitem__
        p.cpu.mem_read.return_value = bytes.fromhex("1c00 09 11 01 000000 34120000 31")
        p.api("lab", "enqueue")
        self.assertEqual(p.responses, [(28, 9, 17, 1, 0x1234, 49)])
        p.arg = [0, 0x11a, HEAP + 16].__getitem__
        with self.assertRaisesRegex(ValueError, "pointer"):
            p.api("lab", "enqueue")
        p.arg = [2, 0x8066, 0x3070901, 0].__getitem__
        self.assertEqual(p.api("coredll.dll", 865), 1)
        self.assertEqual(p.posts, [(2, 0x8066, 0x3070901, 0)])

    def test_receiver_needs_both_paths_log_and_unchanged_data(self):
        post = (2, 0x8066, 0x3070901, 0)
        early = (0, [0x10bcc4, 0x112988, 0x1129d4, 0x10c1b0], [], True)
        path = [0x10bcc4, 0x112988, 0x113c28, 0x113cd4, 0x115760, 0x10c1b0]
        normal = (0, path, [post[2]], True)
        with self.assertRaisesRegex(ValueError, "AppMain.exe"):
            receive_suspend(b"unknown", post)
        with patch("latency.Receiver") as receiver:
            deliver = receiver.return_value.deliver
            deliver.side_effect = [early, normal]
            self.assertTrue(receive_suspend(b"app", post)["non_stack_data_unchanged"])
            self.assertEqual([c.args[1] for c in receiver.call_args_list], [0, 1])
            self.assertEqual([c.args for c in deliver.call_args_list], [(post,), (post,)])
            for bad in (early, (1, *normal[1:]), (0, path[:-2], [post[2]], True),
                        (0, path, [], True), (0, path, [0x3070801], True),
                        (0, path, [post[2]], False)):
                deliver.side_effect = [early, bad]
                with self.assertRaisesRegex(ValueError, "dispatch"):
                    receive_suspend(b"app", post)
            deliver.side_effect = [normal, normal]
            with self.assertRaisesRegex(ValueError, "dispatch"):
                receive_suspend(b"app", post)

    def test_cli_storage_card_includes_appmain(self):
        import main
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / "System"
            folder.mkdir()
            (folder / "Blue.exe").write_bytes(b"blue")
            (folder / "AppMain.exe").write_bytes(b"app")
            with patch.dict(os.environ, {}, clear=True), patch("latency.measure", return_value={}) as run, \
                    patch.object(sys, "argv", ["main.py", "blue-timing", "--input", work, "-s"]):
                main.main()
            run.assert_called_once_with(b"blue", 48000, 0, 350, appmain=b"app")

    def test_input_bounds(self):
        for args in ((8000, 0, 0), (44100, -1, 0), (44100, 101, 0), (48000, 0, 5001)):
            with self.assertRaisesRegex(ValueError, "expected 44100"):
                measure(b"", *args)
        with self.assertRaisesRegex(ValueError, "Blue.exe"):
            measure(b"")

    @unittest.skipUnless(os.environ.get("MEDIANAV_LAB_TEST_IMAGE"), "optional local firmware")
    def test_firmware(self):
        from main import firmware_files
        data, app = firmware_files(Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"]),
                                   ("System/Blue.exe", "System/AppMain.exe"))
        report = measure(data, appmain=app)
        results = report["variants"]
        boundary = report["boundary_trials"]
        self.assertFalse(boundary["safe_track_boundary_proven"])
        for n in (11, 5, 3):
            pause = report["pause_trials"]["variants"][f"BT{n}"]
            self.assertEqual(pause["fresh_headers_before_restart"], n)
            self.assertEqual(pause["forced_preemption"], {"old_frames_submitted_after_clear": 6145, "playing": False})
            self.assertEqual(pause["media_dispatch"]["suspended"], "release_entry")
            self.assertEqual(pause["full_ring"], {"driver": 25, "guest": 0, "queued_frames_overwritten": 1024})
            self.assertEqual(pause["duplicate_after_reuse"], {"driver": n, "guest": n - 1})
            self.assertAlmostEqual(pause["modeled_tail_ms"], n * FRAMES / 48, places=2)
            evidence = boundary["variants"][f"BT{n}"]
            signals = evidence["notifications"]
            self.assertEqual(signals["changed"]["primitive"], "0x821e")
            self.assertEqual(signals["stereo_notification"]["old_frames"], 1024)
            self.assertEqual(signals["stereo_explicit_clear"]["old_frames"], 0)
            self.assertFalse(evidence["suspended_1_restart_0"]["reset_requested"])
            self.assertTrue(evidence["suspended_1_restart_1"]["reset_requested"])
            self.assertEqual(evidence["early_refill"]["guest_pending_after_empty_duplicate"], 255)
            self.assertEqual(evidence["late_duplicate"]["guest_pending_after_duplicate"], 24)
        for n in (11, 5, 3):
            r = results[f"BT{n}"]
            stops = report["stop_trials"][f"BT{n}"]
            for command in ("stop", "navigation_stop"):
                self.assertIn("0x27028", stops[command])
            for command in ("pause", "next", "previous"):
                self.assertEqual(stops[command]["headers_discarded"], n)
                self.assertEqual(stops[command]["partial_bytes_after_stop"], 4)
                self.assertEqual(stops[command]["restart_headers"], n)
            indication = r["remote_suspend"]
            self.assertTrue(indication["appmain"]["non_stack_data_unchanged"])
            self.assertEqual(indication["pending_after_indication"], n)
            self.assertEqual(indication["on_manual_drain"], [("waveOutPause", 0)])
            self.assertEqual(indication["pause_enqueue_step"], r["gap_0_ms"]["commands"]["pause"]["enqueue_step"])
            regular = r["gap_0_ms"]
            self.assertEqual(regular["pending_after_pause"], n)
            self.assertAlmostEqual(regular["model_start_ms"], n * 5121 / 48, places=2)
            self.assertEqual(len(r["gap_350_ms"]["model_underruns_ms"]), int(n == 3))
            self.assertEqual(r["independent_stop"], [("waveOutReset", 14), ("waveOutPause", 14)])
            self.assertEqual(regular["commands"]["play"]["timer_requests_ms"], [(12, 3000)])
            for name in ("play", "pause", "next", "previous"):
                self.assertEqual(regular["commands"][name]["enqueue_step"],
                                 results["BT11"]["gap_0_ms"]["commands"][name]["enqueue_step"])
