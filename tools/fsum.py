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
import json
import os
import sys

# python3 -I drops the script directory from sys.path; add our own tools directory explicitly.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pe_imports  # noqa: E402
from mips_scan import Image

WINDOW = 96


def read_string(img, va):
    try:
        off = img.va_to_off(va)
    except Exception:
        return None
    if off is None or off >= len(img.data):
        return None
    raw = img.data[off:off + 512]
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
            return "L\"%s\"" % "".join(chars).encode("unicode_escape").decode("ascii")
        return None
    chars = []
    for b in raw:
        if b == 0:
            break
        if not (0x20 <= b < 0x7f or b in (9, 10, 13)):
            return None
        chars.append(chr(b))
    if len(chars) >= 3:
        return "\"%s\"" % "".join(chars).encode("unicode_escape").decode("ascii")
    return None


def load_iat(path):
    ordmap = json.load(open(pe_imports.DEFAULT_MAP))
    _, imps = pe_imports.imports(path, ordmap)
    return {i["iat_va"]: "%s!%s" % (i["dll"].split(".")[0], i["name"] or "ord%d" % i["ordinal"]) for i in imps}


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
            yield ins, "call 0x%08x" % int(ops[0], 0)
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
            yield ins, "str 0x%08x %s" % (va, s)


def func_insns(img, va):
    f = img.func_of(va)
    if not f:
        sys.exit("0x%08x is not inside a .pdata function" % va)
    b, e = f
    off = img.va_to_off(b)
    code = img.data[off:off + (e - b)]
    out = []
    for i in range(0, len(code) - 3, 4):
        out.extend(img.cs.disasm(code[i:i + 4], b + i))
    return f, out


def main():
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    img = Image(sys.argv[1])
    iat = load_iat(sys.argv[1])
    cmd, arg = sys.argv[2], sys.argv[3]
    if cmd == "func":
        (b, e), insns = func_insns(img, int(arg, 0))
        print("function 0x%08x..0x%08x" % (b, e))
        for ins, note in annotate(img, iat, insns):
            print("  0x%08x  %s" % (ins.address, note))
    elif cmd == "strref":
        funcs = img.pdata()
        for b, e, _ in funcs:
            _, insns = func_insns(img, b)
            for ins, note in annotate(img, iat, insns):
                if note.startswith("str ") and arg.lower() in note.lower():
                    print("0x%08x func=0x%08x  %s" % (ins.address, b, note))
    elif cmd == "callers":
        target = int(arg, 0)
        for ins in img.text_insns():
            if ins.mnemonic == "jal" and int(ins.op_str, 0) == target:
                f = img.func_of(ins.address)
                print("0x%08x func=%s" % (ins.address, "0x%08x" % f[0] if f else "?"))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
