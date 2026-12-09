#!/usr/bin/env python3
"""pe_imports.py - list PE imports of a WinCE binary, resolving COREDLL ordinals to names.

Usage: python3 -I pe_imports.py <binary> [--ordinals map.json] [--filter substr]

The ordinal map defaults to the one published by the MediaNav-to-Evolution-Upgrade project
(derived from the 7.0.5.MD coredll export table). It is NOT yet verified against 9.1.3.
"""
import argparse
import json
import os
import sys

import pefile

WORKDIR = os.environ.get("MEDIANAV_WORKDIR", "/local/share/media-nav-evolution-mod")
DEFAULT_MAP = os.path.join(WORKDIR, "thirdparty", "MediaNav-to-Evolution-Upgrade", "analysis",
                           "705md-coredll-ordinals.json")


def imports(path, ordmap):
    pe = pefile.PE(path)
    base = pe.OPTIONAL_HEADER.ImageBase
    out = []
    for d in getattr(pe, "DIRECTORY_ENTRY_IMPORT", []):
        dll = d.dll.decode("ascii", "replace")
        for i in d.imports:
            if i.name:
                name = i.name.decode("ascii", "replace")
            elif dll.upper() == "COREDLL.DLL" and str(i.ordinal) in ordmap:
                name = ordmap[str(i.ordinal)]
            else:
                name = None
            out.append({"dll": dll, "ordinal": i.ordinal, "name": name, "iat_va": i.address})
    pe.close()
    return base, out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("binary")
    ap.add_argument("--ordinals", default=DEFAULT_MAP)
    ap.add_argument("--filter", default="")
    a = ap.parse_args()
    ordmap = json.load(open(a.ordinals))
    base, imps = imports(a.binary, ordmap)
    for i in imps:
        if a.filter.lower() in (i["name"] or "").lower():
            print("%-12s ord=%-5s iat=0x%08x %s" % (i["dll"], i["ordinal"], i["iat_va"], i["name"]))


if __name__ == "__main__":
    main()
