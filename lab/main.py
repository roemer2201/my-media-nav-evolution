#!/usr/bin/env python3
"""Media Nav lab - run isolated firmware checks or a local CE application.

Version: 1.7.0 (2026-12-30)
1.7.0: Add optional USB hub, CE audio and Bluetooth timing experiments.
1.6.1: Validate USB against the same boot modes as the LG display.
1.6.0: Extend optional LG home experiments in the services profile.
1.5.1: Validate synthetic profile defaults before opening any output files.
1.5.0: Add optional synthetic MICOM input and private COM2 capture.
1.4.0: Trace COM2 transmission and startup of the original MICOM manager.
1.3.0: Trace ULC startup and identify selected CE application entry points.
1.2.0: Build internal FAT32 volumes and emulate MMC with session-only writes.
1.1.1: Check the desktop output path before the boot.
1.1.0: Add CE boot, Explorer, touch, USB media and virtual radio buttons.
Flow: select local input, verify/compile it, emulate MIPS code, report.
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
from contextlib import nullcontext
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
from board import PSC_MILESTONE
from desktop import DESKTOP, HOME, LAUNCHER, SERVICES
from media import open_disk
from micom import BOOT_MODES
from storage import build_storage, open_storage
from window import Window, surface

LGU_SHA256 = "090ffaef5c4047a1bcd6c9a0114c4e8569e63513a11088c532c5b0f609aeb568"
EXAMPLE = HERE / "apps" / "radio.c"


def firmware_files(path, members=("NK.bin", "System/Blue.exe")):
    """Use a Storage Card tree or read selected members of the known LGU."""
    if path.is_dir():
        return tuple((path / name).read_bytes() for name in members)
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
                     for p in members)


def boot(data, target, verbose, **options):
    """Report partial boot separately from successful execution of applications."""
    kernel = Kernel(data)
    exports = kernel.coredll()
    for number, name in {**GUI_API, **WAVE_API}.items():
        if exports.get(number) != name:
            raise ValueError(f"COREDLL mismatch for {name} at ordinal {number}")
    report = kernel.trace(target=target, verbose=verbose, **options)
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
    if cmd in ("build", "storage") and args.output is None:
        parser.error(f"{cmd} requires --output")
    home = cmd == "services" and args.micom in BOOT_MODES
    if args.lg_resume_trace and not (home and args.window and args.guest_audio and path.is_dir()):
        parser.error("--lg-resume-trace requires the Storage Card directory, services --micom boot/boot-poll --window --guest-audio")
    if args.nav_menu and not (home and args.window):
        parser.error("--nav-menu requires services --micom boot or boot-poll --window")
    if args.guest_audio and (args.output or not (cmd == "desktop" or home and args.window)):
        parser.error("--guest-audio requires the desktop window or services --micom boot/boot-poll --window")
    if args.doom_iwad is not None and not args.nav_menu:
        parser.error("--doom-iwad requires --nav-menu")
    if args.window and (not home or args.output):
        parser.error("--window requires services --micom boot or boot-poll without --output")
    if args.output is not None and not home and cmd not in ("desktop", "build", "storage"):
        parser.error("--output is for desktop, storage, build or services --micom boot or boot-poll")
    if args.usb is not None and cmd != "desktop" and not home:
        parser.error("--usb is for desktop or services --micom boot or boot-poll only")
    if args.usb_session_writes and args.usb is None:
        parser.error("--usb-session-writes requires --usb")
    if args.usb_write_regions and not args.usb_session_writes:
        parser.error("--usb-write-regions requires --usb-session-writes")
    hub = args.usb_hub or args.usb_second is not None
    if hub and (cmd != "desktop" or args.usb is None):
        parser.error("--usb-hub and --usb-second require desktop with --usb")
    if args.storage is not None and cmd not in ("desktop", "launcher", "services"):
        parser.error("--storage is for desktop, launcher and services only")
    if cmd in ("launcher", "services") and args.storage is None:
        parser.error(f"{cmd} requires --storage")
    if cmd != "services" and (args.micom or args.capture_com2):
        parser.error("--micom and --capture-com2 require services")
    if cmd == "storage":
        return build_storage(path, args.output)
    if cmd in ("desktop", "launcher", "services"):
        if args.output and (os.path.lexists(args.output) or not args.output.parent.is_dir()):
            raise ValueError("--output must be a new file in an existing directory")
        if path.is_dir() or path.suffix.lower() == ".lgu":
            nk, = firmware_files(path, ("NK.bin",))
        else:
            nk = path.read_bytes()
        trace_options = {}
        if args.lg_resume_trace:
            from resume_trace import ResumeTrace
            members = ("System/AppMain.exe", "System/MgrUSB.exe")
            if (path / "System/MicomManager.exe").is_file():
                members += ("System/MicomManager.exe",)
            trace_options["resume_trace"] = ResumeTrace(*firmware_files(path, members))
        frames = []
        media_options = {"progress": None if args.silent else report_progress}
        if args.usb_session_writes:
            media_options["session_writes"] = True
        if args.usb_write_regions:
            media_options["write_regions"] = True
        with open_storage(args.storage) as storage, open_disk(args.usb, **media_options) as disk:
            if cmd in ("launcher", "services"):
                interactive = args.window
                capture = (open(args.capture_com2, "xb", opener=lambda name, flags: os.open(name, flags, 0o600))
                           if args.capture_com2 else nullcontext())
            else:
                interactive = not args.output
                capture = nullcontext()
            second = open_disk(args.usb_second, **media_options) if args.usb_second else nullcontext()
            with capture as stream, second as extra:
                if args.nav_menu:
                    from navmenu import NavWindow
                    if args.doom_iwad is None:
                        view = NavWindow(disk)
                    else:
                        from doom_launcher import doom_command
                        view = NavWindow(disk, doom=doom_command(args.doom_iwad))
                else:
                    view = Window(disk) if interactive else None
                if hub:
                    disk = (disk,) if extra is None else (disk, extra)
                try:
                    if args.guest_audio:
                        view.enable_audio()
                    result = boot(nk, cmd, args.verbose, disk=disk, storage=storage,
                                  view=view, capture=frames.append if args.output else None,
                                  micom=args.micom, capture_com2=stream,
                                  audio=view.pcm if args.guest_audio else None, **trace_options)
                    if args.nav_menu and view.saved is not None:
                        result["lab_snapshot"] = view.saved
                    if args.guest_audio:
                        result["guest_audio"]["host_dropped_buffers"] = view.audio_drops
                finally:
                    if view:
                        view.close()
        if args.output and result["stop"] == (HOME if home else DESKTOP):
            with lgu.new_output(args.output, binary=True) as stream:
                pg.image.save(surface(frames[0]), stream, "desktop.png")
            result["created"] = str(args.output)
        return {"kernel": result}
    if cmd == "exports":
        return Kernel(path.read_bytes()).coredll()
    if cmd in ("firmware", "bench"):
        nk, blue = firmware_files(path)
        kernel = boot(nk, "boot", args.verbose)
        if cmd == "bench" and kernel["stop"] == "OEMInit complete":
            show(Bench(compile_app(EXAMPLE), kernel, blue))
            return {"kernel": kernel}
        return {"kernel": kernel, "wave": compare(blue)}
    if cmd in ("boot", "boot-psc", "explore"):
        return {"kernel": boot(path.read_bytes(), cmd, args.verbose)}
    if cmd == "blue-timing":
        from latency import measure
        if path.is_dir() or path.suffix.lower() == ".lgu":
            blue, app = firmware_files(path, ("System/Blue.exe", "System/AppMain.exe"))
            return measure(blue, args.rate, args.peer_ms, args.gap_ms, appmain=app)
        return measure(path.read_bytes(), args.rate, args.peer_ms, args.gap_ms)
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


def report_progress(message):
    print(message, file=sys.stderr, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    env = os.environ.get
    parser.add_argument("command", nargs="?", default=env("MEDIANAV_LAB_COMMAND", "demo"),
                        choices=("demo", "build", "run", "smoke", "firmware", "bench", "blue", "blue-timing", "boot",
                                 "boot-psc", "explore", "desktop", "launcher", "services", "storage", "exports"),
                        help="MEDIANAV_LAB_COMMAND (default: demo)")
    parser.add_argument("--input", type=Path, default=env("MEDIANAV_LAB_INPUT"),
                        help="MEDIANAV_LAB_INPUT: demo/build/smoke C source (default radio.c), run trusted PE, "
                             "bench/firmware full LGU or Storage Card, blue/blue-timing Blue.exe, "
                             "blue-timing also full LGU or Storage Card for AppMain, storage extracted upgrade folder, "
                             "desktop/launcher/services full LGU, Storage Card or NK.bin, boot/boot-psc/explore/exports NK.bin")
    parser.add_argument("--output", type=Path, default=env("MEDIANAV_LAB_OUTPUT"),
                        help="MEDIANAV_LAB_OUTPUT: new PE (build), internal IMG (storage) or PNG (desktop, services --micom boot or boot-poll)")
    parser.add_argument("--storage", type=Path, default=env("MEDIANAV_LAB_STORAGE"),
                        help="MEDIANAV_LAB_STORAGE: private MMC image (optional for desktop, required for launcher and services)")
    parser.add_argument("--usb", type=Path, default=env("MEDIANAV_LAB_USB"),
                        help="MEDIANAV_LAB_USB: read-only FAT32 image or data ISO (desktop or services --micom boot or boot-poll)")
    parser.add_argument("--usb-session-writes", action=argparse.BooleanOptionalAction,
                        default=env("MEDIANAV_LAB_USB_SESSION_WRITES") == "1",
                        help="MEDIANAV_LAB_USB_SESSION_WRITES=1: allow temporary guest writes on all USB disks")
    parser.add_argument("--usb-write-regions", action="store_true",
                        help="report completed USB writes by FAT32 region (requires private writes)")
    parser.add_argument("--usb-hub", action=argparse.BooleanOptionalAction, default=env("MEDIANAV_LAB_USB_HUB") == "1",
                        help="MEDIANAV_LAB_USB_HUB=1: connect --usb via a two-port hub (desktop)")
    parser.add_argument("--usb-second", type=Path, default=env("MEDIANAV_LAB_USB_SECOND"),
                        help="MEDIANAV_LAB_USB_SECOND: second FAT32 image or data ISO (implies hub)")
    parser.add_argument("--doom-iwad", type=Path, default=env("MEDIANAV_LAB_DOOM_IWAD"),
                        help="local PC IWAD for Chocolate Doom in --nav-menu (MEDIANAV_LAB_DOOM_IWAD)")
    parser.add_argument("--window", action=argparse.BooleanOptionalAction, default=env("MEDIANAV_LAB_WINDOW") == "1",
                        help="MEDIANAV_LAB_WINDOW=1: open the LG touch window (services --micom boot or boot-poll)")
    parser.add_argument("--nav-menu", action=argparse.BooleanOptionalAction,
                        default=env("MEDIANAV_LAB_NAV_MENU") == "1",
                        help="MEDIANAV_LAB_NAV_MENU=1: open lab apps from Nav on the LG home screen (--window)")
    parser.add_argument("--guest-audio", action=argparse.BooleanOptionalAction,
                        default=env("MEDIANAV_LAB_GUEST_AUDIO") == "1",
                        help="MEDIANAV_LAB_GUEST_AUDIO=1: monitor CE I2S instead of PC preview (window only)")
    parser.add_argument("--lg-resume-trace", action="store_true",
                        help="count verified AppMain/MgrUSB resume sites and guest PCM (LG window only)")
    profiles = ("off", "ack", *BOOT_MODES)
    parser.add_argument("--micom", choices=profiles, default=env("MEDIANAV_LAB_MICOM") or "off",
                        help="MEDIANAV_LAB_MICOM: synthetic startup input (services only, default off)")
    # Recording needs the switch on every run. Never enable it through the environment.
    parser.add_argument("--capture-com2", type=Path, help="save raw guest TX to a new private file (services only)")
    parser.add_argument("--rate", type=int, default=env("MEDIANAV_LAB_RATE", "48000"),
                        help="blue-timing PCM Hz, 44100 or 48000 (MEDIANAV_LAB_RATE)")
    parser.add_argument("--peer-ms", type=int, default=env("MEDIANAV_LAB_PEER_MS", "0"),
                        help="blue-timing synthetic delay per command, 0..100 ms (MEDIANAV_LAB_PEER_MS)")
    parser.add_argument("--gap-ms", type=int, default=env("MEDIANAV_LAB_GAP_MS", "350"),
                        help="blue-timing interruption, 0..5000 ms (MEDIANAV_LAB_GAP_MS)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("-s", "--silent", action="store_true", help="errors only (MEDIANAV_LAB_SILENT=1)")
    group.add_argument("-v", "--verbose", action="store_true", help="include hashes (MEDIANAV_LAB_VERBOSE=1)")
    args = parser.parse_args()
    # argparse does not apply choices to defaults supplied by the environment.
    if args.micom not in profiles:
        parser.error("MEDIANAV_LAB_MICOM must be one of " + ", ".join(profiles))
    if args.micom == "off":
        args.micom = None
    if not (args.silent or args.verbose):
        args.silent = env("MEDIANAV_LAB_SILENT") == "1"
        args.verbose = env("MEDIANAV_LAB_VERBOSE") == "1"
        if args.silent and args.verbose:
            parser.error("silent and verbose cannot be combined")
    try:
        report = run(parser, args)
        if not args.silent:
            print(json.dumps(report, indent=2))
        expected = {"boot-psc": PSC_MILESTONE, "desktop": DESKTOP,
                    "launcher": LAUNCHER, "services": HOME if args.micom in BOOT_MODES else SERVICES}.get(args.command, "OEMInit complete")
        if "kernel" in report and report["kernel"]["stop"] != expected:
            kernel = report["kernel"]
            hint = ""
            if kernel.get("refill_handler_entries") == 0 and "last_probed_store" in kernel:
                hint = f" (for guest TLB handling use make -C lab {args.command})"
            parser.exit(1, f"kernel trace stopped: {kernel['stop']}{hint}\n")
    except (OSError, ValueError, KeyError, RuntimeError, pefile.PEFormatError, unicorn.UcError,
            subprocess.CalledProcessError, zipfile.BadZipFile, pg.error) as error:
        parser.exit(1, f"error: {error}\n")


if __name__ == "__main__":
    main()
