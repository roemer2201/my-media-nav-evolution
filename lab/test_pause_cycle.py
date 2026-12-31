"""No firmware: mutate each stage of the WinPlay pause experiment."""
import os
import sys
import tempfile
import unittest
from collections import deque
from pathlib import Path
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tools")]
from pause_cycle import (FRAMES, HEADERS, MESSAGE, NEW, OLD, PARTIAL, SITES, LOCK, PauseProbe, RepeatedSuccess,
                         accepted, check_lock_sites, check_restart, cycle, drain, payload, refill)

ACCEPT = (2, [(28, 9, 0, 1, MESSAGE + 8, 0)], [(2, 0x8066, 0x3070901, 0)])
REJECT = (2, [(28, 9, 17, 1, MESSAGE + 8, 49)], [])
LOCKED = {0x266a8, 0x266ac, 0x26788, 0x272b4}


def start():
    return ([(26, 9, 0, 1, MESSAGE + 8, 0)],
            [(2, 0x8066, 0x3070801, 0), (2, 0x8066, 0x3071101, 1)],
            3, bytes([1, 1]), 7, [h for h in HEADERS for _ in range(2)], list(HEADERS),
            [("waveOutReset", 0), ("waveOutPause", 0), ("waveOutPause", 0), ("waveOutReset", 0),
             ("close", 0), ("terminate", 2), ("thread", 0x266cc), ("open", 11), ("waveOutPause", 0)], 0, False, 0)


