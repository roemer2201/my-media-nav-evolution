#!/usr/bin/env python3
"""lgu_build.py - offline writer and round-trip checks for ULC2/LGU0 packages.

Commands:
  roundtrip <orig.lgu> [--crypto PATTERN ...]
      1. Parse the original payload ZIP at byte level (local headers, data, central directory).
      2. Re-serialize it with this module's ZIP writer and compare with the original payload.
      3. Re-wrap it (XOR + header) and compare with the original file (SHA-256).
      4. For every entry whose name contains one of the PATTERNs: decrypt with this module's
         ZipCrypto, inflate, compare with the stored CRC and with Python's zipfile result,
         then re-encrypt with the recovered 12-byte encryption header and compare the
         ciphertext with the original bytes.
  selftest <orig.lgu> PATTERN [...]
      Build a NEW package in memory from the matching entries of the original (fresh deflate,
      fresh random encryption headers, content string "9.1.3.TEST"), then read it back with
      lgu.parse_package and Python's zipfile (independent ZipCrypto implementation) and compare
      every file with the original. Nothing is written to disk.

  build <base.lgu> <out/upgrade.lgu> --content S --ctime T [--member ZIPNAME=FILE ...] [--keep ZIPNAME ...]
      Write a package that contains only the given members, in the member order of the base
      package, with the base header and per-member metadata. Encryption headers are derived
      from the content, so the same inputs give the same file. The result is re-read from
      disk and verified before writing its .MANIFEST.txt. For 9.1.3, keep the
      original firmware.hex. X01 and X02 must match the documented B-min inputs.

Run with python3 -I. Uses lgu.py for the XOR tables and passwords (from a MediaNavMods checkout).
"""
import argparse
import hashlib
import io
import os
import struct
import sys
import zipfile
import zlib
from pathlib import Path

# python3 -I drops the script directory from sys.path; add our own tools directory explicitly.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lgu
from lgu import CONTENT_LEN, CONTENT_OFF
from patch_blue import ORIG_SHA256

LOCAL_SIG = b"PK\x03\x04"
CENTRAL_SIG = b"PK\x01\x02"
EOCD_SIG = b"PK\x05\x06"

# Member identities from docs/packages-x01-x02.md. The rollback deliberately
# restores the old version file even though its package version is higher.
FIRMWARE = "upgrade/firmware.hex"
BLUE = "upgrade/Storage Card/System/Blue.exe"
VERSION = "upgrade/Storage Card/System/Version_Info.txt"
FIRMWARE_SHA256 = "aedc5e71b9e6e156f92fa6b1939f8f402eb609a1201e229457bbfe4d943a0940"
B_MIN = {
    "9.1.3.X01": ("2f294959ce4b7360fcf5828b646c81b4d9d6642da3381c14b07936cce68f1ac2", b"9.1.3.X01"),
    "9.1.3.X02": (ORIG_SHA256, b"9.1.3"),
}


def _crc_byte(crc, b):
    # one step of the reflected CRC-32 used by ZipCrypto (no pre/post inversion)
    c = crc ^ b
    for _ in range(8):
        c = (c >> 1) ^ 0xedb88320 if c & 1 else c >> 1
    return c


_TAB = [_crc_byte(0, i) for i in range(256)]


class ZipCrypto:
    """Traditional PKWARE stream cipher (APPNOTE 6.1)."""

    def __init__(self, password):
        self.k0, self.k1, self.k2 = 0x12345678, 0x23456789, 0x34567890
        for b in password:
            self._update(b)

    def _update(self, b):
        self.k0 = (self.k0 >> 8) ^ _TAB[(self.k0 ^ b) & 0xff]
        self.k1 = (self.k1 + (self.k0 & 0xff)) & 0xffffffff
        self.k1 = (self.k1 * 134775813 + 1) & 0xffffffff
        self.k2 = (self.k2 >> 8) ^ _TAB[(self.k2 ^ (self.k1 >> 24)) & 0xff]

    def _stream(self):
        t = (self.k2 | 2) & 0xffff
        return ((t * (t ^ 1)) >> 8) & 0xff

    def decrypt(self, data):
        out = bytearray(len(data))
        for i, c in enumerate(data):
            p = c ^ self._stream()
            self._update(p)
            out[i] = p
        return bytes(out)

    def encrypt(self, data):
        out = bytearray(len(data))
        for i, p in enumerate(data):
            out[i] = p ^ self._stream()
            self._update(p)
        return bytes(out)


