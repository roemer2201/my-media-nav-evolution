#!/usr/bin/env python3
"""mips_scan.py - static helpers for MIPS32 little-endian WinCE PE binaries (capstone).

Usage:
  python3 -I mips_scan.py <binary> iatrefs  <iat_va> [<iat_va> ...]   code sites loading these IAT slots
  python3 -I mips_scan.py <binary> imm      <value> [<mnemonic>]       instructions with this immediate
  python3 -I mips_scan.py <binary> dis      <va> [<count>]             disassemble from VA
  python3 -I mips_scan.py <binary> func     <va>                       guess enclosing function via .pdata

Read-only. Prints VA and file offset for every hit.
"""
import struct
import sys

import capstone
import pefile


class Image:
    def __init__(self, path):
        self.pe = pefile.PE(path)
        self.base = self.pe.OPTIONAL_HEADER.ImageBase
        self.data = open(path, "rb").read()
        self.text = next(s for s in self.pe.sections if s.Name.startswith(b".text"))
        self.cs = capstone.Cs(capstone.CS_ARCH_MIPS, capstone.CS_MODE_MIPS32 + capstone.CS_MODE_LITTLE_ENDIAN)
        self.cs.detail = True

    def va_to_off(self, va):
        return self.pe.get_offset_from_rva(va - self.base)

    def text_insns(self):
        start = self.text.PointerToRawData
        size = min(self.text.SizeOfRawData, self.text.Misc_VirtualSize)
        va0 = self.base + self.text.VirtualAddress
        code = self.data[start:start + size]
        # Disassemble word by word so that bad words do not stop the sweep.
        for i in range(0, len(code) - 3, 4):
            for ins in self.cs.disasm(code[i:i + 4], va0 + i):
                yield ins

    def dis(self, va, count=40):
        off = self.va_to_off(va)
        code = self.data[off:off + 4 * count]
        return list(self.cs.disasm(code, va))

    def pdata(self):
        """MIPS IMAGE_RUNTIME_FUNCTION_ENTRY: Begin, End, ExceptionHandler, HandlerData, PrologEnd (5 x u32)."""
        sec = next((s for s in self.pe.sections if s.Name.startswith(b".pdata")), None)
        if sec is None:
            return []
        raw = sec.get_data()[:sec.Misc_VirtualSize]
        out = []
        for i in range(0, len(raw) - 19, 20):
            begin, end, _, _, prolog_end = struct.unpack_from("<5I", raw, i)
            if begin == 0:
                continue
            out.append((begin, end, prolog_end))
        return out

    def func_of(self, va):
        for b, e, _ in self.pdata():
            if b <= va < e:
                return b, e
        return None


def fmt(img, ins, note=""):
    return "0x%08x off=0x%06x  %s  %-8s %s %s" % (ins.address, img.va_to_off(ins.address),
                                                ins.bytes.hex(), ins.mnemonic, ins.op_str, note)


def cmd_iatrefs(img, targets):
    targets = {int(t, 0) for t in targets}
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
                    print(fmt(img, ins, "-> 0x%08x  func=%s" % (va, "0x%08x" % f[0] if f else "?")))


def cmd_imm(img, value, mnem=None):
    value = int(value, 0)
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
            print(fmt(img, ins, "func=%s" % ("0x%08x" % f[0] if f else "?")))


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    img = Image(sys.argv[1])
    cmd = sys.argv[2]
    rest = sys.argv[3:]
    if cmd == "iatrefs":
        cmd_iatrefs(img, rest)
    elif cmd == "imm":
        cmd_imm(img, rest[0], rest[1] if len(rest) > 1 else None)
    elif cmd == "dis":
        for ins in img.dis(int(rest[0], 0), int(rest[1]) if len(rest) > 1 else 40):
            print(fmt(img, ins))
    elif cmd == "func":
        f = img.func_of(int(rest[0], 0))
        print("0x%08x..0x%08x" % f if f else "not inside a .pdata function")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
