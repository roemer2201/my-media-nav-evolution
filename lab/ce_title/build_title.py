# SPDX-License-Identifier: GPL-2.0-only
"""Build a native CE 6 MIPS title screen. Run with the lab's Python -I.

From the repository root, after make -C lab setup:
  lab/.venv/bin/python -I lab/ce_title/build_title.py --work /absolute/private/path

Only use a trusted, private working directory outside the checkout.
The engine is GPLv2 (see the pinned LICENSE). The FreeDM title artwork is
BSD-3-Clause (see Freedoom COPYING.adoc). Keep both notices with local builds.
No music, maps or commercial game data are required.
"""

import argparse
import hashlib
import io
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

LAB = Path(__file__).resolve().parents[1]
ENGINE = "e257a09527062bfb986b6e5e0780839b6cbd5b71"
SOURCES = "51a379af7d1f4f05bb49a90b86e48c872bef60b8a1e060bc90bdd4a2685b3622"
FREEDOOM = "cfb8644b1a8dc7d7d2177e6a892ccaa2922bdaae"  # v0.13.0
ART = "efe1780459952f9b8705ec10273d0f10ce04b963427c0db2c0b7d9d4c0c0356c"
NOTICE = "ed60abcf1ff64bf61bf8b4c585ab63643d655a21f8997ba284c01f94ed681fc5"


def private(path):
    path = path.expanduser().resolve()
    if path == LAB.parent or LAB.parent in path.parents:
        raise ValueError("use a work directory outside the repository")
    return path


def check(data, digest):
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("unexpected SHA-256 for pinned input")
    return data


def checkout(work, project, revision, options):
    dest = private(work / project.split("/")[1])
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            src = Path(tmp) / "source"
            subprocess.run(["git", "clone", "--no-checkout", *options,
                            "https://github.com/" + project + ".git", str(src)], check=True)
            subprocess.run(["git", "-C", str(src), "cat-file", "-e", revision + "^{commit}"], check=True)
            src.rename(dest)
    return dest


def engine(work, target):
    """Compile only the checked bytes, never a possibly modified work tree."""
    src = checkout(work, "ozkl/doomgeneric", ENGINE, [])
    data = subprocess.check_output(["git", "-C", str(src), "archive", "--format=tar",
                                    ENGINE, "LICENSE", "doomgeneric/"])
    import tarfile
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        files = {f.name: archive.extractfile(f).read() for f in archive
                 if f.isfile() and (f.name == "LICENSE" or f.name.endswith((".c", ".h")))}
    digest = hashlib.sha256()
    for name in sorted(files):
        digest.update(name.encode("ascii") + b"\0" + hashlib.sha256(files[name]).digest())
    if digest.hexdigest() != SOURCES:
        raise ValueError("doomgeneric source or license mismatch")
    for name, content in files.items():
        (target / Path(name).name).write_bytes(content)


def freedm(work):
    """Read only the title art and license from the blob-filtered checkout."""
    src = checkout(work, "freedoom/freedoom", FREEDOOM,
                   ["--filter=blob:none", "--depth=1", "--branch=v0.13.0"])

    def read(name, digest):
        return check(subprocess.check_output(["git", "-C", str(src), "show",
                                              FREEDOOM + ":" + name]), digest)

    return read("graphics/titlepic/freedm_titlepic.png", ART), read("COPYING.adoc", NOTICE)


def title_wad(png):
    """Losslessly pack the 320x200 FreeDM artwork as two standard IWAD lumps.

    The guest engine still has to read the directory, decode column posts,
    apply its palette/gamma table and render the title. No CE pixels here.
    """
    os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
    import pygame
    image = pygame.image.load(io.BytesIO(png), "title.png")
    if image.get_size() != (320, 200):
        raise ValueError("expected 320x200 artwork")
    colors = {}
    indices = bytearray()
    for y in range(200):
        for x in range(320):
            rgb = bytes(image.get_at((x, y))[:3])
            indices.append(colors.setdefault(rgb, len(colors)))
    palette = b"".join(colors).ljust(768, b"\0")
    columns = [b"\x00\xc8\x00" + indices[x::320] + b"\x00\xff" for x in range(320)]
    offsets = [8 + 4 * 320 + x * 205 for x in range(320)]
    patch = struct.pack("<4h320I", 320, 200, 0, 0, *offsets) + b"".join(columns)
    directory = struct.pack("<II8sII8s", 12, 768, b"PLAYPAL", 780, len(patch), b"TITLEPIC")
    return struct.pack("<4sII", b"IWAD", 2, 780 + len(patch)) + palette + patch + directory


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    work = private(args.work)
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=work) as temp:
        target = Path(temp)
        engine(work, target)
        png, notice = freedm(work)
        wad = title_wad(png)
        print("Verified doomgeneric", ENGINE, "and FreeDM visual IWAD", hashlib.sha256(wad).hexdigest())


if __name__ == "__main__":
    main()
