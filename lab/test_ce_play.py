"""Firmware-free checks for the native CE game adapter."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PLAY = Path(__file__).resolve().parent / "ce_play"


class TouchTest(unittest.TestCase):
    def test_ce_pointer(self):
        with tempfile.TemporaryDirectory() as work:
            test = Path(work) / "touch"
            subprocess.run([sys.executable, "-I", "-m", "ziglang", "cc", "-Wall", "-Werror",
                            str(PLAY / "test_touch.c"), "-o", str(test)], check=True)
            subprocess.run([str(test)], check=True)


sys.path.insert(0, str(PLAY.parent))
from ce_play import build_play as game
import struct
from unittest.mock import Mock, patch


class BuildTest(unittest.TestCase):
    def test_iwad_directory(self):
        names = b"PLAYPAL TITLEPIC TEXTURE1 PNAMES COLORMAP S_START S_END F_START F_END MAP01".split()
        data = struct.pack("<4sII", b"IWAD", len(names), 12)
        data += b"".join(struct.pack("<II8s", 12, 0, name) for name in names)
        game.check_wad(data)
        game.check_wad(data.replace(b"MAP01", b"E1M1\0"))
        for bad in (b"", data[:-1], data.replace(b"IWAD", b"PWAD"), data.replace(b"MAP01", b"XXXXX"),
                    data.replace(b"F_END", b"XXXXX"), data[:12] + bytes([255])*4 + data[16:]):
            with self.assertRaises(ValueError):
                game.check_wad(bad)
        with self.assertRaisesRegex(ValueError, "private"):
            game.build(PLAY, PLAY / "absent")

    def test_large_import_table_requires_matching_link_address(self):
        elf = Mock()
        text = {"sh_addr": game.CODE + game.PREFIX}
        elf.get_section_by_name.side_effect = [text, {}, text, {}]
        with self.assertRaises(ValueError):
            game.pack_pe(elf, list(range(33)))
        with self.assertRaises(ValueError):
            game.pack_pe(elf, list(range(65)), prefix_size=game.PREFIX)

    def test_build_cli(self):
        for flags, check in (([], False), (["--self-test"], True)):
            with patch.object(sys, "argv", ["build_play.py", "--work", "/private", "--iwad", "input.wad", *flags]), \
                    patch.object(game, "build") as build:
                game.main()
                build.assert_called_once_with(Path("/private"), Path("input.wad"), check=check)
