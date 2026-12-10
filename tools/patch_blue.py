#!/usr/bin/env python3
"""patch_blue.py - change the A2DP start threshold in Blue.exe 9.1.3 (offline, one byte).

Usage: python3 -I patch_blue.py <original Blue.exe> <output file> <threshold>

Checks before writing:
  - input SHA-256 is the known Blue.exe 9.1.3 (533bc46c...)
  - instruction at file offset 0x1670c is `sltiu t2, t1, 0xb` (bytes 0b 00 2a 2d) and this
    4-byte pattern occurs exactly once
  - threshold is 1..10 (fewer buffers than the original 11; 0 would never start playback)
  - output file does not exist yet
Checks after writing (re-read from disk):
  - exactly one byte differs from the input, at 0x1670c, with the requested value
Prints the SHA-256 of the result. See docs/analysis-913-phase2.md for the analysis.
"""
import hashlib
import os
import sys

ORIG_SHA256 = "533bc46cd301437b88fc3beda9cc71b2bb95319ff21356e77af58e56500d4164"
OFFSET = 0x1670c
PREIMAGE = bytes.fromhex("0b002a2d")


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    src, dst, value = sys.argv[1], sys.argv[2], int(sys.argv[3], 0)
    if not 1 <= value <= 10:
        sys.exit("threshold must be 1..10")
    data = open(src, "rb").read()
    if hashlib.sha256(data).hexdigest() != ORIG_SHA256:
        sys.exit("input is not the original Blue.exe 9.1.3")
    if data[OFFSET:OFFSET + 4] != PREIMAGE or data.count(PREIMAGE) != 1:
        sys.exit("byte preimage at 0x%x not found or not unique" % OFFSET)
    if os.path.exists(dst):
        sys.exit("refusing: %s exists" % dst)
    out = bytearray(data)
    out[OFFSET] = value
    with open(dst, "xb") as f:
        f.write(out)
    back = open(dst, "rb").read()
    diff = [i for i in range(len(data)) if data[i] != back[i]] if len(back) == len(data) else None
    if diff != [OFFSET] or back[OFFSET] != value:
        sys.exit("VERIFY FAILED: %r" % diff)
    print("patched 0x%x: 0x%02x -> 0x%02x, 1 byte differs" % (OFFSET, data[OFFSET], value))
    print("sha256 %s  %s" % (hashlib.sha256(back).hexdigest(), dst))


if __name__ == "__main__":
    main()
