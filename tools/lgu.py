#!/usr/bin/env python3
"""lgu.py - inspect and extract MediaNav LGU update packages (LGU0 / ULC2).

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
  extract <file.lgu> <empty dir>     verify paths and CRCs, then write files and sidecars

Only reads the package. Run with: python3 -I lgu.py ...
The XOR tables are read from a MediaNavMods checkout (see README), they are not part of this repo.
Environment: MEDIANAV_WORKDIR (default /local/share/media-nav-evolution-mod).
MEDIANAV_XOR_HEADER and MEDIANAV_DIR2LGU_CPP override the two reference files.
"""
import argparse
import hashlib
import io
import json
import os
import re
import struct
import sys
import tempfile
import time
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path

# Working directory with thirdparty/, firmwares/, extracted/ (outside the git repo).
WORKDIR = os.environ.get("MEDIANAV_WORKDIR", "/local/share/media-nav-evolution-mod")
XOR_HEADER = os.environ.get("MEDIANAV_XOR_HEADER", os.path.join(
    WORKDIR, "thirdparty", "MediaNavMods", "pc", "lgutool", "lgu2dir", "xorArray.h"))
DIR2LGU_CPP = os.environ.get("MEDIANAV_DIR2LGU_CPP", os.path.join(
    WORKDIR, "thirdparty", "MediaNavMods", "pc", "lgutool", "dir2lgu", "dir2lgu.cpp"))
XOR_NAMES = {"LGU0": "xorArrLGU0", "ULC2": "xorArrULC2"}
CONTENT_OFF = 0x2dc
CONTENT_LEN = 0x28  # bytes compared by UpgradeManager (19 UTF-16 chars + NUL)


def load_passwords(path=DIR2LGU_CPP):
    """Read the fixed ZIP passwords from MediaNavMods dir2lgu.cpp (not stored in this repo)."""
    text = Path(path).read_text(encoding="latin-1")
    m = re.search(r'if\s*\(isULC2\s*==\s*1\)\s*password\s*=\s*"([^"]+)";\s*else\s*password\s*=\s*"([^"]+)";',
                  text)
    if not m:
        raise ValueError(f"could not find the package passwords in {path}")
    return {"ULC2": m.group(1).encode("latin-1"), "LGU0": m.group(2).encode("latin-1")}


def load_xor(name, path=XOR_HEADER):
    text = Path(path).read_text(encoding="latin-1")
    match = re.search(name + r"\[\]\s*=\s*\{(.*?)\}", text, re.DOTALL)
    if not match:
        raise ValueError(f"missing table {name} in {path}")
    body = match.group(1)
    key = bytes(int(x, 16) for x in re.findall(r"0x([0-9a-fA-F]+)", body))
    if len(key) != 1024:
        raise ValueError(f"XOR table {name} has {len(key)} bytes, expected 1024")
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


def read_package(path, *, diagnostic=False):
    """Only info may inspect a package that fails the outer integrity checks."""
    return parse_package(Path(path).read_bytes(), os.path.abspath(path), diagnostic=diagnostic)


def parse_package(data, path="<memory>", *, diagnostic=False):
    """Use the same validation for disk inputs and the in-memory builder selftest."""
    if len(data) < 1024:
        raise ValueError(f"{path}: truncated LGU header ({len(data)} of 1024 bytes)")
    magic = data[:4].decode("ascii", errors="replace")
    if magic not in XOR_NAMES:
        raise ValueError(f"unknown magic {magic!r}")
    hdr = data[:1024]
    length, = struct.unpack_from("<I", hdr, 0x0c)
    crc_hdr, = struct.unpack_from("<I", hdr, 0x18)
    ctime, = struct.unpack_from("<I", hdr, 0x3f4)
    stored_crc = zlib.crc32(memoryview(data)[1024:]) & 0xffffffff
    if not diagnostic:
        if length != len(data):
            raise ValueError(f"{path}: length mismatch (header {length}, actual {len(data)})")
        if stored_crc != crc_hdr:
            raise ValueError(f"{path}: payload CRC32 mismatch (header {crc_hdr:08x}, actual {stored_crc:08x})")
    key = load_xor(XOR_NAMES[magic])
    payload = xor_payload(data[1024:], key)
    info = {
        "file": path, "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(), "magic": magic,
        "header_u32_0x04": struct.unpack_from("<I", hdr, 0x04)[0],
        "header_u32_0x08": struct.unpack_from("<I", hdr, 0x08)[0],
        "header_length": length, "length_matches": length == len(data),
        "header_crc32": f"{crc_hdr:08x}",
        "stored_payload_crc32": f"{stored_crc:08x}",
        "zip_crc32_before_xor": f"{zlib.crc32(payload) & 0xffffffff:08x}",
        "label": utf16z(hdr, 0x2a0, CONTENT_OFF - 0x2a0),
        "content": utf16z(hdr, CONTENT_OFF, CONTENT_LEN),
        "ctime": ctime, "ctime_utc": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(ctime)),
        "header_sha256": hashlib.sha256(hdr).hexdigest(),
    }
    info["crc_matches"] = info["header_crc32"] == info["stored_payload_crc32"]
    return data, payload, info, None if diagnostic else load_passwords()[magic]


