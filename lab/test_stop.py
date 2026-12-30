"""Offline negative controls for the Blue filter dispatcher and PCM boundary."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "tools")]
from latency import MESSAGE, STATE, discard_trial, stop_control
from test_latency import Stub


class Output(Stub):
    def __init__(self):
        super().__init__()
        self.cpu = Mock()
        self.pending = 0
        self.queue = [20484] * 3
        self.playing = True
        self.arg = lambda i: 5 if i == 2 else 0
        self.indicate = lambda: (2, [(28, 9, 0, 1, MESSAGE + 8, 0)], [(2, 0x8066, 0x3070901, 0)])

    def word(self, ptr):
        return self.pending if ptr == STATE + 0x334 else 20484

    def put(self, ptr, value):
        if ptr == STATE + 0x334:
            self.pending = value

    def submit(self, n):
        self.pending += n
        if self.pending > 20480:
            super().submit(self.pending)
            self.pending = 0

    def stop_output(self):
        self.queue.clear()
        self.playing = False


class StopTests(unittest.TestCase):
    def test_require_complete_chain_stop_mode_pc_and_wave_events(self):
        for command, message, prefix, end in (
                ("stop", 0x1070503, [0x2f378, 0x1f174, 0x1f1a0, 0x1ee64, 0x1eef4], 0x1eefc),
                ("navigation_stop", 0x1070505, [0x2f3d8, 0x1cd04, 0x1cdcc], 0x1cdd4)):
            route = prefix + [0x25d28, 0x26100, 0x27028, 0x2705c, 0x270ac]
            for fault in ("none", "wrong mode", "missing call", "bad pc", "no reset", "playing"):
                p = Output()
                p.put = Mock()
                if fault == "wrong mode":
                    p.arg = lambda i: 4
                p.cpu.reg_read.return_value = end + (4 if fault == "bad pc" else 0)

                def run(entry, limit, **kwargs):
                    self.assertEqual((entry, limit), (0x2f2b0, end))
                    for pc in route:
                        if pc != 0x27028 or fault != "missing call":
                            p.cpu.hook_add.call_args.args[1](p.cpu, pc, 4, None)
                    p.playing = fault == "playing"
                    if fault != "no reset":
                        p.events.append(("waveOutReset", 3))
                    p.events.append(("waveOutPause", 3))

                p.cpu.emu_start.side_effect = run
                if fault == "none":
                    self.assertEqual(stop_control(p, command), list(map(hex, route)))
                    p.put.assert_called_once_with(MESSAGE + 8, message)
                else:
                    with self.assertRaisesRegex(ValueError, "filter stop"):
                        stop_control(p, command)

    def test_discard_needs_confirmation_and_fresh_pcm(self):
        for cmd in ("pause", "next", "previous"):
            result = discard_trial(Output(), cmd, 3)
            self.assertEqual(result["boundary"], "accepted_suspend" if cmd == "pause" else "assumed_track_change")
            self.assertEqual(result["restart_headers"], 3)
        p = Output()
        p.indicate = lambda: (2, [], [])
        with self.assertRaisesRegex(ValueError, "accepted"):
            discard_trial(p, "pause", 3)
        self.assertEqual(len(p.queue), 3)
        p = Output()
        p.cpu.hook_add.side_effect = lambda kind, hook, **kwargs: hook()
        with self.assertRaisesRegex(ValueError, "before synthetic"):
            discard_trial(p, "next", 3)
        p = Output()
        p.stop_output = lambda: None
        with self.assertRaisesRegex(ValueError, "after WinPlay"):
            discard_trial(p, "next", 3)
        p = Output()
        p.put = lambda *a: None
        with self.assertRaisesRegex(ValueError, "stale"):
            discard_trial(p, "previous", 3)
        p = Output()
        submit = p.submit

        def early(count):
            submit(count)
            if p.queue:
                p.playing = True

        p.submit = early
        with self.assertRaisesRegex(ValueError, "refill"):
            discard_trial(p, "next", 3)
