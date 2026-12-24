"""Check the offline tools against synthetic files, never a firmware binary."""

import contextlib
import hashlib
import io
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import fsum
import mips_scan
import patch_blue
import pe_imports

TOOLS = Path(__file__).resolve().parents[1] / "tools"


def sample_pe():
    """Make a tiny PE with a zero-filled virtual tail and one .pdata range."""
    data = bytearray(0x600)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3c, 0x80)
    struct.pack_into("<4sHHIIIHH", data, 0x80, b"PE\0\0", 0x166, 2, 0, 0, 0, 224, 0x102)
    opt = 0x98
    struct.pack_into("<H", data, opt, 0x10b)
    struct.pack_into("<III", data, opt + 28, 0x10000, 0x1000, 0x200)
    struct.pack_into("<II", data, opt + 56, 0x3000, 0x200)
    struct.pack_into("<I", data, opt + 92, 16)
    struct.pack_into("<8sIIII", data, opt + 224, b".text", 0x400, 0x1000, 0x200, 0x200)
    struct.pack_into("<8sIIII", data, opt + 264, b".pdata", 20, 0x2000, 0x200, 0x400)
    struct.pack_into("<5I", data, 0x400, 0x11000, 0x11008, 0, 0, 0x11000)
    data[0x208:0x20d] = b"name\0"
    return data


class ToolTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.src = Path(work.name) / "in"
        self.dst = Path(work.name) / "out"

    def test_patch_checks_input_and_never_overwrites(self):
        self.src.write_bytes(b"other")
        for value in (0, 11, 5):
            with self.assertRaises(ValueError):
                patch_blue.patch(self.src, self.dst, value)
        self.assertFalse(self.dst.exists())
        original = b"test" + patch_blue.PREIMAGE + b"end"
        self.src.write_bytes(original)
        with patch.object(patch_blue, "OFFSET", 4), \
                patch.object(patch_blue, "ORIG_SHA256", hashlib.sha256(original).hexdigest()), \
                contextlib.redirect_stdout(io.StringIO()):
            patch_blue.patch(self.src, self.dst, 5)
            with self.assertRaises(FileExistsError):
                patch_blue.patch(self.src, self.dst, 3)
            self.assertEqual(self.dst.read_bytes(), original[:4] + b"\x05" + original[5:])
            self.assertEqual(self.src.read_bytes(), original)

    def test_failed_patch_readback_cleans_up(self):
        original = patch_blue.PREIMAGE
        with patch.object(patch_blue, "OFFSET", 0), \
                patch.object(patch_blue, "ORIG_SHA256", hashlib.sha256(original).hexdigest()), \
                patch.object(Path, "read_bytes", side_effect=[original, b""]), \
                self.assertRaisesRegex(ValueError, "verification failed"):
            patch_blue.patch(self.src, self.dst, 5)
        self.assertFalse(self.dst.exists())

    def test_only_file_backed_addresses_are_read(self):
        self.src.write_bytes(sample_pe())
        img = mips_scan.Image(str(self.src))
        self.assertEqual(img.va_to_off(0x11008), 0x208)
        self.assertEqual(fsum.read_string(img, 0x11008), '"name"')
        # A negative offset, an unmapped gap and the zero-fill tail of .text.
        for va in (0x10000 - 0x3f8, 0x10208, 0x11200):
            with self.assertRaises(ValueError):
                img.va_to_off(va)
            self.assertIsNone(fsum.read_string(img, va))
        self.assertEqual(img.func_of(0x11004), (0x11000, 0x11008))
        self.assertIsNone(img.func_of(0x11008))
        self.assertEqual(len(fsum.func_insns(img, 0x11000, 0x11008)), 2)
        self.assertEqual(len(img.dis(0x111fc, 2)), 1)
        with self.assertRaises(ValueError):
            img.dis(0x11000, -1)

    def test_callers_requires_no_ordinal_map(self):
        self.src.write_bytes(sample_pe())
        result = self.cli("fsum", self.src, "callers", "0x11000")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        with self.assertRaises(FileNotFoundError):
            pe_imports.load_ordinals(self.dst)

    def cli(self, name, *args):
        return subprocess.run([sys.executable, "-I", TOOLS / (name + ".py"), *args],
                              text=True, capture_output=True, check=False)

    def test_help_and_invalid_cli_arguments(self):
        for name in ("patch_blue", "mips_scan", "fsum", "pe_imports", "lgu", "lgu_build"):
            result = self.cli(name, "--help")
            self.assertEqual(result.returncode, 0, result.stderr)
        for args in (("mips_scan", self.src, "dis"), ("fsum", self.src, "func", "oops"),
                     ("lgu_build", "roundtrip", self.src, "--crypto")):
            result = self.cli(*args)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertNotIn("Traceback", result.stderr)
