"""Drive real CLI, kernel and mode hooks on short synthetic MIPS sites."""
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from unicorn import mips_const as reg

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tools")]
import main
from desktop import PC_PHYS
from resume_trace import IMAGES, ResumeTrace
from test_lab import printer


class ModeStackTests(unittest.TestCase):
    def test_manager_coverage_requires_verified_input(self):
        pair = {name: (hashlib.sha256(name.encode()).hexdigest(), sites)
                for name, (_, sites) in IMAGES.items()}
        with patch.dict(IMAGES, pair), patch("resume_trace.signature", return_value=bytes(8)):
            board = Mock(audio=None)
            pair_only = ResumeTrace(b"AppMain", b"MgrUSB")
            self.assertEqual(pair_only.report(board)["programs"], ["AppMain", "MgrUSB"])
            with self.assertRaisesRegex(ValueError, "unsupported MicomManager"):
                ResumeTrace(b"AppMain", b"MgrUSB", b"unknown")

    def test_cli_kernel_and_mode_registers(self):
        blob = printer(b"")
        zero = bytes(8)
        sites = [
            (0xe2748, reg.UC_MIPS_REG_S5, 0xffffffff, "settings_open.4294967295"),
            (0xe2778, reg.UC_MIPS_REG_S2, 1, "settings_read.1"),
            (0xe2838, reg.UC_MIPS_REG_S2, 0, "settings_valid.0"),
            (0xe2874, None, 0, "settings_fallback"),
            (0xe2b14, reg.UC_MIPS_REG_S4, 1, "default_mode.1"),
            (0xe2b8c, reg.UC_MIPS_REG_S4, 1, "default_depth.1"),
            (0xcd884, reg.UC_MIPS_REG_T0, 2, "restored_depth.2"),
            (0xcd898, reg.UC_MIPS_REG_A1, 2, "restored_mode.2"),
            (0xd3e5c, reg.UC_MIPS_REG_S3, 1, "stack_first.1"),
            (0xd3ee0, reg.UC_MIPS_REG_S0, 2, "stack_promote.2"),
            (0xd3f04, reg.UC_MIPS_REG_S3, 2, "stack_append.2"),
            (0xd3f34, reg.UC_MIPS_REG_A1, 2, "stack_remove_request.2"),
            (0xd4108, None, 0, "check_mass_storage"),
            (0xd4110, reg.UC_MIPS_REG_V0, 0, "mass_storage_inserted.0"),
            (0xd41f0, reg.UC_MIPS_REG_S4, 1, "filtered_top.1"),
            (0xd3548, reg.UC_MIPS_REG_A1, 65535, "requested_mode.other"),
            (0xd3554, reg.UC_MIPS_REG_A0, 0, "acc_off_after_push.0"),
            (0x1be5c, None, 0, "acc_off_dispatch"),
            (0x1be74, None, 0, "acc_on_dispatch"),
            (0x1beac, None, 0, "power_off_dispatch"),
            (0xd02b0, None, 0, "acc_off_save_call"),
            (0xd0ed0, reg.UC_MIPS_REG_T2, 2, "power_off_top.2"),
            (0xd0edc, reg.UC_MIPS_REG_T2, 1, "power_off_usb_connected.1"),
            (0xd0ee8, reg.UC_MIPS_REG_T0, 0, "power_off_search_active.0"),
            (0xd0f0c, None, 0, "power_off_save_call"),
            (0xd358c, None, 0, "source_change_save_call"),
            (0x28540, None, 0, "explicit_save_call"),
            (0xd064c, reg.UC_MIPS_REG_S4, 1, "acc_off_store.1"),
            (0xd0cec, reg.UC_MIPS_REG_T0, 2, "mode_to_settings.2"),
            (0xd0d0c, reg.UC_MIPS_REG_T2, 1, "depth_to_settings.1"),
            (0xe2488, reg.UC_MIPS_REG_V0, 1, "settings_write_return.1"),
        ]

        manager = [
            (0x2513c, None, 0, "acc_off_notification"),
            (0x24e60, None, 0, "conditional_off_call"),
            (0x251d0, None, 0, "acc_off_call"),
            (0x273ec, None, 0, "local_off_call"),
            (0x25118, None, 0, "power_off_call"),
            (0x3bb58, reg.UC_MIPS_REG_S1, 0x76, "appmain_post_attempt.118"),
            (0x3bb58, reg.UC_MIPS_REG_S1, 0x77, "appmain_post_attempt.119"),
            (0x3bb58, reg.UC_MIPS_REG_S1, 0x78, "appmain_post_attempt.120"),
            (0x3bb58, reg.UC_MIPS_REG_S1, 0xfedc, "appmain_post_attempt.other"),
        ]

        def drive(board, cpu, entry, budget):
            # Stock Unicorn has no board-specific physical-PC register.
            read = cpu.reg_read
            with patch.object(cpu, "reg_read", side_effect=lambda r: read(reg.UC_MIPS_REG_PC if r == PC_PHYS else r)):
                for tick, (pc, register, value, _) in enumerate(sites + manager, 1):
                    board.ticks = tick
                    if register is not None:
                        cpu.reg_write(register, value)
                    cpu.emu_start(pc, pc + 4, count=1)
                # Same virtual PC but different code must not increment the count.
                cpu.mem_write(0xcd898, bytes([1, 0, 8, 36]))
                cpu.emu_start(0xcd898, 0xcd89c, count=1)
                cpu.mem_write(0x3bb58, bytes([1, 0, 8, 36]))
                cpu.emu_start(0x3bb58, 0x3bb5c, count=1)
            board.stop.append("end of synthetic sites")

        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            (folder / "NK.bin").write_bytes(blob)
            (folder / "System").mkdir()
            fixtures = {}
            for program, (_, hooks) in IMAGES.items():
                data = program.encode()
                fixtures[program] = (hashlib.sha256(data).hexdigest(), hooks)
                (folder / "System" / (program + ".exe")).write_bytes(data)
            argv = ["main.py", "services", "--input", work, "--storage", "disk", "--window",
                    "--micom", "boot-poll", "--guest-audio", "--lg-resume-trace"]
            with patch.dict(os.environ, {}, clear=True), patch.object(sys, "argv", argv), \
                    patch("kernel.NK_SHA256", hashlib.sha256(blob).hexdigest()), patch("desktop.MMC"), \
                    patch("main.open_storage"), patch("main.Window"), patch("desktop.DesktopBoard.run_interactive", drive), \
                    patch("kernel.Kernel.coredll", return_value={**main.GUI_API, **main.WAVE_API}), \
                    patch.dict(IMAGES, fixtures), patch("resume_trace.signature", return_value=zero), \
                    patch("builtins.print"), patch("sys.stderr"), patch("main.json.dumps", return_value="") as output, \
                    self.assertRaises(SystemExit) as stopped:
                main.main()
            self.assertEqual(stopped.exception.code, 1)
            report = output.call_args.args[0]["kernel"]
            self.assertEqual(report["stop"], "end of synthetic sites")
            trace = report["lg_resume_trace"]
            self.assertEqual(trace["programs"], ["AppMain", "MgrUSB", "MicomManager"])
            self.assertIsNone(trace["pcm_frames_after_first_run_call"])
            self.assertEqual(trace["sites"], {
                "AppMain." + key: {"count": 1, "first_tick": i, "last_tick": i}
                for i, (*_, key) in enumerate(sites, 1)
            } | {
                "MicomManager." + key: {"count": 1, "first_tick": i, "last_tick": i}
                for i, (*_, key) in enumerate(manager, len(sites) + 1)})


