#!/usr/bin/env python3
"""Configure a private Windows CE lab image, never an update package."""
import argparse
import hashlib
import json
import os
import shlex
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from build import compile_app
from kernel import NK_SHA256
from media import MIB, SECTOR, valid_leaf
from storage import CAPACITY, VOLUMES, build_storage

APPS = {"farbjagd": "Farbjagd", "radio": "radio", "speaker": "speaker", "mp3test": "mp3test"}
OPTIONS = (*APPS, "nav-menu", "guest-audio", "usb-session-writes")
DEST = "Storage Card2"


@lru_cache(maxsize=None)
def geometry(mib):
    """Use the installed formatter's BPB, including its allocation table sizes."""
    from pyfatfs.PyFat import PyFat
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "geometry.img"
        path.touch()
        fs = PyFat()
        fs.mkfs(str(path), 32, size=mib * MIB, volume_id=0x9131)
        fs.close()
        with path.open("rb") as stream:
            boot = stream.read(SECTOR)
    spc, reserved, fats = struct.unpack_from("<BHB", boot, 13)
    sectors, length = struct.unpack_from("<II", boot, 32)
    return spc * SECTOR, ((sectors - reserved - fats * length) // spc) * spc * SECTOR


@lru_cache(maxsize=len(APPS))
def compiled(app):
    return compile_app(HERE / "apps" / (APPS[app] + ".c"))


def additions(options, extra):
    result = {APPS[key] + ".exe": compiled(key) for key in APPS if key in options}
    names = {key.casefold() for key in result}
    for path in extra:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("extra files must be regular files")
        if not valid_leaf(path.name) or path.name.casefold() in names:
            raise ValueError("invalid or duplicate extra filename: " + path.name)
        names.add(path.name.casefold())
        result[path.name] = path
    return result


def creatable(name):
    """pyfatfs rejects short upper-case names with a space and names over 127 characters."""
    from pyfatfs.EightDotThree import EightDotThree
    return len(name.encode("utf-16le")) <= 255 and not (" " in name and EightDotThree.is_8dot3_conform(name))


def estimate(folder, cluster, extras):
    """Conservative directory space: short entry plus long-name slots and terminator."""
    def rounded(size):
        return ((size + cluster - 1) // cluster) * cluster

    def scan(entries, root=False):
        seen = set()
        slots = 2 if root else 3  # label or dot entries, plus end marker
        payload = allocated = count = 0
        for name, value in entries:
            if not valid_leaf(name) or name.casefold() in seen:
                raise ValueError("invalid or ambiguous FAT name: " + name)
            if not creatable(name):
                raise ValueError("the image builder cannot store this name, rename it: " + name)
            seen.add(name.casefold())
            slots += 1 + (len(name.encode("utf-16le")) // 2 + 12) // 13
            if isinstance(value, dict):
                child = scan(value.items())
            elif isinstance(value, bytes):
                child = (len(value), rounded(len(value)), 1)
            else:
                info = value.lstat()
                if stat.S_ISDIR(info.st_mode):
                    child = scan((p.name, p) for p in value.iterdir())
                elif stat.S_ISREG(info.st_mode):
                    child = (info.st_size, rounded(info.st_size), 1)
                else:
                    raise ValueError("unsupported storage entry: " + str(value))
            payload += child[0]
            allocated += child[1]
            count += child[2]
        return payload, allocated + rounded(slots * 32), count

    entries = [(p.name, p) for p in folder.iterdir()] if folder.is_dir() else []
    if extras:
        entries.append(("LabApps", extras))
    return scan(entries, True)


@lru_cache(maxsize=4)
def matches_kernel(path, size, mtime):
    if size > 64 * MIB:
        return False
    return hashlib.sha256(path.read_bytes()).hexdigest() == NK_SHA256


def plan(root, output, options, extra, reserve, usb):
    if reserve < 0 or set(options) - set(OPTIONS):
        raise ValueError("negative reserve or unknown option")
    if os.path.lexists(output) or not output.parent.is_dir():
        raise ValueError("choose a new output file in an existing directory")
    if not root.is_dir() or not any((root / key).is_dir() for key in VOLUMES):
        raise ValueError("expected the extracted upgrade directory")
    parts = {}
    issues = []
    if "usb-session-writes" in options and usb is None:
        issues.append("usb-session-writes requires --usb")
    if usb is not None and not usb.is_file():
        issues.append("USB input is not a regular file")
    files = additions(options, extra)
    host = MIB
    for name, mib in VOLUMES.items():
        folder = root / name
        if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
            raise ValueError("expected a real partition directory: " + name)
        if folder.resolve() in output.resolve().parents:
            raise ValueError("place the image outside input partitions")
        cluster, capacity = geometry(mib)
        payload, used, count = estimate(folder, cluster, files if name == DEST else {})
        free = capacity - used
        parts[name] = dict(volume_bytes=mib * MIB, cluster_bytes=cluster, usable_bytes=capacity,
                           files=count, payload_bytes=payload, estimated_used_bytes=used,
                           estimated_free_bytes=free)
        if free < reserve:
            issues.append(f"{name}: short by {reserve - free} bytes including reserve")
        host += mib * MIB - capacity + used
    available = shutil.disk_usage(output.parent).free
    if available < host:
        issues.append("insufficient free host space for estimated sparse image")
    nk = root / "Storage Card" / "NK.bin"
    supported = nk.is_file() and matches_kernel(nk, nk.stat().st_size, nk.stat().st_mtime_ns)
    warnings = []
    if not supported:
        warnings.append("no verified 9.1.3 NK.bin, storage-only preview or build")
    if "mp3test" in options:
        warnings.append("MP3 test expects TONE16.MP3 on a separate FAT32 USB stick")
    args = ["lab/.venv/bin/python", "-I", "lab/main.py", "services", "--input", str(nk.absolute()),
            "--storage", str(output.absolute()), "--window", "--micom", "boot-poll"]
    if usb is not None:
        args += ["--usb", str(usb.absolute())]
    args += [("--" if name in options else "--no-") + name for name in OPTIONS if name not in APPS]
    command = 'LIBUNICORN_PATH="$PWD/lab/.venv/board" ' + shlex.join(args)
    return dict(selected=sorted(options), additions=list(files), partitions=parts, reserve_bytes=reserve,
                image_bytes=CAPACITY, host_estimate_bytes=host, host_free_bytes=available,
                issues=issues, warnings=warnings, ready=not issues,
                launch=command if supported and not issues else None), files


def show(report):
    for name, part in report["partitions"].items():
        print(f"{name:14} {part['estimated_used_bytes']/MIB:8.2f} MiB belegt, "
              f"{part['estimated_free_bytes']/MIB:8.2f} MiB frei (Schaetzung)", file=sys.stderr)
    print(f"Host ca. {report['host_estimate_bytes']/MIB:.1f} MiB, frei {report['host_free_bytes']/MIB:.1f} MiB"
          f" | Reserve je Partition {report['reserve_bytes']/MIB:.0f} MiB", file=sys.stderr)
    for warning in report["warnings"]:
        print("- " + warning, file=sys.stderr)
    for problem in report["issues"]:
        print("! " + problem, file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="extracted upgrade directory")
    parser.add_argument("--output", type=Path, required=True, help="new local MMC image")
    parser.add_argument("--mod", choices=OPTIONS, action="append", default=[])
    parser.add_argument("--add", type=Path, action="append", default=[], help="copy file to Storage Card2/LabApps")
    parser.add_argument("--usb", type=Path, help="optional USB source for the launch command only")
    parser.add_argument("--reserve-mib", type=int, default=0, help="minimum free space per volume")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--build", action="store_true", help="create image after successful checks")
    action.add_argument("--interactive", action="store_true", help="toggle individual options before building")
    args = parser.parse_args(argv)
    options = set(args.mod)
    try:
        while True:
            report, files = plan(args.input, args.output, options, args.add, args.reserve_mib * MIB, args.usb)
            if not args.interactive:
                break
            print("\nMedia Nav | Image-Konfigurator", file=sys.stderr)
            print(f"Ziel: {args.output}   |   {CAPACITY // MIB} MiB logisch", file=sys.stderr)
            print("LabApps: " + (", ".join(report["additions"]) or "-"), file=sys.stderr)
            for i, name in enumerate(OPTIONS, 1):
                group = "CE" if name in APPS else "Startoption"
                print(f"{i} [{'x' if name in options else ' '}] {name:20} {group}", file=sys.stderr)
            show(report)
            print("Nummer umschalten | b bauen | p nur pruefen | q abbrechen", file=sys.stderr)
            choice = input().strip().lower()
            if choice == "q":
                return 0
            if choice == "p":
                break
            if choice == "b" and report["ready"]:
                args.build = True
                break
            if choice in {str(i) for i in range(1, len(OPTIONS) + 1)}:
                options.symmetric_difference_update([OPTIONS[int(choice) - 1]])
        if args.build and report["ready"]:
            report["built"] = build_storage(args.input, args.output, additions=files, reserve=args.reserve_mib * MIB)
        print(json.dumps(report, indent=2))
        return 0 if report["ready"] else 1
    except (ValueError, OSError, EOFError, subprocess.CalledProcessError) as error:
        parser.exit(2, f"configuration error: {error}\n")


if __name__ == "__main__":
    sys.exit(main())
