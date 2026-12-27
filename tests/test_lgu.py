"""Offline regression tests with synthetic archives and no external checkouts."""

import hashlib
import io
import json
import struct
import sys
import tempfile
import unittest
import zipfile
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import lgu
import lgu_build as builder


def archive(files):
    """Make a plain ZIP independently of the writer, including both supported methods."""
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        for i, (name, body) in enumerate(files):
            z.writestr(name, body, zipfile.ZIP_DEFLATED if i % 2 else zipfile.ZIP_STORED)
    return data.getvalue()


class PackageTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.base = self.root / "base.lgu"
        self.out = self.root / "upgrade.lgu"
        self.extract = SimpleNamespace(lgu=self.base, outdir=self.root / "files")
        self.build = SimpleNamespace(base=self.base, out=str(self.out), content="test.2",
                                     ctime=123, member=[], keep=[])
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(lgu, "load_xor", return_value=bytes(range(256)) * 4))
        stack.enter_context(patch.object(lgu, "load_passwords", return_value={"ULC2": b"fixture"}))
        self.stdout = stack.enter_context(patch("sys.stdout", new_callable=io.StringIO))

    def package(self, payload, version="test.1"):
        """Create a header for a synthetic payload. No firmware is involved."""
        header = bytearray(1024)
        struct.pack_into("<4sII", header, 0, b"ULC2", 7, 1024)
        label = "*MEDIA-NAV2*".encode("utf-16le")
        header[0x2a0:0x2a0 + len(label)] = label
        self.base.write_bytes(builder.wrap(payload, header, "ULC2", version, 0))

    def encrypted_fixture(self):
        files = [("one", b"first"), ("two", b"second")]
        entries, _ = builder.parse_zip(archive(files))
        for e, (_, body) in zip(entries, files):
            e["flags"] |= 1
            e["local"]["flags"] |= 1
            e.update(builder.new_entry(e, body, b"fixture"))
        self.package(builder.write_zip(entries))

    def test_bad_header_is_diagnostic_only(self):
        with self.assertRaisesRegex(ValueError, "truncated"):
            lgu.parse_package(b"ULC2")
        for offset, field in ((12, "length_matches"), (24, "crc_matches")):
            with self.subTest(field=field):
                self.package(archive([("one", b"ok")]))
                data = bytearray(self.base.read_bytes())
                data[offset] ^= 1
                self.base.write_bytes(data)
                self.stdout.seek(0)
                self.stdout.truncate()
                with self.assertRaises(SystemExit):
                    lgu.cmd_info(self.extract)
                self.assertFalse(json.loads(self.stdout.getvalue())[field])
                with self.assertRaisesRegex(ValueError, "mismatch"):
                    lgu.cmd_extract(self.extract)
                with self.assertRaisesRegex(ValueError, "mismatch"):
                    builder.cmd_build(self.build)
                self.assertFalse(self.extract.outdir.exists())
                self.assertFalse(self.out.exists())

    def test_paths_and_aliases_rejected_before_extraction(self):
        for name in ("/abs", "../other", "./C:/else", "a\\b", "A/B", "./a/b", "a", "a/b/c", "x\ny"):
            with self.subTest(name=name):
                self.package(archive([("a/b", b"1"), (name, b"2")]))
                with self.assertRaises(ValueError):
                    lgu.cmd_extract(self.extract)
                self.assertFalse(self.extract.outdir.exists())

    def test_extraction_preserves_existing_sidecars(self):
        self.package(archive([("a\\b", b"first")]))
        self.extract.outdir.mkdir()
        meta = self.root / "files.lguinfo.json"
        hashes = self.root / "files.MANIFEST.sha256"
        meta.write_text("existing")
        with self.assertRaises(FileExistsError):
            lgu.cmd_extract(self.extract)
        self.assertEqual(meta.read_text(), "existing")
        self.assertFalse(hashes.exists())
        meta.unlink()
        lgu.cmd_extract(self.extract)
        self.assertEqual((self.extract.outdir / "a/b").read_bytes(), b"first")
        self.assertEqual(hashes.read_text(), hashlib.sha256(b"first").hexdigest() + "  a/b\n")
        self.assertEqual(json.loads(meta.read_text())["entries"], 1)

    def test_member_crc_failure_leaves_no_partial_extraction(self):
        body = archive([("one", b"one"), ("two", b"two"), ("last", b"unique")])
        self.package(body.replace(b"unique", b"broken"))
        with self.assertRaises(zipfile.BadZipFile):
            lgu.cmd_extract(self.extract)
        self.assertEqual(list(self.root.iterdir()), [self.base])

    def test_extract_rejects_output_symlinks(self):
        self.package(archive([("one", b"first")]))
        target = self.root / "other"
        target.mkdir()
        self.extract.outdir.symlink_to(target, target_is_directory=True)
        with self.assertRaises(ValueError):
            lgu.cmd_extract(self.extract)
        self.assertFalse(list(target.iterdir()))
        self.extract.outdir.unlink()
        meta = self.root / "files.MANIFEST.sha256"
        meta.symlink_to(target / "missing")
        with self.assertRaises(FileExistsError):
            lgu.cmd_extract(self.extract)
        self.assertTrue(meta.is_symlink())
        self.assertFalse(list(target.iterdir()))

    def test_zip_reader_rejects_malformed_templates(self):
        body = archive([("one", b"1")])
        for bad in (body[:-1], body.replace(b"one", b"two", 1), b""):
            with self.assertRaises(ValueError):
                builder.parse_zip(bad)

    def test_every_requested_pattern_must_match(self):
        self.encrypted_fixture()
        for patterns in (["typo"], ["one", "typo"]):
            args = SimpleNamespace(lgu=self.base, patterns=patterns, crypto=patterns)
            for command in (builder.cmd_selftest, builder.cmd_roundtrip):
                with self.assertRaisesRegex(ValueError, "typo"):
                    command(args)
        args = SimpleNamespace(lgu=self.base, patterns=["one", "two"], crypto=["one", "two"])
        self.assertEqual(builder.cmd_selftest(args), 0)
        self.assertEqual(builder.cmd_roundtrip(args), 0)

    def test_bad_selection_never_writes_a_package(self):
        self.encrypted_fixture()
        for keep, member in (([], []), (["one", "one"], []), (["one"], ["one=a"]),
                             ([], ["one=a", "one=b"]), (["missing"], []), ([], ["bad"])):
            self.build.keep, self.build.member = keep, member
            with self.assertRaises(ValueError):
                builder.cmd_build(self.build)
            self.assertFalse(self.out.exists())

    def test_header_bounds_and_reserved_bytes(self):
        self.package(archive([("file", b"ok")]))
        data, _, info, _ = lgu.read_package(self.base)
        for content, ctime in (("", 0), ("A\0B", 0), ("x" * 20, 0), ("test", -1), ("test", 2**32)):
            with self.assertRaises(ValueError):
                builder.wrap(b"", data[:1024], "ULC2", content, ctime)
        for offset in (0x10, 0x304, 0x3f8):
            changed = bytearray(data)
            changed[offset] ^= 1
            with self.assertRaisesRegex(ValueError, "header verification"):
                builder.verify_header(data, changed, info, info["content"], info["ctime"])

    def test_verified_build_preserves_order_and_existing_files(self):
        self.encrypted_fixture()
        self.build.keep = ["two"]
        replacement = self.root / "replacement"
        replacement.write_bytes(b"changed")
        self.build.member = ["one=" + str(replacement)]
        self.assertEqual(builder.cmd_build(self.build), 0)
        data, payload, info, pwd = lgu.read_package(self.out)
        self.assertEqual((info["content"], info["ctime"]), ("test.2", 123))
        with zipfile.ZipFile(io.BytesIO(payload)) as z:
            self.assertEqual(z.namelist(), ["one", "two"])
            self.assertEqual([z.read(n, pwd=pwd) for n in z.namelist()], [b"changed", b"second"])
        self.assertIn("verify   OK", Path(str(self.out) + ".MANIFEST.txt").read_text())
        with self.assertRaisesRegex(ValueError, "exists"):
            builder.cmd_build(self.build)
        self.assertEqual(self.out.read_bytes(), data)
        other = self.root / "repeat"
        other.mkdir()
        self.build.out = str(other / "upgrade.lgu")
        self.assertEqual(builder.cmd_build(self.build), 0)
        self.assertEqual(Path(self.build.out).read_bytes(), data)

    def test_failed_verification_removes_output(self):
        self.encrypted_fixture()
        self.build.keep = ["one"]
        with patch.object(builder, "verify_build", side_effect=ValueError("test failure")), \
                self.assertRaisesRegex(ValueError, "test failure"):
            builder.cmd_build(self.build)
        self.assertEqual(list(self.root.iterdir()), [self.base])

    def test_b_min_guards_firmware_and_rollback(self):
        self.package(archive([]), "9.1.3")
        _, _, info, _ = lgu.read_package(self.base)
        firmware, blue, version = builder.FIRMWARE, builder.BLUE, builder.VERSION
        want = {firmware: b"original", blue: b"rollback", version: b"9.1.3"}
        check = builder.check_913
        with self.assertRaisesRegex(ValueError, "firmware.hex"):
            check(info, "9.1.3.X02", [firmware], want)
        profile = {"9.1.3.X02": (hashlib.sha256(want[blue]).hexdigest(), want[version]),
                   "9.1.3.X01": (hashlib.sha256(b"patched").hexdigest(), b"9.1.3.X01")}
        with patch.object(builder, "FIRMWARE_SHA256", hashlib.sha256(want[firmware]).hexdigest()), \
                patch.object(builder, "B_MIN", profile):
            check(info, "9.1.3.X02", [firmware], want)
            check(info, "9.1.3.X01", [firmware], {**want, blue: b"patched", version: b"9.1.3.X01"})
            with self.assertRaisesRegex(ValueError, "does not match"):
                check(info, "9.1.3.X01", [firmware], want)
            with self.assertRaisesRegex(ValueError, "firmware.hex"):
                check(info, "9.1.3.X02", [], want)
            for changes in ({blue: b"wrong"}, {version: b"9.1.3.X02"}, {"extra": b"x"}):
                with self.assertRaises(ValueError):
                    check(info, "9.1.3.X02", [firmware], {**want, **changes})
