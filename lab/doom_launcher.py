"""Optional PC-side launcher for a user-installed Chocolate Doom and local IWAD."""
import os
import shutil
import struct
import subprocess
from pathlib import Path


def doom_command(iwad):
    """Check only the local archive header and directory bounds. Never search guest disks."""
    if not iwad.is_file():
        raise ValueError("expected a local DOOM IWAD file")
    path = iwad.resolve(strict=True)
    with path.open("rb") as stream:
        header = stream.read(12)
        length = os.fstat(stream.fileno()).st_size
    if len(header) != 12:
        raise ValueError("short IWAD header")
    magic, count, offset = struct.unpack("<4sII", header)
    if magic != b"IWAD" or count == 0 or offset < 12 or offset + 16 * count > length:
        raise ValueError("invalid IWAD header or directory bounds")
    engine = shutil.which("chocolate-doom") or shutil.which("/usr/games/chocolate-doom")
    if not engine:
        raise ValueError("install Chocolate Doom on the host or omit --doom-iwad")
    return (str(Path(engine).absolute()), "-iwad", str(path), "-window", "-nomusic")


def play(command, pg):
    """Pump the lab window while CE is paused. Do not feed PC inputs into CE."""
    try:
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    except OSError:
        return "error"
    while child.poll() is None:
        event = pg.event.wait(80)
        if event.type == pg.QUIT:
            # Leave the separate application and any unsaved game under user control.
            return "quit"
    return "back" if child.returncode == 0 else "error"
