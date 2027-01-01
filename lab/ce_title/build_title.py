# SPDX-License-Identifier: GPL-2.0-only
"""Build a native CE 6 MIPS title screen. Run with the lab's Python -I.

From the repository root, after make -C lab setup:
  lab/.venv/bin/python -I lab/ce_title/build_title.py --work /absolute/private/path

Add --self-test for the firmware-free MIPS check. For the guest check,
first run make -C lab check-board, then add --verify "/path/to/NK.bin".
To inspect the image interactively, use the printed stick.img path:
  MEDIANAV_LAB_INPUT="$NK" MEDIANAV_LAB_USB="$STICK" make -C lab desktop
Open My Device, MD, Demo in Explorer. Close the lab window after the title.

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
import tarfile
import tempfile

LAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB))
ENGINE = "e257a09527062bfb986b6e5e0780839b6cbd5b71"
SOURCES = "51a379af7d1f4f05bb49a90b86e48c872bef60b8a1e060bc90bdd4a2685b3622"
FREEDOOM = "cfb8644b1a8dc7d7d2177e6a892ccaa2922bdaae"  # v0.13.0
ART = "efe1780459952f9b8705ec10273d0f10ce04b963427c0db2c0b7d9d4c0c0356c"
WAD_SHA256 = "3d9fe95593a2b17600700da2559a302ef4bcf84deeea87f6b6dc4b603a1731d0"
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
        elf = ELFFile(binary)
        linked = {s.name for s in elf.get_section_by_name(".symtab").iter_symbols() if s["st_size"]}
        required = {"D_StartTitle", "D_DoAdvanceDemo", "D_PageDrawer", "W_AddFile",
                    "V_DrawPatch", "I_FinishUpdate", "DG_DrawFrame"}
        if not required <= linked:
            raise ValueError(f"missing engine functions: {sorted(required - linked)}")
        return pack_pe(elf, list(IMPORTS))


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
    return len(expected) == 64000 and len(frame) == 800 * 480 * 2 and all(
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


def self_test(app, wad, png):
    """Run the linked MIPS program without firmware and inspect its CE calls."""
    from display import Display
    from guest import RETURN, RW
    from unicorn.mips_const import UC_MIPS_REG_PC

    for action, arg in ((private, LAB), (lambda data: check(data, WAD_SHA256), wad[:-1])):
        try:
            action(arg)
        except ValueError:
            continue
        raise ValueError("private path or integrity guard failed")

    class Trial(Display):
        def __init__(self, data, failure=None):
            self.data, self.failure = data, failure
            self.bitmap = self.exit_code = None
            self.closed = False
            super().__init__(app)

        def resume(self, entry=None):
            # The WAD checksum and two renderer passes exceed the tiny GUI
            # demo's instruction budget. Keep this local to the build test.
            self.waiting = False
            pc = entry or self.cpu.reg_read(UC_MIPS_REG_PC)
            self.cpu.emu_start(pc, RETURN, timeout=10000000, count=12000000)
            if not self.waiting:
                raise ValueError("title did not reach GetMessageW or ExitThread")

        def api(self, dll, key):
            a, b, c, d = (self.arg(i) for i in range(4))
            if key == 6:
                self.exit_code = a
                return None
            if key == 524 and (a, b, c, d) == (0, 4 << 20, 0x3000, 4):
                if self.failure == "zone":
                    return 0
                self.cpu.mem_map(0x3000000, b, RW)
                return 0x3000000
            if key == 168 and self.string(a) == r"\MD\TITLE.WAD" and b == 0x80000000 and self.arg(4) == 3:
                return 0xffffffff if self.data is None else 44
            if key == 170 and a == 44:
                self.cpu.mem_write(b, self.data[:c])
                self.put(d, len(self.data[:c]))
                return int(self.failure != "read")
            if key == 553 and a == 44:
                self.closed = True
                return 1
            if key == 1346 and a * b <= 4096:
                self.cpu.mem_map(0x4000000, 4096, RW)
                return 0x4000000
            if key == 1018 and a == 0:
                return 0
            if key == 1091:
                return ord(chr(a).upper())

            def string(addr, size=128):
                return bytes(self.cpu.mem_read(addr, size)).split(b"\0")[0]

            if key in (1410, 1411, 1065, 1070):
                size = c if key in (1411, 1070) else 128
                left, right = string(a, size), string(b, size)
                if key in (1410, 1411):
                    left, right = left.lower(), right.lower()
                return (left > right) - (left < right)
            if key == 1068:
                return len(string(a))
            if key == 1071:
                self.cpu.mem_write(a, string(b, c).ljust(c, b"\0"))
                return a
            if key == 1667:
                self.require_dc(a)
                args = tuple(self.arg(i) for i in range(1, 13))
                header = struct.unpack("<13I", self.cpu.mem_read(args[9], 52))
                if (args[:8] != (0, 0, 800, 480, 0, 0, 320, 200) or args[10:] != (0, 0xcc0020)
                        or header != (40, 320, 200, 0x100001, 3, 128000, 0, 0, 0, 0, 0xf800, 0x7e0, 0x1f)):
                    raise ValueError("unexpected StretchDIBits parameters")
                if self.failure == "blit":
                    return 0
                self.bitmap = bytes(self.cpu.mem_read(args[8], 128000))
                return 200
            if self.failure == {95: "class", 246: "window", 262: "dc"}.get(key, ""):
                return 0
            return super().api(dll, key)

    trial = Trial(wad)
    expected = expected_pixels(png)
    pixels = b"".join(struct.pack("<H", color) for _, color in expected)
    bottom_up = b"".join(pixels[i:i+640] for i in range(199*640, -1, -640))
    marker = "CE title: frame presented"
    if (trial.bitmap != bottom_up or not trial.closed or trial.exit_code is not None
            or marker not in trial.debug):
        raise ValueError("MIPS title did not present the expected bitmap")
    # Independently map the guest's bottom-up rows to the display. A single
    # changed sample, or an incomplete frame, must invalidate the match.
    frame = bytearray(800 * 480 * 2)
    for y in range(200):
        for x in range(320):
            pos = ((199 - y) * 320 + x) * 2
            dst = (int((y + 0.5) * 2.4) * 800 + int((x + 0.5) * 2.5)) * 2
            frame[dst:dst+2] = trial.bitmap[pos:pos+2]
    if not matches(frame, expected) or matches(frame[:-2], expected):
        raise ValueError("incorrect frame geometry")
    frame[expected[-1][0]] ^= 1
    if matches(frame, expected):
        raise ValueError("accepted corrupted title")
    for data, fault, message in (
        (None, None, "missing TITLE.WAD"), (wad[:-1], None, "read failed"),
        (wad + b"x", None, "read failed"), (b"x" + wad[1:], None, "unexpected IWAD"),
        (wad, "zone", "no zone"), (wad, "read", "read failed"), (wad, "class", "register failed"),
        (wad, "window", "window failed"), (wad, "dc", "no DC"), (wad, "blit", "blit failed"),
    ):
        trial = Trial(data, fault)
        if (trial.bitmap is not None or trial.exit_code != 1 or marker in trial.debug
                or "CE title: " + message not in trial.debug):
            raise ValueError(f"expected a clean stop for {message}")
    print("MIPS bitmap and ten error cases passed without firmware")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--work", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--self-test", action="store_true", help="test the MIPS image without CE firmware")
    mode.add_argument("--verify", type=Path, metavar="NK.BIN", help="boot the lab desktop and check the title")
    args = parser.parse_args()
    work = private(args.work)
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=work) as temp:
        target = Path(temp)
        engine(work, target)
        png, notice = freedm(work)
        wad = check(title_wad(png), WAD_SHA256)
        app = compile_title(target, wad)
        if args.self_test:
            self_test(app, wad, png)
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
