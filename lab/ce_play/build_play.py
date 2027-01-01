# SPDX-License-Identifier: GPL-2.0-only
"""Cross-build the single-player CE adapter from pinned sources and a private IWAD."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
sys.path.insert(0, str(LAB))
from build import CODE, GUI_API, pack_pe

TITLE = "4e7a13bae59d17ceae86c5e761d399d763d33d47"
BUILDER = "2d7dbca5cac069c6eb849cfebad2efa3ed00c073febc71df07475b95a6f8090a"
PREFIX = 1024
MODULES = """doomgeneric doomstat d_main g_game m_argv m_misc w_file w_wad z_zone
i_video i_input v_video m_bbox tables info d_items m_fixed m_random
p_ceilng p_doors p_enemy p_floor p_inter p_lights p_map p_maputl p_mobj
p_plats p_pspr p_setup p_sight p_spec p_switch p_telept p_tick p_user
r_bsp r_data r_draw r_main r_plane r_segs r_sky r_things""".split()


def title_builder(tmp):
    # #42 may still be under review. Reuse its exact source and license
    # verification instead of vendoring the engine or a second downloader.
    path = LAB / "ce_title/build_title.py"
    if not path.is_file():
        source = subprocess.check_output(["git", "show", TITLE + ":lab/ce_title/build_title.py"], cwd=LAB)
        path = tmp / "build_title.py"
        path.write_bytes(source)
    if hashlib.sha256(path.read_bytes()).hexdigest() != BUILDER:
        raise ValueError("unexpected title builder revision")
    spec = importlib.util.spec_from_file_location("build_title", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.LAB = LAB
    return module


def check_wad(data):
    if len(data) < 12:
        raise ValueError("truncated IWAD")
    ident, count, offset = struct.unpack_from("<4sII", data)
    if ident != b"IWAD" or count > 65535 or offset < 12 or offset + 16 * count > len(data):
        raise ValueError("invalid IWAD directory")
    names = set()
    for pos in range(offset, offset + 16 * count, 16):
        start, size, name = struct.unpack_from("<II8s", data, pos)
        if start + size > len(data):
            raise ValueError("lump exceeds IWAD")
        names.add(name.rstrip(b"\0").upper())
    if not {b"PLAYPAL", b"TITLEPIC", b"TEXTURE1", b"PNAMES", b"COLORMAP",
            b"S_START", b"S_END", b"F_START", b"F_END"} <= names or not names & {b"E1M1", b"MAP01"}:
        raise ValueError("need a playable IWAD, not the title fixture")


def imports(title):
    gui = {k: GUI_API[k] for k in (265, 912, 923, 924, 931, 935, 945)}
    return {**title.IMPORTS, **gui, 653: "sscanf", 729: "_snprintf", 864: "PeekMessageW", 525: "VirtualFree",
            173: "SetFilePointer", 708: "SetCapture", 709: "ReleaseCapture",
            988: "abs", 1041: "malloc", 1054: "realloc", 1043: "memcmp", 1046: "memmove",
            1064: "strchr", 1066: "strcpy", 1090: "tolower", 1147: "_vsnprintf",
            719: "sprintf"}


def compile_game(folder, apis, wad_bytes):
    import ziglang
    from elftools.elf.elffile import ELFFile
    lib = Path(ziglang.__file__).parent / "lib"
    headers = lib / "libc/include"
    zig = [sys.executable, "-I", "-m", "ziglang"]
    sources = [Path(name + ".c") for name in MODULES] + [HERE / "play.c"]
    cc = zig + ["cc", "-target", "mipsel-freestanding-none", "-march=mips2", "-msoft-float",
                "-fno-pic", "-ffreestanding", "-fshort-wchar", "-fno-stack-protector",
                "-fno-unwind-tables", "-ffunction-sections", "-fdata-sections", "-Os",
                "-isystem", str(headers / "mips-linux-musl"), "-isystem", str(headers / "generic-musl"),
                "-I.", "-I", str(LAB / "apps"), "-DDOOMGENERIC_RESX=320", "-DDOOMGENERIC_RESY=200",
                "-Dstrcasecmp=_stricmp", "-Dstrncasecmp=_strnicmp", "-Dvsnprintf=_vsnprintf", "-Dsnprintf=_snprintf",
                f"-DWAD_BYTES={wad_bytes}", "-c"]

    def compile_one(source):
        subprocess.run(cc + [source, "-o", source.stem + ".o"], cwd=folder, check=True)

    with ThreadPoolExecutor(max_workers=4) as jobs:
        list(jobs.map(compile_one, sources))
    subprocess.run(zig + ["build-obj", "-target", "mipsel-freestanding-none",
                         "-mcpu=mips2+soft_float", "-O", "ReleaseSmall", "-fno-PIC",
                         "-ffunction-sections", lib / "compiler_rt.zig", "-femit-bin=rt.o"],
                   cwd=folder, check=True)
    symbols = [f"{name} = {CODE + 16*i:#x};" for i, name in enumerate(apis.values())]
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
    (folder / "play.ld").write_text("\n".join(symbols) +
                                    layout.replace("START_ADDRESS", hex(CODE + PREFIX)), encoding="ascii")
    objects = [source.stem + ".o" for source in sources]
    subprocess.run(zig + ["ld.lld", "--gc-sections", "--fatal-warnings", "-T", "play.ld",
                          *objects, "rt.o", "-o", "play.elf"], cwd=folder, check=True)
    with (folder / "play.elf").open("rb") as stream:
        elf = ELFFile(stream)
        linked = {s.name for s in elf.get_section_by_name(".symtab").iter_symbols() if s["st_size"]}
        required = {"G_InitNew", "P_SetupLevel", "P_Ticker", "R_RenderPlayerView",
                    "D_PageDrawer", "I_FinishUpdate", "DG_DrawFrame"}
        if not required <= linked:
            raise ValueError(f"missing engine functions: {sorted(required - linked)}")
        return pack_pe(elf, list(apis), prefix_size=PREFIX)


def stick_image(path, app, wad):
    from pyfatfs.PyFat import PyFat
    from pyfatfs.PyFatFS import PyFatFS
    path.touch(mode=0o600, exist_ok=False)
    fat = PyFat()
    fat.mkfs(str(path), 32, size=max(64 << 20, len(wad) + (16 << 20) + 511) & ~511, volume_id=122)
    fat.close()
    with PyFatFS(str(path)) as volume:
        volume.writebytes("/Play.exe", app)
        volume.writebytes("/PLAY.WAD", wad)


def build(work, iwad):
    work = work.expanduser().resolve()
    if work == LAB.parent or LAB.parent in work.parents:
        raise ValueError("use a private directory outside the repository")
    work.mkdir(parents=True, mode=0o700, exist_ok=True)
    data = iwad.read_bytes()
    check_wad(data)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        folder = Path(tmp)
        title = title_builder(folder)
        title.engine(work, folder)
        apis = imports(title)
        app = compile_game(folder, apis, len(data))
        target = Path(tempfile.mkdtemp(prefix="ce-play-", dir=work))
        (target / "LICENSE").write_bytes((folder / "LICENSE").read_bytes())
        stick = target / "stick.img"
        stick_image(stick, app, data)
        print(stick, flush=True)
        return app, stick, apis


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--iwad", type=Path, required=True, help="trusted private Freedoom IWAD")
    args = parser.parse_args()
    build(args.work, args.iwad)


if __name__ == "__main__":
    main()