class PauseTests(unittest.TestCase):
    def test_driver_controls_and_lock_identity(self):
        p = PauseProbe.__new__(PauseProbe)
        p.arg = [1, HEADERS[0], 32].__getitem__
        p.repeated_success = False
        p.unprepared = []
        self.assertEqual([p.api("coredll.dll", 386) for _ in range(2)], [0, 34])
        p.repeated_success = True
        p.unprepared.clear()
        self.assertEqual([p.api("coredll.dll", 386) for _ in range(2)], [0, 0])
        with self.assertRaises(RepeatedSuccess):
            p.api("coredll.dll", 386)
        self.assertEqual(LOCK, 0x10ff3c)
        p.depth = 0
        for address, ordinal, expected in ((LOCK + 4, 4, 0), (LOCK, 4, 1), (LOCK, 5, 0)):
            p.arg = [address].__getitem__
            p.api("coredll.dll", ordinal)
            self.assertEqual(p.depth, expected)

    def test_suspend_needs_state_success_and_post(self):
        self.assertTrue(accepted(ACCEPT))
        self.assertFalse(accepted(REJECT))
        for i in range(3):
            bad = list(ACCEPT)
            bad[i] = None
            self.assertFalse(accepted(tuple(bad)))
        self.assertFalse(accepted((2, REJECT[1], ACCEPT[2])))

    def test_every_restart_field_and_lock_scope_matters(self):
        check_restart(start())
        for i in range(len(start())):
            bad = list(start())
            bad[i] = None
            with self.subTest(field=i), self.assertRaises(ValueError):
                check_restart(tuple(bad))
        coverage = {(pc, int(pc in LOCKED)) for pc in SITES}
        check_lock_sites(coverage, 0)
        for pc, depth in coverage:
            with self.assertRaises(ValueError):
                check_lock_sites(coverage | {(pc, 1 - depth)}, 0)
        with self.assertRaises(ValueError):
            check_lock_sites(coverage, 1)

    @patch("pause_cycle.request")
    def test_reset_waits_for_last_header_and_discards_fragment(self, request):
        def replay(fault):
            p = Mock(events=deque(), queue=deque(HEADERS[:3]))
            p.indicate.side_effect = [REJECT if fault == "reject" else ACCEPT, REJECT]
            p.state.side_effect = [(3, 3, True, 4096), (3, 3, False, 4096),
                                   (1, 1, False, 4096), (0, 0, False, 4096),
                                   (0, 0, False, 4096 if fault == "partial" else 0)]
            def invoke(pc, *args):
                if pc == 0x27028:
                    p.events.extend([("waveOutReset", 3), ("waveOutPause", 3)])
                    if fault == "reset":
                        p.events.reverse()
            def complete():
                p.queue.popleft()
                if not p.queue and fault != "last":
                    p.events.append(("waveOutPause", 0))
            def submit(marker, frames):
                if marker == NEW and fault == "early":
                    p.events.append(("waveOutWrite", 2))
            p.invoke.side_effect = invoke
            p.complete.side_effect = complete
            p.stereo.side_effect = submit
            self.assertEqual(drain(p, 3, 48000), HEADERS[0])
            p.put.assert_called_once_with(PARTIAL, 0)
            p.stereo.assert_called_with(NEW, FRAMES)
            self.assertEqual(p.complete.call_count, 3)
        replay(None)
        for fault in ("reject", "partial", "reset", "early", "last"):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                replay(fault)

    def test_invalid_length_stops_before_reading_samples(self):
        p = Mock(queue=[HEADERS[0]])
        for length in (0, 0x6401):
            p.word.return_value = length
            with self.assertRaisesRegex(ValueError, "buffer length"):
                payload(p)
        p.cpu.mem_read.assert_not_called()

    def test_marker_threshold_and_late_duplicate(self):
        def replay(fault):
            p = Mock(events=deque(), queue=deque())
            p.state.side_effect = [(1, 1, fault == "early", 0), (2, 2, False, 0), (3, 3, True, 0),
                                   (3, 3 if fault == "duplicate" else 2, True, 0)]
            def submit(marker, frames):
                i = len(p.queue) + 1
                p.queue.append(HEADERS[i - 1])
                p.events.append(("waveOutWrite", i))
                if i == 3 and fault != "restart":
                    p.events.append(("waveOutRestart", i))
            p.stereo.side_effect = submit
            p.word.return_value = 4 * FRAMES
            p.cpu.mem_read.return_value = (OLD if fault == "mixed" else NEW) * FRAMES
            refill(p, 3, HEADERS[4] if fault == "reuse" else HEADERS[0])
            p.late_callback.assert_called_once_with(HEADERS[0])
        replay(None)
        for fault in ("early", "mixed", "restart", "reuse", "duplicate"):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                replay(fault)

    def test_negative_controls_must_reproduce_damage_and_retry(self):
        def replay(fault):
            primary = Mock(depth=0, coverage={(pc, int(pc in LOCKED)) for pc in SITES})
            primary.restart.return_value = start()
            early, mixed, retry = Mock(), Mock(), Mock()
            early.state.return_value = (1, int(fault == "duplicate"), False, 4096)
            mixed.state.return_value = (2, 2, False, 0)
            retry.unprepared = [HEADERS[0]] * (2 if fault == "retry" else 3)
            retry.responses = retry.prepared = []
            if fault != "return":
                retry.restart.side_effect = RepeatedSuccess
            with patch("pause_cycle.drain"), patch("pause_cycle.refill"), patch("pause_cycle.paused"), \
                    patch("pause_cycle.payload", return_value=(b"" if fault == "mixed" else OLD * 1024) + NEW * FRAMES):
                report = cycle(Mock(side_effect=[primary, early, mixed, retry]), 5, 48000)
            self.assertEqual(report["modeled_tail_ms"], 533.438)
        replay(None)
        for fault in ("duplicate", "mixed", "retry", "return"):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                replay(fault)

    def test_cli_measures_three_variants_at_selected_rate(self):
        import main
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "Blue.exe"
            source.write_bytes(b"fixture")
            argv = ["main.py", "blue-timing", "--input", str(source), "--rate", "44100"]
            with patch.dict(os.environ, {}, clear=True), patch.object(sys, "argv", argv), \
                    patch("latency.players", return_value={}), patch("latency.stop_trials", return_value={}), \
                    patch("track_boundary.boundary_trials", return_value={}), patch("pause_cycle.cycle") as run, \
                    patch("main.json.dumps", return_value="") as output, patch("builtins.print"):
                main.main()
            self.assertEqual([call.args[1:] for call in run.call_args_list], [(n, 44100) for n in (11, 5, 3)])
            self.assertEqual(set(output.call_args.args[0]["pause_trials"]["variants"]), {"BT11", "BT5", "BT3"})
