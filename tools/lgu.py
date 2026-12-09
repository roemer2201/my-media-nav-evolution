#!/usr/bin/env python3
"""lgu.py - read-only tool for MediaNav LGU update packages (LGU0 / ULC2).

Format (from MediaNavMods pc/lgutool/dir2lgu.cpp, verified against real files):
  0x000  4 bytes  magic "LGU0" or "ULC2"
  0x00c  u32      total file length
  0x018  u32      CRC32 of the stored payload (bytes 0x400..EOF as stored, i.e. AFTER XOR).
                  Verified on the 9.1.3 package. Note: MediaNavMods dir2lgu.cpp computes the CRC over
                  the ZIP before XOR, which does NOT match original LG packages.
  0x2a0  UTF-16   label, e.g. "*MEDIA-NAV2*"
  0x2dc  UTF-16   content/version string, e.g. "9.1.3"
  0x3f4  u32      creation time (time_t, low 32 bits)
  0x400  ...      ZIP archive, XORed with a 1024-byte table (index = payload offset & 0x3ff);
                  entries ZipCrypto-encrypted with a fixed password per magic (read at runtime
                  from MediaNavMods dir2lgu.cpp, not stored here).

Commands:
  info    <file.lgu>                 header fields and payload checks
  list    <file.lgu>                 ZIP entries (name, size, crc, sha256)
  extract <file.lgu> <empty dir>     extract all entries, verify CRC and write MANIFEST.sha256

Only reads the package. Run with: python3 -I lgu.py ...
The XOR tables are read from a MediaNavMods checkout (see README), they are not part of this repo.
Environment: MEDIANAV_WORKDIR (default /local/share/media-nav-evolution-mod) or MEDIANAV_XOR_HEADER.
"""
import argparse
import hashlib
import io
import json
import os
import re
import struct
import sys
import time
import zipfile
import zlib

# Working directory with thirdparty/, firmwares/, extracted/ (outside the git repo).
WORKDIR = os.environ.get("MEDIANAV_WORKDIR", "/local/share/media-nav-evolution-mod")
XOR_HEADER = os.environ.get("MEDIANAV_XOR_HEADER", os.path.join(
    WORKDIR, "thirdparty", "MediaNavMods", "pc", "lgutool", "lgu2dir", "xorArray.h"))
DIR2LGU_CPP = os.environ.get("MEDIANAV_DIR2LGU_CPP", os.path.join(
    WORKDIR, "thirdparty", "MediaNavMods", "pc", "lgutool", "dir2lgu", "dir2lgu.cpp"))
XOR_NAMES = {"LGU0": "xorArrLGU0", "ULC2": "xorArrULC2"}


def load_passwords(path=DIR2LGU_CPP):
    """Read the fixed ZIP passwords from MediaNavMods dir2lgu.cpp (not stored in this repo)."""
    text = open(path, encoding="latin-1").read()
    m = re.search(r'if\s*\(isULC2\s*==\s*1\)\s*password\s*=\s*"([^"]+)";\s*else\s*password\s*=\s*"([^"]+)";',
                  text)
    if not m:
        raise ValueError("could not find the package passwords in %s" % path)
    return {"ULC2": m.group(1).encode("latin-1"), "LGU0": m.group(2).encode("latin-1")}


def load_xor(name, path=XOR_HEADER):
    text = open(path, encoding="latin-1").read()
    body = re.search(name + r"\[\]\s*=\s*\{(.*?)\}", text, re.S).group(1)
    key = bytes(int(x, 16) for x in re.findall(r"0x([0-9a-fA-F]+)", body))
    if len(key) != 1024:
        raise ValueError("XOR table %s has %d bytes, expected 1024" % (name, len(key)))
    return key


def xor_payload(data, key):
    out = bytearray(data)
    for i, value in enumerate(key):
        out[i::1024] = out[i::1024].translate(bytes(x ^ value for x in range(256)))
    return bytes(out)


def utf16z(buf, off, maxlen=0x80):
    raw = buf[off:off + maxlen]
    end = 0
    while end + 1 < len(raw) and raw[end:end + 2] != b"\x00\x00":
        end += 2
    return raw[:end].decode("utf-16le", errors="replace")


