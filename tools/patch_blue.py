#!/usr/bin/env python3
"""patch_blue.py - change the A2DP start threshold in Blue.exe 9.1.3 (offline, one byte).

Usage: python3 -I patch_blue.py <original Blue.exe> <output file> <threshold>

Checks before writing:
  - input SHA-256 is the known Blue.exe 9.1.3 (533bc46c...)
  - instruction at file offset 0x1670c is `sltiu t2, t1, 0xb` (bytes 0b 00 2a 2d) and this
    4-byte pattern occurs exactly once
  - threshold is 1..10 (keep at least one buffer, below the original 11)
  - output file does not exist yet
Checks after writing (re-read from disk):
  - exactly one byte differs from the input, at 0x1670c, with the requested value
Remove a failed output or print its SHA-256 on success. See docs/analysis-913-phase2.md.
"""
import argparse
import hashlib
from pathlib import Path

ORIG_SHA256 = "533bc46cd301437b88fc3beda9cc71b2bb95319ff21356e77af58e56500d4164"
OFFSET = 0x1670c
PREIMAGE = bytes.fromhex("0b002a2d")


def patch(src, dst, value):
    """Validate the original before exclusively creating and checking the output."""
    if not 1 <= value <= 10:
        raise ValueError("threshold must be 1..10")
    data = src.read_bytes()
    if hashlib.sha256(data).hexdigest() != ORIG_SHA256:
        raise ValueError("input is not the original Blue.exe 9.1.3")
    if data[OFFSET:OFFSET + 4] != PREIMAGE or data.count(PREIMAGE) != 1:
        raise ValueError(f"byte preimage at 0x{OFFSET:x} not found or not unique")
    out = bytearray(data)
    out[OFFSET] = value
    # Start cleanup only after exclusive creation, never on a pre-existing path.
    stream = dst.open("xb")
    try:
        with stream:
            stream.write(out)
        back = dst.read_bytes()
        if (len(back) != len(data) or back[OFFSET] != value or back[:OFFSET] != data[:OFFSET]
                or back[OFFSET + 1:] != data[OFFSET + 1:]):
            raise ValueError(f"verification failed: {dst}")
    except BaseException:
        dst.unlink()
        raise
    print(f"patched 0x{OFFSET:x}: 0x{data[OFFSET]:02x} -> 0x{value:02x}, 1 byte differs")
    print(f"sha256 {hashlib.sha256(back).hexdigest()}  {dst}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("src", type=Path, help="original Blue.exe 9.1.3")
    parser.add_argument("dst", type=Path, help="new output file")
    parser.add_argument("threshold", type=lambda s: int(s, 0), help="start threshold in buffers (1..10)")
    args = parser.parse_args()
    try:
        patch(args.src, args.dst, args.threshold)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"error: {exc}\n")


if __name__ == "__main__":
    main()
