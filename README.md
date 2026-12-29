# my-media-nav-evolution

Tools and notes for modifying the software of a **Dacia Media Nav Evolution (first generation,
software 9.1.3)**: Windows CE 6.0, MIPS32 little-endian, LG, update packages `upgrade.lgu` (ULC2).

The first goal is to reduce Bluetooth music (A2DP) start delay. The original Blue.exe waits for
11 audio buffers of about 20 KB each. The offline BT5 patch lowers that threshold to five.
The estimated reserve drops from 1.17-1.28 s to 0.53-0.58 s. Actual latency remains unmeasured.

**Offline status.** X01 (BT5) and X02 (rollback) were built from a third-party copy of 9.1.3.
Neither package has been tested on the unit. X02 can only restore the two system files if the
updater copies them successfully. Both packages request a MICOM update and may affect settings.
Every step that touches the unit needs explicit approval.

## Virtual radio and firmware lab

Run `make -C lab demo` on a Linux desktop to build and start the C radio example.
Use `make -C lab smoke` without a display. The first run creates a local virtual
environment and downloads the lab dependencies. No firmware is needed for either.

With the [documented 9.1.3 image](docs/analysis-913-phase2.md), boot Windows CE
Explorer in an 800 x 480 display with mouse input and virtual radio buttons.
Use the absolute path to your own extracted kernel on Linux with Git, CMake,
a C compiler, GNU Make and Python 3 with venv and pip.

```sh
MEDIANAV_LAB_INPUT="/path/to/Storage Card/NK.bin" make -C lab desktop
```

The [lab guide](docs/lab.md#boot-the-windows-ce-desktop) covers the full LGU,
read-only FAT32 and ISO media, PC-side MP3 playback and headless testing.
Use [internal storage](docs/lab.md#internal-storage) to populate four FAT32
partitions from the extracted update or from your own test files. Guest writes
are private to each session. The [C example inside Windows CE](docs/lab.md#run-the-compiled-app-inside-windows-ce)
shows how to build a MIPS program and open it directly in Explorer.
The [launcher test](docs/lab.md#trace-the-lg-launcher) boots the original
ULC launcher and stops at the entry point of `UpgradeManager.exe`.
The [services test](docs/lab.md#trace-lg-services) continues through
`MicomManager.exe`, reports configuration file opens and counts COM2
transmissions. By default the virtual port has no peer. The opt-in
[synthetic MICOM boot](docs/lab.md#optional-micom-experiment) reaches
`AppMain.exe` and the six-tile LG home screen via ULC. It can show the
guest LCD in a window or save a PNG.
The separate firmware bench traces early startup and compares WinPlay routines
in Blue.exe with simulated audio. The physical MICOM, radio receiver
and on-device audio path remain unverified.

## Documentation
- [docs/plan.md](docs/plan.md) - phases, decisions, way back to the original software, open points
- [docs/analysis-913-phase2.md](docs/analysis-913-phase2.md) - analysis of the 9.1.3 package:
  LGU format, Blue.exe buffer logic with addresses, UpgradeManager version check and payload handling
- [docs/analysis-913-phase2b.md](docs/analysis-913-phase2b.md) - install flow, formatting, markers,
  USB recovery, rollback, repack round-trip, choice of the patch value
- [docs/packages-x01-x02.md](docs/packages-x01-x02.md) - patch package X01 (BT5) and rollback X02:
  inputs, hashes, verification, test protocol draft

## Tools (`tools/`)
The tools in `tools/` run offline and leave their inputs unchanged. They never run firmware code.
The separate `lab/` does execute selected MIPS code in emulation.
Extraction, patching and building create new files. Keep those outputs outside the repository.

| Tool | Purpose |
|---|---|
| `lgu.py` | `info`, `list`, `extract` for LGU0/ULC2 packages; verifies header length and CRC, writes a SHA-256 manifest |
| `pe_imports.py` | PE imports of WinCE binaries, with COREDLL names when the ordinal map is available |
| `mips_scan.py` | capstone helpers: IAT references, immediate search, disassembly, function bounds from .pdata |
| `fsum.py` | function summaries (string references, IAT calls, direct calls), string xrefs, callers |
| `lgu_build.py` | ZIP/ZipCrypto/LGU writer; `roundtrip` rebuilds an original package byte-identically, `selftest` builds in memory, `build` writes and verifies a package |
| `patch_blue.py` | one-byte threshold patch of Blue.exe 9.1.3 with hash, preimage and diff checks |

Setup:

```
python3 -m venv ~/.venvs/medianav
~/.venvs/medianav/bin/pip install -r requirements.txt
```

Run with `python3 -I`. The tools expect a separate working directory (default
`/local/share/media-nav-evolution-mod`, override with `MEDIANAV_WORKDIR`) containing:

- `firmwares/` - downloaded packages (not in git)
- `extracted/` - unpacked packages (not in git)
- `thirdparty/` - reference projects, cloned separately:
  - https://github.com/yosicovich/MediaNavMods (XOR tables of the LGU format, `pc/lgutool`)
  - https://github.com/m-a-x-s-e-e-l-i-g/MediaNav-to-Evolution-Upgrade (analysis of 7.0.5.MD, COREDLL ordinal map)

The environment variable selects the reference checkouts. File arguments are relative to the
current directory unless an absolute path is given. Run this example from the repository root.

```
export MEDIANAV_WORKDIR="${MEDIANAV_WORKDIR:-/local/share/media-nav-evolution-mod}"
BASE="${MEDIANAV_WORKDIR}/firmwares/gps-carminat-com/upgrade.lgu"
OUT="${MEDIANAV_WORKDIR}/extracted/913"
python3 -I tools/lgu.py info "${BASE}"
python3 -I tools/lgu.py extract "${BASE}" "${OUT}"
~/.venvs/medianav/bin/python -I tools/mips_scan.py "${OUT}/upgrade/Storage Card/System/Blue.exe" dis 0x27300 20
```

The info command prints the header even on a length or payload CRC mismatch and exits nonzero.
Other commands reject such packages. Extraction needs a new or empty directory and writes
two files alongside it, with the suffixes `.MANIFEST.sha256` and `.lguinfo.json`.
Existing outputs are never overwritten.

## Tests
Run the regression suite from the repository root after installing the dependencies.
It uses synthetic archives and PE files. No device, firmware or external checkout is needed.

    ~/.venvs/medianav/bin/python -I -m unittest discover -s tests -v

## Not in this repository
No firmware files, no extracted firmware content, no third-party code. Firmware and third-party
projects are kept in separate directories outside the repository.

## Credits
The buffer analysis builds on the work of the MediaNav-to-Evolution-Upgrade project (MAXmade,
GPL-3.0) for 7.0.5.MD, and the LGU format description on MediaNavMods (EvoTech).
