#!/usr/bin/env python3
"""fsum.py - static function summaries for MIPS32 LE WinCE PE binaries (read-only).

Usage:
  python3 -I fsum.py <binary> func   <va>          string refs, IAT calls and jal calls of one function, in order
  python3 -I fsum.py <binary> strref <substring>   code sites that reference strings containing <substring>
  python3 -I fsum.py <binary> callers <va>         jal sites that call <va>

Address constants are recovered from lui + addiu/lw/ori pairs within a short window, so a few
references can be missed (e.g. when the high half is computed elsewhere). Strings are decoded as
UTF-16LE when they look like it, otherwise as ASCII. Nothing is executed.
"""
import argparse
import os
import sys

import pefile

# python3 -I drops the script directory from sys.path; add our own tools directory explicitly.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pe_imports
from mips_scan import Image, number

WINDOW = 96


def read_string(img, va):
    try:
        off, end = img.file_range(va)
    except ValueError:
        return None
    raw = img.data[off:min(end, off + 512)]
    # UTF-16LE: printable low byte, zero high byte
    if len(raw) >= 4 and raw[1] == 0 and 0x20 <= raw[0] < 0x7f:
        chars = []
        for i in range(0, len(raw) - 1, 2):
            c = raw[i] | (raw[i + 1] << 8)
            if c == 0:
                break
            if not (0x20 <= c < 0x7f or c in (9, 10, 13)):
                return None
            chars.append(chr(c))
        if len(chars) >= 2:
            return 'L"{}"'.format("".join(chars).encode("unicode_escape").decode("ascii"))
        return None
    chars = []
    for b in raw:
        if b == 0:
            break
        if not (0x20 <= b < 0x7f or b in (9, 10, 13)):
            return None
        chars.append(chr(b))
    if len(chars) >= 3:
        return '"{}"'.format("".join(chars).encode("unicode_escape").decode("ascii"))
    return None


def load_iat(path):
    ordmap = pe_imports.load_ordinals()
    _, imps = pe_imports.imports(path, ordmap)
    out = {}
    for item in imps:
        name = item["name"] or f"ord{item['ordinal']}"
        out[item["iat_va"]] = f"{item['dll'].split('.')[0]}!{name}"
    return out


def ops_of(ins):
    return [o.strip() for o in ins.op_str.replace("(", ",").replace(")", "").split(",")]


def annotate(img, iat, insns):
    """Yield (ins, note) for instructions that form a string/IAT address or a direct call."""
    hi = {}
    for ins in insns:
        m = ins.mnemonic
        ops = ops_of(ins)
        if m == "lui":
            hi[ops[0]] = (int(ops[1], 0) << 16, ins.address)
            continue
        if m == "jal":
            yield ins, f"call 0x{int(ops[0], 0):08x}"
            continue
        base = imm = None
        if m in ("addiu", "ori") and len(ops) == 3:
            base, imm = ops[1], int(ops[2], 0)
            if m == "ori":
                imm &= 0xffff
        elif m in ("lw", "lh", "lhu", "lb", "lbu") and len(ops) == 3:
            base, imm = ops[2], int(ops[1], 0) if ops[1] else 0
        if base is None or base not in hi or ins.address - hi[base][1] > WINDOW:
            continue
        va = (hi[base][0] + imm) & 0xffffffff
        if va in iat:
            yield ins, "IAT " + iat[va]
            continue
        s = read_string(img, va)
        if s:
            yield ins, f"str 0x{va:08x} {s}"


def func_insns(img, b, e):
    """Use the bounds already found in .pdata and never continue into another section."""
    off, end = img.file_range(b)
    if off + (e - b) > end:
        raise ValueError(f"function at 0x{b:08x} exceeds available file data")
    code = img.data[off:off + (e - b)]
    out = []
    for i in range(0, len(code) - 3, 4):
        out.extend(img.cs.disasm(code[i:i + 4], b + i))
    return out


def run(args):
    img = Image(args.binary)
    # Direct call sites do not depend on third-party ordinal names.
    if args.cmd == "callers":
        for ins in img.text_insns():
            if ins.mnemonic == "jal" and int(ins.op_str, 0) == args.va:
                f = img.func_of(ins.address)
                print("0x{:08x} func={}".format(ins.address, f"0x{f[0]:08x}" if f else "?"))
        return
    iat = load_iat(args.binary)
    if args.cmd == "func":
        bounds = img.func_of(args.va)
        if not bounds:
            raise ValueError(f"0x{args.va:08x} is not inside a .pdata function")
        b, e = bounds
        insns = func_insns(img, b, e)
        print(f"function 0x{b:08x}..0x{e:08x}")
        for ins, note in annotate(img, iat, insns):
            print(f"  0x{ins.address:08x}  {note}")
    elif args.cmd == "strref":
        for b, e, _ in img.pdata():
            insns = func_insns(img, b, e)
            for ins, note in annotate(img, iat, insns):
                if note.startswith("str ") and args.substring.lower() in note.split(" ", 2)[2].lower():
                    print(f"0x{ins.address:08x} func=0x{b:08x}  {note}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("binary")
    commands = p.add_subparsers(dest="cmd", required=True)
    for name in ("func", "callers"):
        commands.add_parser(name).add_argument("va", type=number)
    commands.add_parser("strref").add_argument("substring")
    try:
        run(p.parse_args())
    except (OSError, ValueError, pefile.PEFormatError) as exc:
        p.exit(1, f"error: {exc}\n")


if __name__ == "__main__":
    main()
