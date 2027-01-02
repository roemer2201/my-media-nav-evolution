"""Cross-compile a freestanding C file and wrap the linked MIPS sections in CE PE32."""

import io
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from elftools.elf.elffile import ELFFile

# Confirmed against the named exports in NK.bin 9.1.3. No SDK files needed.
GUI_API = {
    95: "RegisterClassW", 246: "CreateWindowExW", 262: "GetDC", 263: "ReleaseDC",
    264: "DefWindowProcW", 265: "DestroyWindow", 278: "ValidateRect",
    541: "OutputDebugStringW", 859: "DispatchMessageW", 861: "GetMessageW",
    885: "GetSystemMetrics", 895: "CreateFontIndirectW", 912: "DeleteObject",
    921: "SelectObject", 923: "SetBkMode", 924: "SetTextColor",
    931: "CreateSolidBrush", 935: "FillRect", 945: "DrawTextW", 1177: "GetModuleHandleW",
    1044: "memcpy", 1047: "memset",
    # Full CE only. The isolated GUI backend does not simulate wave audio.
    528: "LoadLibraryW", 529: "FreeLibrary", 530: "GetProcAddressW",
    399: "waveOutOpen", 384: "waveOutClose", 385: "waveOutPrepareHeader",
    386: "waveOutUnprepareHeader", 387: "waveOutWrite", 390: "waveOutReset", 496: "Sleep",
    # Full CE runtime probe. Only referenced functions use thunk slots.
    168: "CreateFileW", 170: "ReadFile", 553: "CloseHandle",
    524: "VirtualAlloc", 525: "VirtualFree", 23: "GetLocalTime", 535: "GetTickCount",
    875: "SetTimer", 876: "KillTimer", 1667: "StretchDIBits",
    910: "CreateCompatibleDC", 911: "DeleteDC", 902: "CreateCompatibleBitmap", 903: "BitBlt",
}
BASE = 0x10000
CODE = 0x11000
PREFIX = 0x200  # space for 32 import thunks before the compiled code


def align(n, step=4096):
    return (n + step - 1) & -step


def pack_pe(elf, imports, *, prefix_size=PREFIX):
    """Emit a fixed-base, relocation-stripped image. Import by CE ordinal."""
    text = elf.get_section_by_name(".text")
    data = elf.get_section_by_name(".data")
    if prefix_size % 16 or text["sh_addr"] != CODE + prefix_size or len(imports) > prefix_size // 16:
        raise ValueError("unexpected link layout or too many imports")
    for section in elf.iter_sections():
        if section["sh_flags"] & 2 and section["sh_size"] and section.name not in (".text", ".data"):
            raise ValueError(f"unhandled allocated section: {section.name}")
    d_rva = data["sh_addr"] - BASE
    i_rva = align(d_rva + data["sh_size"])
    # Import descriptor, null descriptor, lookup array, IAT, DLL name.
    table = b"".join(struct.pack("<I", 0x80000000 | k) for k in imports) + bytes(4)
    iat = i_rva + 40 + len(table)
    directory = (struct.pack("<5I", i_rva + 40, 0, 0, iat + len(table), iat)
                 + bytes(20) + table * 2 + b"COREDLL.dll\0")
    # Use a signed low half for lw, preserving the caller's return address.
    prefix = bytearray(prefix_size)
    for i in range(len(imports)):
        addr = BASE + iat + 4 * i
        struct.pack_into("<4I", prefix, i * 16, 0x3c190000 | ((addr + 0x8000) >> 16),
                         0x8f390000 | (addr & 0xffff), 0x03200008, 0)
    sections = [(b".text", CODE - BASE, prefix + text.data(), 0x60000020),
                (b".data", d_rva, data.data(), 0xc0000040),
                (b".idata", i_rva, directory, 0xc0000040)]
    result = bytearray(512)
    result[:2] = b"MZ"
    struct.pack_into("<I", result, 60, 0x80)
    struct.pack_into("<4sHHIIIHH", result, 0x80, b"PE\0\0", 0x166, 3, 0, 0, 0, 224, 0x103)
    opt = 0x98
    code_size, data_size, import_size = (align(len(chunk), 512) for _, _, chunk, _ in sections)
    struct.pack_into("<HBB9I", result, opt, 0x10b, 0, 0, code_size, data_size + import_size, 0,
                     elf.header.e_entry - BASE, CODE - BASE, d_rva, BASE, 4096, 512)
    struct.pack_into("<6H4I2H6I", result, opt + 40, 6, 0, 0, 0, 6, 0, 0,
                     i_rva + 4096, 512, 0, 9, 0x100, 65536, 4096, 1 << 20, 4096, 0, 16)
    if imports:
        struct.pack_into("<II", result, opt + 104, i_rva, 40)
        struct.pack_into("<II", result, opt + 192, iat, len(table))
    for index, (name, rva, chunk, flags) in enumerate(sections):
        length = align(len(chunk), 512)
        struct.pack_into("<8s6I2HI", result, opt + 224 + 40 * index,
                         name, len(chunk), rva, length, len(result), 0, 0, 0, 0, flags)
        result.extend(chunk.ljust(length, b"\0"))
    return bytes(result)


def compile_app(source):
    """Link only the CE symbols actually referenced by this translation unit."""
    zig = [sys.executable, "-I", "-m", "ziglang"]
    with tempfile.TemporaryDirectory() as work:
        obj, script, linked = (Path(work) / x for x in ("app.o", "app.ld", "app.elf"))
        subprocess.run(zig + ["cc", "-target", "mipsel-freestanding-none", "-march=mips2",
                              "-msoft-float", "-fno-pic", "-ffreestanding", "-fshort-wchar",
                              "-fno-stack-protector", "-fno-unwind-tables", "-Os", "-Wall", "-Werror",
                              "-I", str(Path(__file__).parent / "apps"), "-c", str(source.resolve()),
                              "-o", str(obj)], check=True)
        symbols = ELFFile(io.BytesIO(obj.read_bytes())).get_section_by_name(".symtab")
        names = {sym.name for sym in symbols.iter_symbols() if sym["st_shndx"] == "SHN_UNDEF"}
        imports = [k for k, v in GUI_API.items() if v in names]
        bindings = [f"{GUI_API[key]} = {CODE + 16 * i:#x};" for i, key in enumerate(imports)]
        script.write_text("\n".join(bindings) + """
ENTRY(start)
SECTIONS {
  . = 0x11200;
  .text : { *(.text*) *(.rodata*) }
  . = ALIGN(4096);
  .data : { LONG(0) *(.data*) *(.sdata*) *(.got*) *(.sbss*) *(.bss*) *(COMMON) }
  /DISCARD/ : { *(.MIPS.abiflags) *(.reginfo) *(.pdr) *(.comment) *(.eh_frame*) }
}
""", encoding="ascii")
        subprocess.run(zig + ["ld.lld", "--fatal-warnings", "-T", str(script),
                              str(obj), "-o", str(linked)], check=True)
        return pack_pe(ELFFile(io.BytesIO(linked.read_bytes())), imports)
