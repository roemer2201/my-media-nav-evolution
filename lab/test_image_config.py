"""Private configuration tests without firmware, hardware or persistent lab data."""
import contextlib
import hashlib
import io
import json
import shlex
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import image_config as cfg
from kernel import Kernel
from media import MIB, SECTOR
from storage import CAPACITY, build_storage, open_storage, partitions
from test_lab import printer


class ConfigTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.root = self.work / "source tree"
        self.card = self.root / "Storage Card"
        self.card.mkdir(parents=True)
        self.nk = self.card / "NK.bin"
        self.nk.write_bytes(printer(b""))
        self.output = self.work / "my test.img"
        self.args = ["--input", str(self.root), "--output", str(self.output)]

    def run_config(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            status = cfg.main(self.args + list(args))
        return status, json.loads(stdout.getvalue())

    def test_interactive_preview_keeps_pc_flags_outside_image(self):
        _, empty = self.run_config()
        with patch("builtins.input", side_effect=["1", "1", "5", "6", "p"]), \
                contextlib.redirect_stderr(io.StringIO()):
            with patch("image_config.matches_kernel", return_value=True):
                status, preview = self.run_config("--interactive")
        self.assertEqual(status, 0)
        self.assertEqual(preview["partitions"], empty["partitions"])
        self.assertEqual(preview["selected"], ["guest-audio", "nav-menu"])
        self.assertFalse(self.output.exists())
        self.assertNotIn("built", preview)
        self.assertIsNone(empty["launch"])
        command = shlex.split(preview["launch"])
        self.assertIn(str(self.output), command)
        self.assertIn("--nav-menu", command)
        self.assertIn("--guest-audio", command)
        self.assertIn("--no-usb-session-writes", command)

    def test_kernel_accepts_image_and_selected_ce_files_are_present(self):
        from pyfatfs.PyFatFS import PyFatFS
        source = self.work / "extra file.dat"
        source.write_bytes(b"demo")
        before = self.nk.read_bytes()
        status, result = self.run_config("--mod", "radio", "--add", str(source), "--build")
        self.assertEqual(status, 0)
        self.assertEqual(self.output.stat().st_size, CAPACITY)
        self.assertEqual(before, self.nk.read_bytes())
        self.assertFalse((self.root / cfg.DEST).exists())
        with open_storage(self.output) as image:
            offset = partitions(image)[1][0] * SECTOR
            with PyFatFS(str(self.output), offset=offset, read_only=True) as fat:
                self.assertEqual(set(fat.listdir("/LabApps")), {"radio.exe", "extra file.dat"})
                self.assertEqual(fat.readbytes("/LabApps/radio.exe"), cfg.compiled("radio"))
                self.assertEqual(fat.readbytes("/LabApps/extra file.dat"), b"demo")
            with patch("kernel.NK_SHA256", hashlib.sha256(before).hexdigest()):
                report = Kernel(before).trace(5000, target="desktop", storage=image)
            self.assertEqual(report["storage"]["sectors_written"], 0)
            for name, (start, _) in zip(cfg.VOLUMES, partitions(image)):
                addr = start * SECTOR
                fsinfo, = struct.unpack_from("<H", image, addr + 48)
                free, = struct.unpack_from("<I", image, addr + fsinfo * SECTOR + 488)
                part = result["partitions"][name]
                self.assertEqual(free * part["cluster_bytes"], result["built"]["actual_free_bytes"][name])
                self.assertGreaterEqual(free * part["cluster_bytes"], part["estimated_free_bytes"])

    def test_real_short_names_survive_generated_aliases_in_both_sources(self):
        from pyfatfs.PyFatFS import PyFatFS
        nested = self.card / "Music"
        nested.mkdir()
        args = []
        for name in ("Long name one.mp3", "LONGNAM.MP3", "My File.mp3", "MYFILE.MP3"):
            source = self.work / name
            source.write_bytes(name.encode())
            (nested / name).write_bytes(source.read_bytes())
            args.extend(["--add", str(source)])
        self.assertTrue(self.run_config(*args)[1]["ready"])
        status, result = self.run_config(*args, "--build")
        self.assertEqual(status, 0, result)
        with open_storage(self.output) as image:
            for index, folder in enumerate(("/Music/", "/LabApps/")):
                offset = partitions(image)[index][0] * SECTOR
                with PyFatFS(str(self.output), offset=offset, read_only=True) as fat:
                    for name in args[1::2]:
                        leaf = Path(name).name
                        self.assertEqual(fat.readbytes(folder + leaf), leaf.encode())

    def test_preview_rejects_names_the_builder_cannot_store(self):
        # "ready" must not promise a build that fails on a file name.
        for name, ready in (("MY FILE.MP3", False), ("A B", False), ("n" * 128, False),
                            ("My File.mp3", True), ("LONG NAME 1.MP3", True), ("n" * 127, True)):
            with self.subTest(name=name):
                source = self.work / name
                source.write_bytes(b"x")
                extra = {name: source}
                if ready:
                    self.assertEqual(cfg.plan(self.root, self.output, set(), [source], 0, None)[1], extra)
                    continue
                with self.assertRaisesRegex(ValueError, "rename"):
                    cfg.plan(self.root, self.output, set(), [source], 0, None)
                with self.assertRaisesRegex(ValueError, "cannot build"):
                    build_storage(self.root, self.output, additions=extra)
                self.assertFalse(self.output.exists())

    def test_volume_reserve_host_and_missing_usb_fail_before_build(self):
        data = self.work / "large.bin"
        with data.open("wb") as stream:
            stream.truncate(64 * MIB)
        with patch("image_config.build_storage") as build:
            for args, reason in ((["--add", str(data)], "Storage Card2"),
                                 (["--reserve-mib", "64"], "reserve"),
                                 (["--mod", "usb-session-writes"], "--usb")):
                status, result = self.run_config("--build", *args)
                self.assertEqual(status, 1)
                self.assertIn(reason, " ".join(result["issues"]))
                self.assertFalse(result["ready"])
            with patch("image_config.shutil.disk_usage") as usage:
                usage.return_value.free = 1
                status, result = self.run_config("--build")
                self.assertEqual(status, 1)
                self.assertIn("host", result["issues"][0])
            build.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_invalid_inputs_and_final_reserve_preserve_existing_data(self):
        link = self.work / "link"
        link.symlink_to(self.nk)
        with contextlib.redirect_stderr(io.StringIO()):
            for args in (["--add", str(link)], ["--add", str(self.nk), "--add", str(self.nk)],
                         ["--reserve-mib", "-1"], ["--output", str(self.nk)],
                         ["--output", str(self.card / "recursive.img")]):
                with self.assertRaises(SystemExit):
                    self.run_config(*args, "--build")
        with self.assertRaisesRegex(ValueError, "reserve"):
            build_storage(self.root, self.output, additions={}, reserve=CAPACITY)
        self.assertFalse(self.output.exists())
        (self.root / cfg.DEST / "labapps").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            cfg.plan(self.root, self.output, set(), [self.nk], 0, None)
