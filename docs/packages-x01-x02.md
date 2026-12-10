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

Commands:

    python3 -I tools/patch_blue.py ".../Storage Card/System/Blue.exe" build/inputs/Blue-bt5.exe 5
    python3 -I tools/lgu_build.py build <base.lgu> build/X01-bt5/upgrade.lgu --content 9.1.3.X01 \
        --ctime 1796774400 --keep upgrade/firmware.hex \
        --member "upgrade/Storage Card/System/Blue.exe=build/inputs/Blue-bt5.exe" \
        --member "upgrade/Storage Card/System/Version_Info.txt=build/inputs/Version_Info-X01.txt"
    python3 -I tools/lgu_build.py build <base.lgu> build/X02-rollback/upgrade.lgu --content 9.1.3.X02 \
        --ctime 1796774400 --keep upgrade/firmware.hex \
        --keep "upgrade/Storage Card/System/Blue.exe" --keep "upgrade/Storage Card/System/Version_Info.txt"

## Verification (all passed)
- Re-read from disk: length field, CRC32 of the XORed payload, label, content string; header
  bytes outside the changed fields equal to the base package.
- Members read back with Python's zipfile (independent ZipCrypto/inflate) equal the inputs.
- Extracted again with `lgu.py extract` into empty directories: exactly 3 files each; X02 members
  equal the hashes in the base package manifest; X01 Blue.exe differs from the original in one
  byte only (offset 0x1670c, 0x0b -> 0x05).
- Header checks of UpgradeManager 0x18bfc reproduced: magic ULC2, u32 7 / 0x400, label
  "*MEDIA-NAV2*"; "9.1.3.X01" > "9.1.3", "9.1.3.X02" > "9.1.3.X01" (lexical, like wcscmp).
- Rebuild with the same inputs gives the same SHA-256.

Not verifiable offline: extraction by the unit's own unzip code, copy success on the unit,
the MICOM reflash, and whether the unit runs exactly this 9.1.3 build.

## Before phase 5 (owner)
1. Confirm the software version on the unit.
2. Preferably compare Blue.exe, Version_Info.txt and firmware.hex with an official 9.1.3 package.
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
- Stable power: engine running (or a charger); do not switch off, do not remove the stick
  until the unit has rebooted and the update screen is gone.
- After completion remove the stick (otherwise the package is offered again only if its string
  is greater than the installed one; X01 equals the installed one and is ignored).

Checks after installation
- Displayed version (expected 9.1.3.X01, if the unit shows Version_Info.txt).
- Bluetooth: pairing still present or re-pair, hands-free call in and out, A2DP playback.
- Same measurements as the baseline; 15-20 minutes of streaming while driving, count dropouts.
- Other functions briefly: radio, USB, parking sensor beeps, navigation start.

Rollback criteria
- Any Bluetooth function worse than before, dropouts, crashes: install X02 from the second stick.