# ---------------------------------------------------------------- ZIP parse / write

LOCAL_FMT = "<4sHHHHHIIIHH"      # 30 bytes
CENTRAL_FMT = "<4sHHHHHHIIIHHHHHII"  # 46 bytes
EOCD_FMT = "<4sHHHHIIH"          # 22 bytes


def parse_zip(payload):
    """Return (entries, eocd) with every raw field, in central-directory order."""
    eocd_off = payload.rfind(EOCD_SIG)
    if eocd_off < 0 or eocd_off + 22 > len(payload):
        raise ValueError("missing or truncated ZIP end record")
    _, disk, cd_disk, n_disk, n_total, cd_size, cd_off, clen = struct.unpack_from(EOCD_FMT, payload, eocd_off)
    if disk or cd_disk or n_disk != n_total:
        raise ValueError("multi-disk ZIP archives are not supported")
    if cd_off + cd_size != eocd_off or eocd_off + 22 + clen != len(payload):
        raise ValueError("inconsistent ZIP directory or comment length")
    eocd = {"disk": disk, "cd_disk": cd_disk, "n_disk": n_disk, "n_total": n_total,
            "comment": payload[eocd_off + 22:eocd_off + 22 + clen]}
    entries = []
    pos = cd_off
    for _ in range(n_total):
        f = struct.unpack_from(CENTRAL_FMT, payload, pos)
        if f[0] != CENTRAL_SIG or f[13] != 0:
            raise ValueError(f"bad central header at {pos}")
        nlen, xlen, clen2 = f[10], f[11], f[12]
        name = payload[pos + 46:pos + 46 + nlen]
        cextra = payload[pos + 46 + nlen:pos + 46 + nlen + xlen]
        ccomment = payload[pos + 46 + nlen + xlen:pos + 46 + nlen + xlen + clen2]
        e = {"made_by": f[1], "need": f[2], "flags": f[3], "method": f[4], "time": f[5], "date": f[6],
             "crc": f[7], "csize": f[8], "usize": f[9], "disk": f[13], "iattr": f[14], "eattr": f[15],
             "offset": f[16], "name": name, "cextra": cextra, "ccomment": ccomment}
        lf = struct.unpack_from(LOCAL_FMT, payload, e["offset"])
        if lf[0] != LOCAL_SIG:
            raise ValueError(f"bad local header for {name!r}")
        lnlen, lxlen = lf[9], lf[10]
        e["local"] = {"need": lf[1], "flags": lf[2], "method": lf[3], "time": lf[4], "date": lf[5],
                      "crc": lf[6], "csize": lf[7], "usize": lf[8],
                      "name": payload[e["offset"] + 30:e["offset"] + 30 + lnlen],
                      "extra": payload[e["offset"] + 30 + lnlen:e["offset"] + 30 + lnlen + lxlen]}
        dstart = e["offset"] + 30 + lnlen + lxlen
        if dstart + e["csize"] > cd_off:
            raise ValueError(f"ZIP data extends past the local entries for {name!r}")
        if e["flags"] & 0x08:
            raise ValueError("data descriptors are not supported")
        if any(e[key] != e["local"][key] for key in ("name", "flags", "method", "crc", "csize", "usize")):
            raise ValueError(f"ZIP local and central headers disagree for {name!r}")
        e["filename"] = name.decode("utf-8" if e["flags"] & 0x800 else "cp437")
        e["data"] = payload[dstart:dstart + e["csize"]]
        entries.append(e)
        pos += 46 + nlen + xlen + clen2
    if pos != eocd_off:
        raise ValueError("ZIP entry count does not match directory size")
    lgu.check_names(e["filename"] for e in entries)
    return entries, eocd