def read_package(path):
    data = open(path, "rb").read()
    magic = data[:4].decode("ascii", errors="replace")
    if magic not in XOR_NAMES:
        raise ValueError("unknown magic %r" % magic)
    hdr = data[:1024]
    length, = struct.unpack_from("<I", hdr, 0x0c)
    crc_hdr, = struct.unpack_from("<I", hdr, 0x18)
    ctime, = struct.unpack_from("<I", hdr, 0x3f4)
    key = load_xor(XOR_NAMES[magic])
    payload = xor_payload(data[1024:], key)
    info = {
        "file": os.path.abspath(path), "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(), "magic": magic,
        "header_u32_0x04": struct.unpack_from("<I", hdr, 0x04)[0],
        "header_u32_0x08": struct.unpack_from("<I", hdr, 0x08)[0],
        "header_length": length, "length_matches": length == len(data),
        "header_crc32": "%08x" % crc_hdr,
        "stored_payload_crc32": "%08x" % (zlib.crc32(data[1024:]) & 0xffffffff),
        "zip_crc32_before_xor": "%08x" % (zlib.crc32(payload) & 0xffffffff),
        "label": utf16z(hdr, 0x2a0), "content": utf16z(hdr, 0x2dc),
        "ctime": ctime, "ctime_utc": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(ctime)),
        "header_sha256": hashlib.sha256(hdr).hexdigest(),
    }
    info["crc_matches"] = info["header_crc32"] == info["stored_payload_crc32"]
    return data, payload, info, load_passwords()[magic]


def safe_name(name):
    name = name.replace("\\", "/")
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts) or re.match(r"^[A-Za-z]:", name):
        raise ValueError("unsafe path in archive: %r" % name)
    return "/".join(parts)


def cmd_info(args):
    _, _, info, _ = read_package(args.lgu)
    print(json.dumps(info, indent=1))


def cmd_list(args):
    _, payload, info, pwd = read_package(args.lgu)
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        for e in z.infolist():
            if e.is_dir():
                continue
            blob = z.read(e, pwd=pwd)
            print("%10d %08x %s %s" % (e.file_size, e.CRC, hashlib.sha256(blob).hexdigest(), e.filename))


def cmd_extract(args):
    _, payload, info, pwd = read_package(args.lgu)
    out = os.path.abspath(args.outdir)
    if os.path.exists(out) and os.listdir(out):
        sys.exit("refusing: %s is not empty" % out)
    os.makedirs(out, exist_ok=True)
    manifest = []
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        for e in z.infolist():
            name = safe_name(e.filename)
            if e.is_dir() or not name:
                continue
            blob = z.read(e, pwd=pwd)  # zipfile verifies CRC at EOF
            target = os.path.join(out, name)
            if not os.path.abspath(target).startswith(out + os.sep):
                raise ValueError("path escapes output dir: %r" % name)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as f:
                f.write(blob)
            dt = time.mktime(e.date_time + (0, 0, -1))
            os.utime(target, (dt, dt))
            manifest.append((hashlib.sha256(blob).hexdigest(), e.file_size, name, e.filename))
    with open(os.path.join(out, "..", os.path.basename(out) + ".MANIFEST.sha256"), "w") as f:
        for h, size, name, orig in manifest:
            f.write("%s  %s\n" % (h, name))
    with open(os.path.join(out, "..", os.path.basename(out) + ".lguinfo.json"), "w") as f:
        json.dump(dict(info, entries=len(manifest),
                       zip_names=[m[3] for m in manifest]), f, indent=1)
    print("extracted %d files to %s" % (len(manifest), out))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, fn in (("info", cmd_info), ("list", cmd_list)):
        s = sub.add_parser(name)
        s.add_argument("lgu")
        s.set_defaults(fn=fn)
    s = sub.add_parser("extract")
    s.add_argument("lgu")
    s.add_argument("outdir")
    s.set_defaults(fn=cmd_extract)
    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
