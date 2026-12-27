# Phase 3/4 - Patch and rollback packages X01 / X02 (offline)

Date: 2026-12-09. Decisions by the owner: package scope **B-min**, threshold **5**.
Built offline; nothing was installed. The packages are kept outside the repository in
`$MEDIANAV_WORKDIR/build/` (default `/local/share/media-nav-evolution-mod/build/`).

## Inputs
Base package (template for header and member metadata): gps-carminat.com 9.1.3, SHA-256
090ffaef5c4047a1bcd6c9a0114c4e8569e63513a11088c532c5b0f609aeb568.

| File | SHA-256 | Note |
|---|---|---|
| Blue.exe 9.1.3 original | 533bc46cd301437b88fc3beda9cc71b2bb95319ff21356e77af58e56500d4164 | from base package |
| Blue.exe BT5 | 2f294959ce4b7360fcf5828b646c81b4d9d6642da3381c14b07936cce68f1ac2 | `patch_blue.py`, 0x1670c 0x0b -> 0x05, 1 byte differs |
| firmware.hex | aedc5e71b9e6e156f92fa6b1939f8f402eb609a1201e229457bbfe4d943a0940 | unchanged, required (MICOM route) |
| Version_Info.txt original | 2e5ae0c99318f3d30d8ebe7a5f10f7799a2c07144ff5eb69180bacfd33c2a4ad | "9.1.3", 5 bytes |
| Version_Info.txt X01 | 71c313a0ba9505704a605cde326492f9d8b48dbb065689602e60eb84b184b6b9 | "9.1.3.X01", 9 bytes, ASCII, no newline |

## Packages
| Package | Header content | Members | SHA-256 | Size |
|---|---|---|---|---|
| `build/X01-bt5/upgrade.lgu` | 9.1.3.X01 | firmware.hex, Blue.exe (BT5), Version_Info.txt ("9.1.3.X01") | a548c2bb09d29c1e5917d7f77219b7f804203f3050b82d7d4c19276eb346a2c1 | 635569 |
| `build/X02-rollback/upgrade.lgu` | 9.1.3.X02 | firmware.hex, Blue.exe (original), Version_Info.txt ("9.1.3") | 7cd20ba1bbe5b3ac8c702358461015bfdb1f72aef69cf5f2c02d62bfb7514b14 | 635565 |

Header time 1796774400 (2026-12-09 00:00 UTC). Builds are deterministic: the same command gives
the same file (checked). Member order as in the base package: firmware.hex, Blue.exe,
Version_Info.txt.

The examples use the repository root and the BASE, OUT and MEDIANAV_WORKDIR variables
from the [README](../README.md). Prepare the three external build directories and the nine-byte
Version_Info-X01.txt input first. Each output must be new.

The builder checks the 9.1.3 base header and requires the original firmware.hex via `--keep`.
For X01 and X02 it also checks the three member names, the Blue.exe hash and the exact version
file bytes above. These checks detect mixed inputs. They cannot establish the provenance of
the base package or confirm the software on a unit.

    BUILD="${MEDIANAV_WORKDIR:?}/build"
    python3 -I tools/patch_blue.py "${OUT:?}/upgrade/Storage Card/System/Blue.exe" "${BUILD}/inputs/Blue-bt5.exe" 5
    python3 -I tools/lgu_build.py build "${BASE:?}" "${BUILD}/X01-bt5/upgrade.lgu" --content 9.1.3.X01 \
        --ctime 1796774400 --keep upgrade/firmware.hex \
        --member "upgrade/Storage Card/System/Blue.exe=${BUILD}/inputs/Blue-bt5.exe" \
        --member "upgrade/Storage Card/System/Version_Info.txt=${BUILD}/inputs/Version_Info-X01.txt"
    python3 -I tools/lgu_build.py build "${BASE:?}" "${BUILD}/X02-rollback/upgrade.lgu" --content 9.1.3.X02 \
        --ctime 1796774400 --keep upgrade/firmware.hex \
        --keep "upgrade/Storage Card/System/Blue.exe" --keep "upgrade/Storage Card/System/Version_Info.txt"

## Original offline verification (2026-12-09)
- Re-read from disk: length field, CRC32 of the XORed payload, label, content string; header
  bytes outside the changed fields equal to the base package.
- Members read back with Python's zipfile (independent ZipCrypto/inflate) equal the inputs.
- Extracted again with `lgu.py extract` into empty directories: exactly 3 files each; X02 members
  equal the hashes in the base package manifest; X01 Blue.exe differs from the original in one
  byte only (offset 0x1670c, 0x0b -> 0x05).
- Header checks of UpgradeManager 0x18bfc reproduced: magic ULC2, u32 7 / 0x400, label
  "*MEDIA-NAV2*"; "9.1.3.X01" > "9.1.3", "9.1.3.X02" > "9.1.3.X01" (lexical, like wcscmp).
- Rebuild with the same inputs gives the same SHA-256.

Offline tests cannot confirm the unit's extraction or copy results, the MCU response, or
whether the unit runs exactly this 9.1.3 build.

## Repeated offline verification (2026-12-27)
Run with the tools after the input validation changes, on the same base package.
- X01 and X02 were rebuilt with the commands above and are byte-identical to the packages listed here.
- A build named 9.1.3.X01 with the original Blue.exe is refused and leaves no output file.
- All 6885 files of the base package extract to the same SHA-256 manifest as on 2026-12-09, and the
  whole package is rebuilt byte-identically.
- `mips_scan.py`, `fsum.py` and `pe_imports.py` print the same results as before for Blue.exe and
  UpgradeManager.exe (8 comparisons).
- The regression suite passes (17 tests).

This says nothing about the behaviour on the unit.

## Before phase 5 (owner)
1. Confirm the software version on the unit.
2. The [project plan](plan.md) calls for an official source package before installation.
   The third-party builds recorded above are for offline review only.
3. Explicit approval for the installation.

## Test protocol draft (phase 5 / 6)
Preparation
- Note the version shown by the unit, radio presets and Bluetooth pairings (the Storage Card2
  cycle can reset settings).
- Baseline with the original software, 5 times each with the same phone and app: play after
  connect, pause -> play, next track. Measure the time until sound with a stopwatch or a phone
  video.
- USB stick FAT32, only `upgrade.lgu` (X01) in the root. Keep the X02 stick ready.

Installation
- Follow the manufacturer's power and update precautions for the specific unit.
- After completion remove the stick (otherwise the package is offered again only if its string
  is greater than the installed one; X01 equals the installed one and is ignored).

Checks after installation
- Displayed version (expected 9.1.3.X01, if the unit shows Version_Info.txt).
- Bluetooth: pairing still present or re-pair, hands-free call in and out, A2DP playback.
- Repeat the baseline measurements and count dropouts over 15-20 minutes of streaming while parked.
- Other functions briefly: radio, USB, parking sensor beeps, navigation start.

Rollback criteria
- If Bluetooth regresses, drops out or crashes, stop testing. X02 is an untested rollback
  candidate and requires the same checks and approval as X01.
