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


def load_ordinals(path=None):
    """Keep ordinal-only output useful without a local map. Explicit paths must exist."""
    try:
        with open(DEFAULT_MAP if path is None else path, encoding="utf-8") as f:
            ordinals = json.load(f)
        if not isinstance(ordinals, dict) or not all(isinstance(name, str) for name in ordinals.values()):
            raise ValueError("expected a JSON object mapping ordinals to names")
        return ordinals
    except FileNotFoundError:
        if path is not None:
            raise
        print(f"warning: COREDLL ordinal map not found: {DEFAULT_MAP}", file=sys.stderr)
        return {}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("binary")
    ap.add_argument("--ordinals", help="COREDLL JSON map (default under MEDIANAV_WORKDIR)")
    ap.add_argument("--filter", default="", help="case-insensitive substring of the import name")
    a = ap.parse_args()
    try:
        _, imps = imports(a.binary, load_ordinals(a.ordinals))
    except (OSError, ValueError, pefile.PEFormatError) as exc:
        ap.exit(1, f"error: {exc}\n")
    for i in imps:
        if a.filter.lower() in (i["name"] or "").lower():
            print(f"{i['dll']:<12} ord={i['ordinal']!s:<5} iat=0x{i['iat_va']:08x} {i['name']}")


if __name__ == "__main__":
    main()
