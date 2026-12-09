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
      lgu.read_package and Python's zipfile (independent ZipCrypto implementation) and compare
      every file with the original. Nothing is written to disk.

  build <base.lgu> <out/upgrade.lgu> --content S --ctime T [--member ZIPNAME=FILE ...] [--keep ZIPNAME ...]
      Write a package that contains only the given members, in the member order of the base
      package, with the base header and per-member metadata. Encryption headers are derived
      from the content, so the same inputs give the same file. The result is re-read from
      disk and verified; a MANIFEST.txt with all hashes is written next to it.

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

# python3 -I drops the script directory from sys.path; add our own tools directory explicitly.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lgu  # noqa: E402

LOCAL_SIG = b"PK\x03\x04"
CENTRAL_SIG = b"PK\x01\x02"
EOCD_SIG = b"PK\x05\x06"
CONTENT_OFF = 0x2dc
CONTENT_LEN = 0x28  # bytes compared by UpgradeManager (19 UTF-16 chars + NUL)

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
    sig, disk, cd_disk, n_disk, n_total, cd_size, cd_off, clen = struct.unpack_from(EOCD_FMT, payload, eocd_off)
    eocd = {"disk": disk, "cd_disk": cd_disk, "n_disk": n_disk, "n_total": n_total,
            "comment": payload[eocd_off + 22:eocd_off + 22 + clen]}
    entries = []
    pos = cd_off
    for _ in range(n_total):
        f = struct.unpack_from(CENTRAL_FMT, payload, pos)
        if f[0] != CENTRAL_SIG:
            raise ValueError("bad central header at %d" % pos)
        nlen, xlen, clen2 = f[10], f[11], f[12]
        name = payload[pos + 46:pos + 46 + nlen]
        cextra = payload[pos + 46 + nlen:pos + 46 + nlen + xlen]
        ccomment = payload[pos + 46 + nlen + xlen:pos + 46 + nlen + xlen + clen2]
        e = {"made_by": f[1], "need": f[2], "flags": f[3], "method": f[4], "time": f[5], "date": f[6],
             "crc": f[7], "csize": f[8], "usize": f[9], "disk": f[13], "iattr": f[14], "eattr": f[15],
             "offset": f[16], "name": name, "cextra": cextra, "ccomment": ccomment}
        lf = struct.unpack_from(LOCAL_FMT, payload, e["offset"])
        if lf[0] != LOCAL_SIG:
            raise ValueError("bad local header for %r" % name)
        lnlen, lxlen = lf[9], lf[10]
        e["local"] = {"need": lf[1], "flags": lf[2], "method": lf[3], "time": lf[4], "date": lf[5],
                      "crc": lf[6], "csize": lf[7], "usize": lf[8],
                      "name": payload[e["offset"] + 30:e["offset"] + 30 + lnlen],
                      "extra": payload[e["offset"] + 30 + lnlen:e["offset"] + 30 + lnlen + lxlen]}
        dstart = e["offset"] + 30 + lnlen + lxlen
        e["data"] = payload[dstart:dstart + e["csize"]]
        entries.append(e)
        pos += 46 + nlen + xlen + clen2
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
    crc = zlib.crc32(plain) & 0xffffffff
    if template["method"] == 8:
        co = zlib.compressobj(9, zlib.DEFLATED, -15)
        comp = co.compress(plain) + co.flush()
    elif template["method"] == 0:
        comp = plain
    else:
        raise ValueError("unsupported method %d" % template["method"])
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
        if len(raw) + 2 > CONTENT_LEN or not content.isascii():
            raise ValueError("content string too long or not ASCII: %r" % content)
        h[CONTENT_OFF:CONTENT_OFF + CONTENT_LEN] = raw + b"\x00" * (CONTENT_LEN - len(raw))
    if ctime is not None:
        struct.pack_into("<I", h, 0x3f4, ctime)
    return bytes(h) + body


# ---------------------------------------------------------------- commands

def cmd_roundtrip(a):
    data, payload, info, pwd = lgu.read_package(a.lgu)
    entries, eocd = parse_zip(payload)
    rebuilt = write_zip(entries, eocd)
    print("entries: %d" % len(entries))
    print("zip rebuild identical: %s" % (rebuilt == payload))
    full = wrap(rebuilt, data[:1024], info["magic"])
    print("package rebuild sha256: %s" % hashlib.sha256(full).hexdigest())
    print("original package sha256: %s" % info["sha256"])
    print("package rebuild identical: %s" % (full == data))
    ok = rebuilt == payload and full == data
    if a.crypto:
        z = zipfile.ZipFile(io.BytesIO(payload))
        n = 0
        checkbytes = {"crc": 0, "time": 0}
        for e in entries:
            name = e["name"].decode("cp437")
            if not any(p in name for p in a.crypto):
                continue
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
                print("MISMATCH %s" % name)
                ok = False
            n += 1
        print("crypto round-trip: %d entries checked, check byte = CRC high byte in %d, = time high byte in %d"
              % (n, checkbytes["crc"], checkbytes["time"]))
    print("RESULT: %s" % ("OK" if ok else "FAILED"))
    return 0 if ok else 1