def write_zip(entries, eocd=None):
    """Serialize entries (as returned by parse_zip, or built by new_entry) into ZIP bytes."""
    out = io.BytesIO()
    offsets = []
    for e in entries:
        lo = e["local"]
        offsets.append(out.tell())
        out.write(struct.pack(LOCAL_FMT, LOCAL_SIG, lo["need"], lo["flags"], lo["method"], lo["time"],
                              lo["date"], lo["crc"], lo["csize"], lo["usize"], len(lo["name"]),
                              len(lo["extra"])))
        out.write(lo["name"])
        out.write(lo["extra"])
        out.write(e["data"])
    cd_off = out.tell()
    for e, off in zip(entries, offsets):
        out.write(struct.pack(CENTRAL_FMT, CENTRAL_SIG, e["made_by"], e["need"], e["flags"], e["method"],
                              e["time"], e["date"], e["crc"], e["csize"], e["usize"], len(e["name"]),
                              len(e["cextra"]), len(e["ccomment"]), e["disk"], e["iattr"], e["eattr"], off))
        out.write(e["name"])
        out.write(e["cextra"])
        out.write(e["ccomment"])
    cd_size = out.tell() - cd_off
    eocd = eocd or {"disk": 0, "cd_disk": 0, "comment": b""}
    n = len(entries)
    out.write(struct.pack(EOCD_FMT, EOCD_SIG, eocd["disk"], eocd["cd_disk"], n, n, cd_size, cd_off,
                          len(eocd["comment"])))
    out.write(eocd["comment"])
    return out.getvalue()


def new_entry(template, plain, password, rnd=os.urandom):
    """Build an encrypted, deflated (or stored, like the template) entry that keeps the template's
    name, timestamps, attributes and extra fields, with new content `plain`."""
    if not template["flags"] & 1:
        raise ValueError(f"expected an encrypted ZIP template for {template['name']!r}")
    crc = zlib.crc32(plain) & 0xffffffff
    if template["method"] == 8:
        co = zlib.compressobj(9, zlib.DEFLATED, -15)
        comp = co.compress(plain) + co.flush()
    elif template["method"] == 0:
        comp = plain
    else:
        raise ValueError(f"unsupported method {template['method']}")
    if template["flags"] & 0x8:
        raise ValueError("data descriptors are not supported")
    # 12-byte encryption header; last byte = high byte of the CRC (no data descriptor)
    header = rnd(11) + bytes([crc >> 24])
    zc = ZipCrypto(password)
    data = zc.encrypt(header + comp)
    e = dict(template)
    e.update(crc=crc, csize=len(data), usize=len(plain), data=data)
    e["local"] = dict(template["local"], crc=crc, csize=len(data), usize=len(plain))
    return e


def wrap(zipbytes, header, magic, content=None, ctime=None):
    """XOR the ZIP and prepend a header derived from `header` (1024 bytes of an original package)."""
    key = lgu.load_xor(lgu.XOR_NAMES[magic])
    body = lgu.xor_payload(zipbytes, key)
    h = bytearray(header)
    struct.pack_into("<I", h, 0x0c, len(body) + 1024)
    struct.pack_into("<I", h, 0x18, zlib.crc32(body) & 0xffffffff)  # CRC after XOR, as in LG packages
    if content is not None:
        raw = content.encode("utf-16le")
        if (len(raw) + 2 > CONTENT_LEN or not content.isascii() or not content.isprintable()
                or not content.strip()):
            raise ValueError(f"expected 1..19 printable ASCII characters for content, got {content!r}")
        h[CONTENT_OFF:CONTENT_OFF + CONTENT_LEN] = raw + b"\x00" * (CONTENT_LEN - len(raw))
    if ctime is not None:
        if not 0 <= ctime <= 0xffffffff:
            raise ValueError("ctime must fit an unsigned 32-bit field")
        struct.pack_into("<I", h, 0x3f4, ctime)
    return bytes(h) + body


# ---------------------------------------------------------------- commands

def select_entries(entries, patterns):
    """Every requested check must run, including when just one pattern was mistyped."""
    picked = []
    missing = set(patterns)
    for e in entries:
        if e["filename"].endswith(("/", "\\")):
            continue
        matches = [p for p in patterns if p in e["filename"]]
        if matches:
            missing.difference_update(matches)
            picked.append(e)
    if missing or not picked:
        raise ValueError(f"no matching ZIP files for {sorted(missing)!r}")
    return picked


def verify_header(base, back, info, content, ctime):
    """Length and CRC have been checked by lgu. Check the rest, including reserved bytes."""
    unchanged = ((0, 0x0c), (0x10, 0x18), (0x1c, CONTENT_OFF),
                 (CONTENT_OFF + CONTENT_LEN, 0x3f4), (0x3f8, 1024))
    if (info["content"] != content or info["ctime"] != ctime
            or any(base[a:b] != back[a:b] for a, b in unchanged)):
        raise ValueError("package header verification failed")


