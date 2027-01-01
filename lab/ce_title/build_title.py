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
sys.path.insert(0, str(LAB))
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


# The CE loader resolves COREDLL by ordinal. Keep the existing 32-thunk limit.
IMPORTS = {
    95: "RegisterClassW", 246: "CreateWindowExW", 262: "GetDC", 263: "ReleaseDC",
    264: "DefWindowProcW", 278: "ValidateRect", 541: "OutputDebugStringW",
    859: "DispatchMessageW", 861: "GetMessageW", 1177: "GetModuleHandleW",
    1044: "memcpy", 1047: "memset", 6: "ExitThread", 1667: "StretchDIBits",
    524: "VirtualAlloc", 535: "GetTickCount", 496: "Sleep",
    1018: "free", 1346: "calloc", 1065: "strcmp", 1068: "strlen", 1070: "strncmp",
    1071: "strncpy", 1410: "_stricmp", 1411: "_strnicmp", 993: "atoi", 1091: "toupper",
    168: "CreateFileW", 170: "ReadFile", 553: "CloseHandle",
}
MODULES = ("doomgeneric doomstat d_main g_game m_argv m_misc w_file w_wad z_zone "
           "i_video i_input v_video m_bbox tables").split()


def compile_title(folder, wad):
    import ziglang
    from elftools.elf.elffile import ELFFile
    from build import CODE, PREFIX, pack_pe

    checksum = 2166136261
    for b in wad:
        checksum = ((checksum ^ b) * 16777619) & 0xffffffff
    headers = Path(ziglang.__file__).parent / "lib/libc/include"
    zig = [sys.executable, "-I", "-m", "ziglang"]
    sources = [name + ".c" for name in MODULES] + [str(Path(__file__).with_name("ce.c").resolve())]
    cc = zig + ["cc", "-target", "mipsel-freestanding-none", "-march=mips2",
                "-msoft-float", "-fno-pic",
                "-ffreestanding", "-fshort-wchar", "-fno-stack-protector",
                "-fno-unwind-tables", "-ffunction-sections", "-fdata-sections", "-Os",
                "-isystem", str(headers / "mips-linux-musl"),
                "-isystem", str(headers / "generic-musl"), "-I.", "-I", str(LAB / "apps"),
                "-DDOOMGENERIC_RESX=320", "-DDOOMGENERIC_RESY=200",
                "-Dstrcasecmp=_stricmp", "-Dstrncasecmp=_strnicmp",
                f"-DWAD_BYTES={len(wad)}", f"-DWAD_CHECK={checksum}u",
                "-c"]
    for source in sources:
        subprocess.run(cc + [source, "-o", Path(source).stem + ".o"], cwd=folder, check=True)
    symbols = [f"{name} = {CODE + i * 16:#x};" for i, name in enumerate(IMPORTS.values())]
    layout = """
ENTRY(start)
SECTIONS {
  . = START_ADDRESS;
  .text : { *(.text*) *(.rodata*) }
  . = ALIGN(4096);
  .data : { LONG(0) *(.data*) *(.sdata*) *(.got*) *(.sbss*) *(.bss*) *(COMMON) }
  /DISCARD/ : { *(.MIPS.abiflags) *(.reginfo) *(.pdr) *(.comment) *(.eh_frame*) }
}
"""
    (folder / "title.ld").write_text("\n".join(symbols) +
                                     layout.replace("START_ADDRESS", hex(CODE + PREFIX)), encoding="ascii")
    objects = [Path(source).stem + ".o" for source in sources]
    subprocess.run(zig + ["ld.lld", "--gc-sections", "--fatal-warnings", "-T", "title.ld",
                          *objects, "-o", "title.elf"], cwd=folder, check=True)
    with (folder / "title.elf").open("rb") as binary:
        return pack_pe(ELFFile(binary), list(IMPORTS))


def make_stick(path, app, wad):
    from pyfatfs.PyFat import PyFat
    from pyfatfs.PyFatFS import PyFatFS
    path.touch(exist_ok=False)
    fat = PyFat()
    fat.mkfs(str(path), 32, size=64 << 20, volume_id=121)
    fat.close()
    with PyFatFS(str(path)) as volume:
        volume.writebytes("/Demo.exe", app)
        volume.writebytes("/TITLE.WAD", wad)


def expected_pixels(png):
    """Independent reference from the original RGB art, without decoding the IWAD."""
    import pygame
    image = pygame.image.load(io.BytesIO(png), "title.png")
    # doomgeneric tables.c, gamma level 0. Sample the center of each
    # source pixel's footprint after CE scales 320x200 to 800x480.
    expected = []
    for y in range(200):
        for x in range(320):
            r, g, b = [v + (v < 128) for v in image.get_at((x, y))[:3]]
            value = (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3)
            offset = ((2*y + 1) * 480 // 400) * 800 + (2*x + 1) * 800 // 640
            expected.append((2 * offset, value))
    return expected


def matches(frame, expected):
    return len(frame) == 800 * 480 * 2 and all(
        struct.unpack_from("<H", frame, offset)[0] == color for offset, color in expected)


def verify(kernel, stick, png):
    board = LAB / ".venv/board"
    if not (board / "libunicorn.so.2").is_file():
        raise ValueError("build the MIPS board library with make -C lab check-board")
    os.environ["LIBUNICORN_PATH"] = str(board)
    from desktop import DESKTOP
    from kernel import Kernel
    from main import boot
    from media import open_disk
    nk = kernel.read_bytes()
    exports = Kernel(nk).coredll()
    for ordinal, name in IMPORTS.items():
        if exports.get(ordinal) != name:
            raise ValueError(f"wrong COREDLL export at {ordinal}: expected {name}")
    expected = expected_pixels(png)
    refresh = hits = 0

    def observe(frame, buttons):
        nonlocal refresh, hits
        if not frame:
            return True
        refresh += 1
        # Desktop -> My Device -> MD -> Demo.exe. No game input.
        point = {90: (35, 22), 630: (187, 68), 1350: (35, 68)}.get(refresh)
        if point:
            buttons.extend((flag, *point) for flag in (7, 13, 7, 13))
        if refresh > 1350 and refresh % 10 == 0:
            hits = hits + 1 if matches(frame, expected) else 0
        return hits < 2 and refresh < 4000

    with open_disk(stick) as disk:
        report = boot(nk, "desktop", False, disk=disk, view=observe)
    if (report["stop"] != DESKTOP or "bus_fault" in report or hits < 2
            or "CE title: frame presented" not in report["uart"]):
        raise RuntimeError(f"No verified CE title at refresh {refresh}: {report['stop']}, "
                           f"UART tail: {report['uart'][-300:]}")
    print(f"CE guest title verified at refresh {refresh}, 64000 samples on two frames")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--verify", type=Path, metavar="NK.BIN", help="boot the lab desktop and check the title")
    args = parser.parse_args()
    work = private(args.work)
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=work) as temp:
        target = Path(temp)
        engine(work, target)
        png, notice = freedm(work)
        wad = title_wad(png)
        app = compile_title(target, wad)
        out = Path(tempfile.mkdtemp(prefix="ce-title-", dir=work))
        (out / "LICENSE").write_bytes((target / "LICENSE").read_bytes())
        (out / "COPYING.adoc").write_bytes(notice)
        stick = out / "stick.img"
        make_stick(stick, app, wad)
        print("CE executable", len(app), "bytes on", stick, flush=True)
        print("Verified doomgeneric", ENGINE, "and FreeDM visual IWAD", hashlib.sha256(wad).hexdigest())
        if args.verify:
            verify(args.verify, stick, png)


if __name__ == "__main__":
    main()
