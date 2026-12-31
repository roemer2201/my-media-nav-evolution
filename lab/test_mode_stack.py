"""Drive real CLI, kernel and mode hooks on short synthetic MIPS sites."""
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from unicorn import mips_const as reg

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tools")]
import main
from desktop import PC_PHYS
from resume_trace import IMAGES
from test_lab import printer


class ModeStackTests(unittest.TestCase):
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
            (0xd064c, reg.UC_MIPS_REG_S4, 1, "acc_off_store.1"),
            (0xd0cec, reg.UC_MIPS_REG_T0, 2, "mode_to_settings.2"),
            (0xd0d0c, reg.UC_MIPS_REG_T2, 1, "depth_to_settings.1"),
            (0xe2488, reg.UC_MIPS_REG_V0, 1, "settings_write_return.1"),
        ]

        def drive(board, cpu, entry, budget):
            # Stock Unicorn has no board-specific physical-PC register.
            read = cpu.reg_read
            with patch.object(cpu, "reg_read", side_effect=lambda r: read(reg.UC_MIPS_REG_PC if r == PC_PHYS else r)):
                for tick, (pc, register, value, _) in enumerate(sites, 1):
                    board.ticks = tick
                    if register is not None:
                        cpu.reg_write(register, value)
                    cpu.emu_start(pc, pc + 4, count=1)
                # Same virtual PC but different code must not increment the count.
                cpu.mem_write(0xcd898, bytes([1, 0, 8, 36]))
                cpu.emu_start(0xcd898, 0xcd89c, count=1)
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
            self.assertIsNone(trace["pcm_frames_after_first_run_call"])
            self.assertEqual(trace["sites"], {
                "AppMain." + key: {"count": 1, "first_tick": i, "last_tick": i}
                for i, (*_, key) in enumerate(sites, 1)})
