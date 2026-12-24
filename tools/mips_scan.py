#!/usr/bin/env python3
"""mips_scan.py - static helpers for MIPS32 little-endian WinCE PE binaries (capstone).

Usage:
  python3 -I mips_scan.py <binary> iatrefs  <iat_va> [<iat_va> ...]   code sites loading these IAT slots
  python3 -I mips_scan.py <binary> imm      <value> [<mnemonic>]       instructions with this immediate
  python3 -I mips_scan.py <binary> dis      <va> [<count>]             disassemble from VA
  python3 -I mips_scan.py <binary> func     <va>                       guess enclosing function via .pdata

Read-only. Map the requested VA to file-backed data before decoding.
Prints VA and file offset for every hit.
"""
import argparse
import struct
from pathlib import Path

import capstone
import pefile


class Image:
    def __init__(self, path):
        self.data = Path(path).read_bytes()
        self.pe = pefile.PE(data=self.data)
        self.base = self.pe.OPTIONAL_HEADER.ImageBase
        self.text = next((s for s in self.pe.sections if s.Name.startswith(b".text")), None)
        if self.text is None:
            raise ValueError(f"no .text section in {path}")
        self._functions = None
        self.cs = capstone.Cs(capstone.CS_ARCH_MIPS, capstone.CS_MODE_MIPS32 + capstone.CS_MODE_LITTLE_ENDIAN)
        self.cs.detail = True

    def file_range(self, va):
        """Return the file offset and exclusive end of the backed range containing va."""
        # pefile can return the RVA itself for unmapped addresses, including
        # negative ones. Python slices would then read unrelated bytes at EOF.
        rva = va - self.base
        section = self.pe.get_section_by_rva(rva)
        if section is None:
            start, off, end = 0, rva, self.pe.OPTIONAL_HEADER.SizeOfHeaders
        else:
            start = section.get_PointerToRawData_adj()
            off = section.get_offset_from_rva(rva)
            end = start + section.SizeOfRawData
        end = min(end, len(self.data))
        if not start <= off < end:
            raise ValueError(f"VA 0x{va:x} is not backed by file data")
        return off, end

    def va_to_off(self, va):
        return self.file_range(va)[0]

    def text_insns(self):
        start = self.text.get_PointerToRawData_adj()
        size = min(self.text.SizeOfRawData, self.text.Misc_VirtualSize or self.text.SizeOfRawData)
        va0 = self.base + self.text.VirtualAddress
        code = self.data[start:start + size]
        # Disassemble word by word so that bad words do not stop the sweep.
        for i in range(0, len(code) - 3, 4):
            yield from self.cs.disasm(code[i:i + 4], va0 + i)

    def dis(self, va, count=40):
        if count <= 0:
            raise ValueError("instruction count must be positive")
        off, end = self.file_range(va)
        code = self.data[off:min(end, off + 4 * count)]
        return list(self.cs.disasm(code, va))

    def pdata(self):
        """MIPS IMAGE_RUNTIME_FUNCTION_ENTRY: Begin, End, ExceptionHandler, HandlerData, PrologEnd (5 x u32)."""
        if self._functions is not None:
            return self._functions
        sec = next((s for s in self.pe.sections if s.Name.startswith(b".pdata")), None)
        if sec is None:
            return []
        raw = sec.get_data()[:sec.Misc_VirtualSize]
        out = []
        for i in range(0, len(raw) - 19, 20):
            begin, end, _, _, prolog_end = struct.unpack_from("<5I", raw, i)
            if begin == 0 or end <= begin:
                continue
            out.append((begin, end, prolog_end))
        self._functions = out
        return out

    def func_of(self, va):
        for b, e, _ in self.pdata():
            if b <= va < e:
                return b, e
        return None


def fmt(img, ins, note=""):
    return (f"0x{ins.address:08x} off=0x{img.va_to_off(ins.address):06x}  "
            f"{ins.bytes.hex()}  {ins.mnemonic:<8} {ins.op_str} {note}")


def cmd_iatrefs(img, targets):
    targets = set(targets)
    hi = {}
    for ins in img.text_insns():
        if ins.mnemonic == "lui":
            reg = ins.op_str.split(",")[0]
            hi[reg] = (int(ins.op_str.split(",")[1], 0) << 16, ins.address)
        elif ins.mnemonic in ("lw", "addiu"):
            ops = ins.op_str.replace("(", ",").replace(")", "").split(",")
            ops = [o.strip() for o in ops]
            if ins.mnemonic == "lw" and len(ops) == 3:
                base = ops[2]
                imm = int(ops[1], 0) if ops[1] else 0
            elif ins.mnemonic == "addiu" and len(ops) == 3:
                base = ops[1]
                imm = int(ops[2], 0)
            else:
                continue
            if base in hi and ins.address - hi[base][1] < 64:
                va = (hi[base][0] + imm) & 0xffffffff
                if va in targets:
                    f = img.func_of(ins.address)
                    print(fmt(img, ins, "-> 0x{:08x}  func={}".format(va, f"0x{f[0]:08x}" if f else "?")))


def cmd_imm(img, value, mnem=None):
    for ins in img.text_insns():
        if mnem and ins.mnemonic != mnem:
            continue
        ops = [o.strip() for o in ins.op_str.split(",")]
        try:
            imm = int(ops[-1], 0)
        except ValueError:
            continue
        if imm == value:
            f = img.func_of(ins.address)
            print(fmt(img, ins, f"func=0x{f[0]:08x}" if f else "func=?"))


def number(text):
    """Keep decimal and hexadecimal command-line inputs."""
    return int(text, 0)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("binary")
    commands = p.add_subparsers(dest="cmd", required=True)
    commands.add_parser("iatrefs").add_argument("iat_va", nargs="+", type=number)
    imm = commands.add_parser("imm")
    imm.add_argument("value", type=number)
    imm.add_argument("mnemonic", nargs="?")
    dis = commands.add_parser("dis")
    dis.add_argument("va", type=number)
    dis.add_argument("count", nargs="?", type=number, default=40)
    commands.add_parser("func").add_argument("va", type=number)
    args = p.parse_args()
    try:
        img = Image(args.binary)
        if args.cmd == "iatrefs":
            cmd_iatrefs(img, args.iat_va)
        elif args.cmd == "imm":
            cmd_imm(img, args.value, args.mnemonic)
        elif args.cmd == "dis":
            for ins in img.dis(args.va, args.count):
                print(fmt(img, ins))
        elif args.cmd == "func":
            f = img.func_of(args.va)
            print("0x{:08x}..0x{:08x}".format(*f) if f else "not inside a .pdata function")
    except (OSError, ValueError, pefile.PEFormatError) as exc:
        p.exit(1, f"error: {exc}\n")


if __name__ == "__main__":
    main()
