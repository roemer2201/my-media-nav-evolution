"""Data discs whose file names pyfatfs refuses or mixes up. No firmware needed."""
from concurrent.futures import ThreadPoolExecutor
import io
import sys
import tempfile
import unittest
from threading import Event
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from media import keep_spaces, open_disk


class NameTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "music.iso"

    def disc(self, *names):
        """Every file contains its own path, so a swapped file is noticed."""
        import pycdlib
        iso = pycdlib.PyCdlib()
        iso.new(joliet=3)
        for i, folder in enumerate(sorted({str(Path(name).parent) for name in names} - {"/"})):
            iso.add_directory(f"/D{i}", joliet_path=folder)
        for i, name in enumerate(names):
            iso.add_fp(io.BytesIO(name.encode()), len(name), f"/F{i}.X;1", joliet_path=name)
        iso.write(str(self.path))
        iso.close()

    def check(self, *names):
        from pyfatfs.PyFatFS import PyFatFS
        self.disc(*names)
        with open_disk(self.path) as disk, PyFatFS(disk.stream.name, read_only=True) as fat:
            self.assertEqual({p: fat.readbytes(p).decode() for p in fat.walk.files()}, {n: n for n in names})

    def test_short_upper_case_names_with_a_space(self):
        self.check("/LIED 1.MP3", "/A B/C D.TXT", "/A B/E", "/Lied 2.mp3")

    def test_generated_short_names_do_not_replace_real_ones(self):
        for names in (("/LIED 1.MP3", "/LIED1.MP3"), ("/Lied 1.mp3", "/LIED1.MP3"),
                      ("/Long name one.mp3", "/LONGNA~1.MP3", "/Long name two.mp3"),
                      ("/A B/X.TXT", "/AB/X.TXT", "/AB/x y.txt", "/AB/XY.TXT")):
            with self.subTest(names=names):
                self.check(*names)
                self.path.unlink()

    def test_unresolved_collision_is_refused(self):
        # Without the order above, the second file must not overwrite the first.
        self.disc("/Long name one.mp3", "/LONGNAM.MP3")
        with patch("media.keep_spaces") as context:
            context.return_value.__enter__.return_value = lambda name: name.startswith("Long")
            with self.assertRaisesRegex(ValueError, "cannot convert"):
                with open_disk(self.path):
                    pass

    def test_overlapping_conversions_restore_original_and_isolate_builders(self):
        from pyfatfs.EightDotThree import EightDotThree
        original = vars(EightDotThree)["is_8dot3_conform"]
        inside, finish = Event(), Event()

        def other_conversion():
            with keep_spaces():
                inside.set()
                self.assertTrue(finish.wait(5))
                return EightDotThree.is_8dot3_conform("A B.TXT")

        with ThreadPoolExecutor(1) as pool:
            try:
                with keep_spaces():
                    self.assertTrue(pool.submit(lambda: EightDotThree.is_8dot3_conform("A B.TXT")).result(5))
                    future = pool.submit(other_conversion)
                    self.assertTrue(inside.wait(5))
                self.assertTrue(EightDotThree.is_8dot3_conform(entry_name="A B.TXT"))
            finally:
                finish.set()
            self.assertFalse(future.result(5))
        self.assertIs(vars(EightDotThree)["is_8dot3_conform"], original)

    def test_library_is_unchanged_afterwards(self):
        from pyfatfs.EightDotThree import EightDotThree
        original = EightDotThree.is_8dot3_conform
        with self.assertRaisesRegex(RuntimeError, "stop"), keep_spaces():
            self.assertFalse(EightDotThree.is_8dot3_conform("A B.TXT", encoding="ibm437"))
            self.assertTrue(EightDotThree().is_8dot3_conform("AB.TXT"))
            self.assertFalse(EightDotThree.is_8dot3_conform("ab.txt"))
            raise RuntimeError("stop")
        self.assertIs(EightDotThree.is_8dot3_conform, original)
        self.assertTrue(EightDotThree.is_8dot3_conform("A B.TXT"))
