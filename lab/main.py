#!/usr/bin/env python3
"""Media Nav lab - run isolated firmware checks or a local CE application.

Version: 1.0.0 (2026-12-27)
Flow: select local input, verify/compile it, run bounded MIPS code, report.
Example: python -I lab/main.py demo
CLI options override MEDIANAV_LAB_* variables, then built-in defaults.
"""
import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pefile
import unicorn

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tools")]
import lgu
from blue import WAVE_API, compare
from build import GUI_API, compile_app
from display import Display, pg, show
from bench import Bench
from kernel import Kernel

LGU_SHA256 = "090ffaef5c4047a1bcd6c9a0114c4e8569e63513a11088c532c5b0f609aeb568"
EXAMPLE = HERE / "apps" / "radio.c"


def firmware_files(path):
    """Use a Storage Card tree or read only the two needed members of the known LGU."""
    if path.is_dir():
        return (path / "NK.bin").read_bytes(), (path / "System" / "Blue.exe").read_bytes()
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != LGU_SHA256:
        raise ValueError("expected the documented full 9.1.3 upgrade.lgu or Storage Card directory")
    _, payload, info, password = lgu.parse_package(data)
    if info["content"] != "9.1.3" or info["magic"] != "ULC2":
        raise ValueError("unexpected LGU version")
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        lgu.check_names(archive.namelist())
        paths = {lgu.safe_name(p): p for p in archive.namelist()}
        return tuple(archive.read(paths["upgrade/Storage Card/" + p], pwd=password)
                     for p in ("NK.bin", "System/Blue.exe"))


def boot(data, explore, verbose):
    """Report partial boot separately from successful execution of applications."""
    kernel = Kernel(data)
    exports = kernel.coredll()
    for number, name in {**GUI_API, **WAVE_API}.items():
        if exports.get(number) != name:
            raise ValueError(f"COREDLL mismatch for {name} at ordinal {number}")
    report = kernel.trace(explore=explore)
    report.update(records=kernel.records, named_exports=len(exports), entry=hex(kernel.entry))
    if verbose:
        report["sha256"] = kernel.digest
        report["checked_exports"] = {**GUI_API, **WAVE_API}
    return report


def run(parser, args):
    """Keep write operations explicit and distinct from read-only firmware inputs."""
    cmd, path = args.command, args.input
    if cmd not in ("demo", "smoke", "build") and path is None:
        parser.error(f"{cmd} requires --input")
    if (args.output is not None) != (cmd == "build"):
        parser.error("build requires --output, other commands do not accept it")
    if cmd == "exports":
        return Kernel(path.read_bytes()).coredll()
    if cmd in ("firmware", "bench"):
        nk, blue = firmware_files(path)
        kernel = boot(nk, False, args.verbose)
        if cmd == "bench" and kernel["stop"] == "OEMInit complete":
            show(Bench(compile_app(EXAMPLE), kernel, blue))
            return {"kernel": kernel}
        return {"kernel": kernel, "wave": compare(blue)}
    if cmd in ("boot", "explore"):
        return {"kernel": boot(path.read_bytes(), cmd == "explore", args.verbose)}
    if cmd == "blue":
        return {"wave": compare(path.read_bytes())}

    # Only compile user-selected local sources or run a trusted PE explicitly.
    data = path.read_bytes() if cmd == "run" else compile_app(path or EXAMPLE)
    report = {"pe_bytes": len(data)}
    if args.verbose:
        report["sha256"] = hashlib.sha256(data).hexdigest()
    if cmd == "build":
        with lgu.new_output(args.output, binary=True) as stream:
            stream.write(data)
        report["created"] = str(args.output)
    elif cmd == "smoke":
        display = Display(data)
        if not display.waiting or "98.4" not in display.labels:
            raise ValueError("expected FM demo at 98.4 MHz")
        display.tap(710, 150)
        if "98.5" not in display.labels:
            raise ValueError("tune-up test failed")
        display.tap(740, 24)
        if display.waiting or display.status:
            raise ValueError("exit test failed")
        report["smoke"] = "98.4 -> 98.5 MHz -> exit"
    else:
        show(Display(data))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    env = os.environ.get
    parser.add_argument("command", nargs="?", default=env("MEDIANAV_LAB_COMMAND", "demo"),
                        choices=("demo", "build", "run", "smoke", "firmware", "bench", "blue", "boot", "explore", "exports"),
                        help="MEDIANAV_LAB_COMMAND (default: demo)")
    parser.add_argument("--input", type=Path, default=env("MEDIANAV_LAB_INPUT"),
                        help="MEDIANAV_LAB_INPUT: demo/build/smoke C source (default radio.c), run trusted PE, "
                             "bench/firmware full LGU or Storage Card, blue Blue.exe, boot/explore/exports NK.bin")
    parser.add_argument("--output", type=Path, default=env("MEDIANAV_LAB_OUTPUT"),
                        help="MEDIANAV_LAB_OUTPUT: new PE path for build only")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("-s", "--silent", action="store_true", help="errors only (MEDIANAV_LAB_SILENT=1)")
    group.add_argument("-v", "--verbose", action="store_true", help="include hashes (MEDIANAV_LAB_VERBOSE=1)")
    args = parser.parse_args()
    if not (args.silent or args.verbose):
        args.silent = env("MEDIANAV_LAB_SILENT") == "1"
        args.verbose = env("MEDIANAV_LAB_VERBOSE") == "1"
        if args.silent and args.verbose:
            parser.error("silent and verbose cannot be combined")
    try:
        report = run(parser, args)
        if not args.silent:
            print(json.dumps(report, indent=2))
        if "kernel" in report and report["kernel"]["stop"] != "OEMInit complete":
            parser.exit(1, f"kernel trace stopped: {report['kernel']['stop']}\n")
    except (OSError, ValueError, KeyError, RuntimeError, pefile.PEFormatError, unicorn.UcError,
            subprocess.CalledProcessError, zipfile.BadZipFile, pg.error) as error:
        parser.exit(1, f"error: {error}\n")


if __name__ == "__main__":
    main()