def cmd_roundtrip(a):
    data, payload, info, pwd = lgu.read_package(a.lgu)
    entries, eocd = parse_zip(payload)
    rebuilt = write_zip(entries, eocd)
    print(f"entries: {len(entries)}")
    print(f"zip rebuild identical: {rebuilt == payload}")
    full = wrap(rebuilt, data[:1024], info["magic"])
    print(f"package rebuild sha256: {hashlib.sha256(full).hexdigest()}")
    print(f"original package sha256: {info['sha256']}")
    print(f"package rebuild identical: {full == data}")
    ok = rebuilt == payload and full == data
    if a.crypto:
        with zipfile.ZipFile(io.BytesIO(payload)) as z:
            ok = check_members(z, select_entries(entries, a.crypto), pwd) and ok
    print("RESULT:", "OK" if ok else "FAILED")
    return 0 if ok else 1


def check_members(z, entries, pwd):
    """Check the selected entries against the standard ZIP reader."""
    ok = True
    n = 0
    checkbytes = {"crc": 0, "time": 0}
    for e in entries:
        name = e["filename"]
        if not e["flags"] & 1 or len(e["data"]) < 12:
            raise ValueError(f"expected an encrypted ZIP entry for {name!r}")
        plain = ZipCrypto(pwd).decrypt(e["data"])
        hdr, comp = plain[:12], plain[12:]
        if hdr[11] == e["crc"] >> 24:
            checkbytes["crc"] += 1
        if hdr[11] == e["time"] >> 8:
            checkbytes["time"] += 1
        content = zlib.decompress(comp, -15) if e["method"] == 8 else comp
        good = (zlib.crc32(content) & 0xffffffff) == e["crc"] and content == z.read(name, pwd=pwd)
        again = ZipCrypto(pwd).encrypt(plain)
        good = good and again == e["data"]
        if not good:
            print(f"MISMATCH {name}")
            ok = False
        n += 1
    print(f"crypto round-trip: {n} entries checked, check byte = CRC high byte in {checkbytes['crc']}, "
          f"= time high byte in {checkbytes['time']}")
    return ok


def cmd_selftest(a):
    data, payload, info, pwd = lgu.read_package(a.lgu)
    entries, _ = parse_zip(payload)
    picked = select_entries(entries, a.patterns)
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        built = [new_entry(e, z.read(e["filename"], pwd=pwd), pwd) for e in picked]
        pkg = wrap(write_zip(built), data[:1024], info["magic"], content="9.1.3.TEST", ctime=0)
        back, body, binfo, _ = lgu.parse_package(pkg)
        verify_header(data, back, binfo, "9.1.3.TEST", 0)
        with zipfile.ZipFile(io.BytesIO(body)) as rz:
            ok = rz.namelist() == [e["filename"] for e in picked]
            for name in rz.namelist():
                if rz.read(name, pwd=pwd) != z.read(name, pwd=pwd):
                    print(f"MISMATCH {name}")
                    ok = False
    print(f"selftest: {len(picked)} entries, package {len(pkg)} bytes, header and contents",
          "OK" if ok else "FAILED")
    return 0 if ok else 1


def build_inputs(a, entries, payload, pwd):
    """Resolve each selection once. A --keep must never silently replace a --member."""
    sources = {}
    for spec in a.member:
        name, sep, path = spec.partition("=")
        if not sep or not name or not path:
            raise ValueError(f"expected --member ZIPNAME=LOCALFILE, got {spec!r}")
        if name in sources:
            raise ValueError(f"duplicate selection: {name!r}")
        sources[name] = Path(path)
    for name in a.keep:
        if name in sources:
            raise ValueError(f"duplicate selection: {name!r}")
        sources[name] = None
    if not sources:
        raise ValueError("select at least one file with --keep or --member")
    files = {e["filename"] for e in entries if not e["filename"].endswith(("/", "\\"))}
    missing = sources.keys() - files
    if missing:
        raise ValueError(f"no file template in base package for {sorted(missing)!r}")
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        return {name: z.read(name, pwd=pwd) if path is None else path.read_bytes()
                for name, path in sources.items()}


