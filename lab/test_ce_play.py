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