class PlaybackEvidenceTests(unittest.TestCase):
    def test_only_the_tone_after_an_ordered_run_counts(self):
        import math
        import struct
        from lg_playback_check import verified_playback
        keys = ["AppMain.initial_mode_two.1", "AppMain.saved_source_clear", "AppMain.stack_append.2",
                "AppMain.virtual_resume_send", "MgrUSB.virtual_resume_dispatch",
                "MgrUSB.graph_run_call", "MgrUSB.graph_run_nonnegative"]
        sites = {key: {"first_tick": i} for i, key in enumerate(keys)}
        samples = (round(500 * math.sin(i * 997 * 2 * math.pi / 44100)) for i in range(44100))
        tone = b"".join(struct.pack("<hh", x, x) for x in samples) * 4
        silence = bytes(len(tone))
        trace = {"sites": sites, "pcm_frames": 8 * 44100, "pcm_frames_after_first_run_call": 4 * 44100}
        report = {"lg_resume_trace": trace, "guest_audio": {"rates_hz": [44100]}}
        self.assertTrue(verified_playback(report, silence + tone))
        self.assertFalse(verified_playback(report, tone + silence))
        self.assertFalse(verified_playback(report, tone))
        for key in keys:
            with patch.dict(sites):
                del sites[key]
                self.assertFalse(verified_playback(report, silence + tone))
        with patch.dict(sites, {keys[-1]: {"first_tick": 1}}):
            self.assertFalse(verified_playback(report, silence + tone))
        for after in (0, None, 9 * 44100):
            with patch.dict(trace, pcm_frames_after_first_run_call=after):
                self.assertFalse(verified_playback(report, silence + tone))
        report["guest_audio"]["rates_hz"] = [48000]
        self.assertFalse(verified_playback(report, silence + tone))