def safe_name(name):
    """Accept relative ZIP paths with either separator, never absolute or ambiguous names."""
    name = name.replace("\\", "/")
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if (not parts or name.startswith("/") or re.search(r"[:\x00-\x1f\x7f]", name)
            or any(p.endswith((".", " ")) for p in parts)):
        raise ValueError(f"unsafe path in archive: {name!r}")
    return "/".join(parts)


def check_names(names):
    """Reject file aliases and file/directory conflicts before writing any output."""
    files, dirs = set(), set()
    for raw in names:
        name = safe_name(raw).casefold()
        parts = name.split("/")
        parents = {"/".join(parts[:i]) for i in range(1, len(parts))}
        is_dir = raw.endswith(("/", "\\"))
        if name in files or parents & files or (not is_dir and name in dirs):
            raise ValueError(f"duplicate or conflicting archive path: {raw!r}")
        dirs.update(parents)
        (dirs if is_dir else files).add(name)


@contextmanager
def new_output(path, *, binary=False):
    """Reserve an output exclusively and remove only our own file on failure."""
    options = {} if binary else {"encoding": "utf-8", "newline": "\n"}
    created = None
    try:
        with open(path, "xb" if binary else "x", **options) as stream:
            created = os.fstat(stream.fileno())
            yield stream
    except BaseException:
        if created is not None and os.path.lexists(path) and os.path.samestat(created, os.lstat(path)):
            os.unlink(path)
        raise


def cmd_info(args):
    _, _, info, _ = read_package(args.lgu, diagnostic=True)
    print(json.dumps(info, indent=1))
    if not (info["length_matches"] and info["crc_matches"]):
        sys.exit("LGU length or payload CRC32 mismatch")


def cmd_list(args):
    _, payload, _, pwd = read_package(args.lgu)
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        for e in z.infolist():
            if e.orig_filename.endswith(("/", "\\")):
                continue
            blob = z.read(e, pwd=pwd)
            print(f"{e.file_size:10d} {e.CRC:08x} {hashlib.sha256(blob).hexdigest()} {e.filename}")


def extract_files(z, pwd, staged, hashes):
    """Hash and verify one member at a time in a private staging directory."""
    names = []
    for e in z.infolist():
        if e.orig_filename.endswith(("/", "\\")):
            continue
        name = safe_name(e.orig_filename)
        target = staged / name
        target.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        # zipfile verifies the member CRC when the final chunk is read.
        with z.open(e, pwd=pwd) as src, target.open("xb") as dst:
            for chunk in iter(lambda: src.read(1024 * 1024), b""):
                dst.write(chunk)
                digest.update(chunk)
        dt = time.mktime(e.date_time + (0, 0, -1))
        os.utime(target, (dt, dt))
        hashes.write(f"{digest.hexdigest()}  {name}\n")
        names.append(e.filename)
    return names


def cmd_extract(args):
    _, payload, info, pwd = read_package(args.lgu)
    out = Path(os.path.abspath(args.outdir))
    if out.is_symlink() or (out.exists() and (not out.is_dir() or any(out.iterdir()))):
        raise ValueError(f"expected an empty directory, not a symlink or occupied path: {out}")
    out.parent.mkdir(parents=True, exist_ok=True)
    manifest = out.with_name(out.name + ".MANIFEST.sha256")
    metadata = out.with_name(out.name + ".lguinfo.json")
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        check_names(e.orig_filename for e in z.infolist())
        # A late member CRC error must not leave a partial extraction or stale sidecars.
        with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
            staged = Path(tmp) / "files"
            staged.mkdir()
            with new_output(manifest) as hashes, new_output(metadata) as details:
                names = extract_files(z, pwd, staged, hashes)
                json.dump(dict(info, entries=len(names), zip_names=names), details, indent=1)
                hashes.close()
                details.close()
                if out.exists():
                    # Preserve the permissions and identity of an existing empty directory.
                    if out.is_symlink() or any(out.iterdir()):
                        raise ValueError(f"output directory changed during extraction: {out}")
                    for child in staged.iterdir():
                        child.rename(out / child.name)
                else:
                    staged.rename(out)
    print(f"extracted {len(names)} files to {out}")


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
    try:
        args.fn(args)
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, zlib.error) as exc:
        p.exit(1, f"error: {exc}\n")


if __name__ == "__main__":
    main()