def cmd_selftest(a):
    data, payload, info, pwd = lgu.read_package(a.lgu)
    entries, _ = parse_zip(payload)
    z = zipfile.ZipFile(io.BytesIO(payload))
    picked = [e for e in entries if any(p in e["name"].decode("cp437") for p in a.patterns)]
    built = []
    for e in picked:
        plain = z.read(e["name"].decode("cp437"), pwd=pwd)
        built.append(new_entry(e, plain, pwd))
    pkg = wrap(write_zip(built), data[:1024], info["magic"], content="9.1.3.TEST", ctime=0)
    # read back through the normal reader, from a memory copy
    tmp = io.BytesIO(pkg)
    hdr = pkg[:1024]
    body = lgu.xor_payload(pkg[1024:], lgu.load_xor(lgu.XOR_NAMES[info["magic"]]))
    ok = struct.unpack_from("<I", hdr, 0x0c)[0] == len(pkg)
    ok = ok and struct.unpack_from("<I", hdr, 0x18)[0] == zlib.crc32(pkg[1024:]) & 0xffffffff
    ok = ok and lgu.utf16z(hdr, CONTENT_OFF) == "9.1.3.TEST" and lgu.utf16z(hdr, 0x2a0) == info["label"]
    ok = ok and hdr[:0x0c] == data[:0x0c] and hdr[0x1c:CONTENT_OFF] == data[0x1c:CONTENT_OFF]
    rz = zipfile.ZipFile(io.BytesIO(body))
    names = [i.filename for i in rz.infolist()]
    ok = ok and names == [e["name"].decode("cp437") for e in picked]
    for e in picked:
        name = e["name"].decode("cp437")
        if rz.read(name, pwd=pwd) != z.read(name, pwd=pwd):
            print("MISMATCH %s" % name)
            ok = False
    del tmp
    print("selftest: %d entries, package %d bytes, header and contents %s"
          % (len(picked), len(pkg), "OK" if ok else "FAILED"))
    return 0 if ok else 1


def cmd_build(a):
    data, payload, info, pwd = lgu.read_package(a.base)
    if os.path.exists(a.out) or os.path.exists(a.out + ".MANIFEST.txt"):
        sys.exit("refusing: %s exists" % a.out)
    if os.path.basename(a.out) != "upgrade.lgu":
        sys.exit("output file must be named upgrade.lgu (the updater only looks for \\MD\\upgrade.lgu)")
    entries, _ = parse_zip(payload)
    z = zipfile.ZipFile(io.BytesIO(payload))
    want = {}
    for spec in a.member:
        name, path = spec.split("=", 1)
        want[name] = open(path, "rb").read()
    for name in a.keep:
        want[name] = z.read(name, pwd=pwd)
    by_name = {e["name"].decode("cp437"): e for e in entries}
    missing = [n for n in want if n not in by_name]
    if missing:
        sys.exit("not in base package (no template): %r" % missing)
    built, expect = [], []
    for e in entries:  # keep the member order of the original package
        name = e["name"].decode("cp437")
        if name in want:
            plain = want[name]
            # deterministic encryption header, so that a rebuild gives the same file
            seed = hashlib.sha256(b"lgu_build\0" + e["name"] + b"\0" + plain).digest()
            built.append(new_entry(e, plain, pwd, rnd=lambda n, s=seed: s[:n]))
            expect.append((name, plain))
    pkg = wrap(write_zip(built), data[:1024], info["magic"], content=a.content, ctime=a.ctime)
    with open(a.out, "xb") as f:
        f.write(pkg)
    # verify from disk with the normal reader and Python's zipfile
    back, bpayload, binfo, _ = lgu.read_package(a.out)
    ok = back == pkg and binfo["length_matches"] and binfo["crc_matches"]
    ok = ok and binfo["content"] == a.content and binfo["label"] == info["label"]
    ok = ok and back[0x1c:CONTENT_OFF] == data[0x1c:CONTENT_OFF] and back[:0x0c] == data[:0x0c]
    rz = zipfile.ZipFile(io.BytesIO(bpayload))
    ok = ok and [i.filename for i in rz.infolist()] == [n for n, _ in expect]
    lines = ["package  %s  %d bytes  %s" % (binfo["sha256"], len(back), a.out),
             "content  %s  (header 0x2dc)" % a.content,
             "ctime    %d" % a.ctime]
    for name, plain in expect:
        got = rz.read(name, pwd=pwd)
        ok = ok and got == plain
        lines.append("member   %s  %9d  %s" % (hashlib.sha256(got).hexdigest(), len(got), name))
    lines.append("verify   %s" % ("OK" if ok else "FAILED"))
    with open(a.out + ".MANIFEST.txt", "x") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0 if ok else 1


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
    s.add_argument("--crypto", nargs="*", default=[])
    s.set_defaults(fn=cmd_roundtrip)
    s = sub.add_parser("selftest")
    s.add_argument("lgu")
    s.add_argument("patterns", nargs="+")
    s.set_defaults(fn=cmd_selftest)
    a = p.parse_args()
    sys.exit(a.fn(a))


if __name__ == "__main__":
    main()
