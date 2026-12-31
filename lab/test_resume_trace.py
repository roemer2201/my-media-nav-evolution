"""Firmware-free checks for opt-in, read-only LG guard observation."""
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import unicorn as uc
from unicorn import mips_const as reg

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tools")]
from desktop import PC_PHYS
from kernel import Kernel
from resume_trace import ResumeTrace
from test_lab import printer


class TraceTests(unittest.TestCase):
    def test_signature_match_and_bounded_register_values(self):
        with self.assertRaisesRegex(ValueError, "unsupported AppMain"):
            ResumeTrace(b"wrong", b"wrong")
        probe = ResumeTrace.__new__(ResumeTrace)
        probe.sites = {10: ("AppMain", "guard", reg.UC_MIPS_REG_T0, (1,), b"code"),
                       20: ("MgrUSB", "graph_run_call", None, None, b"run!")}
        probe.counts = {}
        probe.first_run_frames = None
        cpu = Mock()
        board = Mock(ticks=10)
        board.audio.frames = 8
        probe.attach(cpu, board)
        self.assertEqual(cpu.hook_add.call_count, 2)
        for args in cpu.hook_add.call_args_list:
            self.assertEqual(args.args[:3], (uc.UC_HOOK_CODE, probe.observe, board))
            self.assertEqual(args.kwargs["begin"], args.kwargs["end"])
        physical = 0xfff
        value = 1
        cpu.reg_read.side_effect = lambda register: physical if register == PC_PHYS else value
        cpu.mem_read.return_value = b"code"
        probe.observe(cpu, 10, 4, board)
        cpu.mem_read.assert_not_called()
        physical = 0x1000
        cpu.mem_read.return_value = b"oops"
        probe.observe(cpu, 10, 4, board)
        self.assertEqual(probe.counts, {})
        cpu.mem_read.return_value = b"code"
        probe.observe(cpu, 10, 4, board)
        value = 0xffffffff  # never report arbitrary register contents
        board.ticks = 12
        probe.observe(cpu, 10, 4, board)
        self.assertEqual(probe.counts, {"AppMain.guard.1": {"count": 1, "first_tick": 10, "last_tick": 10},
                                        "AppMain.guard.other": {"count": 1, "first_tick": 12, "last_tick": 12}})
        self.assertIsNone(probe.report(board)["pcm_frames_after_first_run_call"])
        cpu.mem_read.return_value = b"run!"
        probe.observe(cpu, 20, 4, board)
        self.assertEqual(probe.report(board)["pcm_frames_after_first_run_call"], 0)
        board.audio.frames = 20
        probe.observe(cpu, 20, 4, board)
        self.assertEqual(probe.report(board)["pcm_frames_after_first_run_call"], 12)
        cpu.mem_write.assert_not_called()

    def test_kernel_attaches_and_reports_trace_only_on_valid_profile(self):
        blob = printer(b"[LAUNCHER] Launching failed. [0x00000002]\r\n")
        probe = Mock()
        probe.report.return_value = {"pcm_frames": 0}
        with patch("kernel.NK_SHA256", hashlib.sha256(blob).hexdigest()), patch("desktop.MMC"):
            kernel = Kernel(blob)
            with self.assertRaisesRegex(ValueError, "LG resume trace"):
                kernel.trace(5000, resume_trace=probe)
            probe.attach.assert_not_called()
            result = kernel.trace(5000, target="services", micom="boot-poll", storage=object(),
                                  audio=lambda *a: None, resume_trace=probe)
        cpu, board = probe.attach.call_args.args
        self.assertIsNotNone(board.audio)
        probe.report.assert_called_once_with(board)
        self.assertEqual(result["lg_resume_trace"], {"pcm_frames": 0})

    def test_cli_enforces_profile_and_passes_observer_to_kernel(self):
        import main
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            (folder / "NK.bin").write_bytes(b"nk")
            (folder / "System").mkdir()
            (folder / "System/AppMain.exe").write_bytes(b"app")
            (folder / "System/MgrUSB.exe").write_bytes(b"mgr")
            args = ["main.py", "services", "--input", work, "--storage", "disk",
                    "--micom", "boot-poll", "--window", "--guest-audio", "--lg-resume-trace"]
            with patch.dict(os.environ, {}, clear=True), patch("main.open_storage"), patch("main.Window"), \
                    patch("resume_trace.ResumeTrace") as trace, patch("main.boot", side_effect=lambda *a, **k: {
                        "stop": main.HOME, "guest_audio": {}
                    }) as boot, patch("sys.stderr"), patch("builtins.print"), patch("main.json.dumps", return_value=""):
                for flag in ("--window", "--guest-audio"):
                    with patch.object(sys, "argv", [a for a in args if a != flag]), self.assertRaises(SystemExit):
                        main.main()
                boot.assert_not_called()
                trace.assert_not_called()
                with patch.object(sys, "argv", args):
                    main.main()
                trace.assert_called_once_with(b"app", b"mgr")
                self.assertIs(boot.call_args.kwargs["resume_trace"], trace.return_value)
                with patch.object(sys, "argv", args[:-1]):
                    main.main()
                self.assertNotIn("resume_trace", boot.call_args.kwargs)