def check_913(info, content, keep, want):
    """Guard the unconditional MICOM path and the two documented B-min builds."""
    if not any(v == "9.1.3" or v.startswith("9.1.3.") for v in (info["content"], content)):
        return
    if (info["magic"], info["header_u32_0x04"], info["header_u32_0x08"],
            info["label"], info["content"]) != ("ULC2", 7, 1024, "*MEDIA-NAV2*", "9.1.3"):
        raise ValueError("expected a 9.1.3 ULC2 base header")
    if FIRMWARE not in keep or hashlib.sha256(want[FIRMWARE]).hexdigest() != FIRMWARE_SHA256:
        raise ValueError(f"9.1.3 requires --keep {FIRMWARE} with the documented original hash")
    if content in B_MIN:
        blue_hash, version = B_MIN[content]
        if set(want) != {FIRMWARE, BLUE, VERSION}:
            raise ValueError(f"{content} requires exactly firmware.hex, Blue.exe and Version_Info.txt")
        if hashlib.sha256(want[BLUE]).hexdigest() != blue_hash or want[VERSION] != version:
            raise ValueError(f"Blue.exe or Version_Info.txt does not match {content}")


def verify_build(a, data, pkg, expect):
    """Read back disk bytes, header, member order and contents before reporting success."""
    back, payload, info, pwd = lgu.read_package(a.out)
    if back != pkg:
        raise ValueError(f"package differs after writing {a.out}")
    verify_header(data, back, info, a.content, a.ctime)
    lines = [f"package  {info['sha256']}  {len(back)} bytes  {a.out}",
             f"content  {a.content}  (header 0x2dc)",
             f"ctime    {a.ctime}"]
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        if z.namelist() != [n for n, _ in expect]:
            raise ValueError("package member names or order differ")
        for name, plain in expect:
            got = z.read(name, pwd=pwd)
            if got != plain:
                raise ValueError(f"package member differs: {name!r}")
            lines.append(f"member   {hashlib.sha256(got).hexdigest()}  {len(got):9d}  {name}")
    lines.append("verify   OK")
    return "\n".join(lines)


def cmd_build(a):
    if os.path.basename(a.out) != "upgrade.lgu":
        raise ValueError(r"output file must be named upgrade.lgu (the updater only looks for \MD\upgrade.lgu)")
    manifest = a.out + ".MANIFEST.txt"
    for path in (a.out, manifest):
        if os.path.lexists(path):
            raise ValueError(f"refusing: {path} exists")
    data, payload, info, pwd = lgu.read_package(a.base)
    entries, _ = parse_zip(payload)
    want = build_inputs(a, entries, payload, pwd)
    check_913(info, a.content, a.keep, want)
    built, expect = [], []
    for e in entries:  # keep the member order of the original package
        name = e["filename"]
        if name in want:
            plain = want[name]
            # deterministic encryption header, so that a rebuild gives the same file
            seed = hashlib.sha256(b"lgu_build\0" + e["name"] + b"\0" + plain).digest()
            built.append(new_entry(e, plain, pwd, rnd=lambda n, s=seed: s[:n]))
            expect.append((name, plain))
    pkg = wrap(write_zip(built), data[:1024], info["magic"], content=a.content, ctime=a.ctime)
    # Exclusive creation protects existing outputs. A failed check or manifest
    # write removes our package so that a partial build cannot be mistaken for a good one.
    with lgu.new_output(a.out, binary=True) as f:
        f.write(pkg)
        f.close()
        report = verify_build(a, data, pkg, expect)
        with lgu.new_output(manifest) as output:
            output.write(report + "\n")
    print(report)
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("build")
    s.add_argument("base", help="original package used as template (header, member metadata)")
    s.add_argument("out", help="output path, must be named upgrade.lgu and must not exist")
    s.add_argument("--content", required=True, help="version string for header 0x2dc")
    s.add_argument("--ctime", type=int, required=True, help="header time (time_t)")
    s.add_argument("--member", action="append", default=[], help="ZIPNAME=LOCALFILE (new content)")
    s.add_argument("--keep", action="append", default=[], help="ZIPNAME taken unchanged from base")
    s.set_defaults(fn=cmd_build)
    s = sub.add_parser("roundtrip")
    s.add_argument("lgu")
    s.add_argument("--crypto", nargs="+", default=[], help="one or more required filename patterns")
    s.set_defaults(fn=cmd_roundtrip)
    s = sub.add_parser("selftest")
    s.add_argument("lgu")
    s.add_argument("patterns", nargs="+")
    s.set_defaults(fn=cmd_selftest)
    a = p.parse_args()
    try:
        sys.exit(a.fn(a))
    except (OSError, ValueError, RuntimeError, struct.error, zipfile.BadZipFile, zlib.error) as exc:
        p.exit(1, f"error: {exc}\n")


if __name__ == "__main__":
    main()
