# Plan, decisions and open points

## Goal
Reduce the A2DP start buffering in Blue.exe of the Dacia Media Nav Evolution (first generation,
software 9.1.3, WinCE 6.0, MIPS32 LE, LG), so that play/pause and track changes react faster.
Provide a tested way back to the original software and a test protocol.

## Phases

| Phase | Content | Status |
|---|---|---|
| 2 | Read-only analysis of the 9.1.3 package, Blue.exe and UpgradeManager | done, see [analysis-913-phase2.md](analysis-913-phase2.md) |
| 2b | Read-only analysis of format/copy/marker flow, recovery, rollback, repack round-trip | done, see [analysis-913-phase2b.md](analysis-913-phase2b.md) |
| 3 | Offline patch tool: verify original hash and byte preimage, change exactly one byte, byte-compare result | done (BT5), see [packages-x01-x02.md](packages-x01-x02.md) |
| 4 | Offline package builder (ULC2), patch package and rollback package, round-trip verification | done: X01 (BT5) and X02 (rollback), B-min |
| 5 | Install on the car - ONLY after explicit approval, with an original (not third-party) package | open |
| 6 | Documentation and test protocol | ongoing |

## Decisions (2026-12-09)
- Package scope: **variant B** - do not include bootloader (booter_standalone.bin), NK.bin and
  DAB firmware; include the complete `Storage Card/System` folder and the unchanged firmware.hex
  (UpgradeManager 9.1.3 starts the MICOM route unconditionally). Requires phase 2b first.
- Version scheme: monotonically increasing suffix, e.g. `9.1.3.X01` (patch, threshold 5),
  `9.1.3.X02` (rollback), `9.1.3.X03` (patch, threshold 3). The updater compares the 40-byte
  UTF-16 content field lexically (wcscmp) against Version_Info.txt; only greater strings are
  installed. Max 19 characters.

## Returning to the original system
Variant B never touches bootloader, NK image (OS) or DAB/MICOM images (firmware.hex is the original
one). The only files that change are in `Storage Card/System` (Blue.exe and Version_Info.txt).

A rollback package contains the unmodified original `Storage Card/System` folder and the original
firmware.hex. Its LGU header must carry a version string greater than the installed one
(e.g. `9.1.3.X02`), otherwise the updater does not offer it.

Its payload Version_Info.txt can be the original "9.1.3". According to the code read so far, the
updater compares only the header string with the installed Version_Info.txt and then copies the
payload, so after installation the unit would report "9.1.3" and the system files would be
byte-identical to the original. Phase 2b confirmed this from the code, provided CopyFileW succeeds (the updater does not check it); see analysis-913-phase2b.md section 3.

Caveat: if the rollback package stays on the USB stick, it will be offered again
("9.1.3.X02" > "9.1.3").

## Decisions (2026-12-09, after phase 2b)
- Package scope **B-min** (firmware.hex, Blue.exe, Version_Info.txt) - owner decision.
- Threshold **5** (BT5) - owner decision. BT3 only if BT5 is stable but too slow.
- X01 = BT5 patch, X02 = rollback to the original files.

## Phase 2b results (2026-12-09)
- A normal upgrade.lgu formats only the staging partition (Storage Card3), not the system or
  navigation partition (partition mapping inferred). Only files present in the package are copied.
- Proposal B-min: package with only firmware.hex, Blue.exe and Version_Info.txt (instead of
  the complete System folder). Accepted.
- Patch value: recommendation 5 first. Accepted.
- Repack: the original package is rebuilt byte-identically by tools/lgu_build.py.

## Open questions
- Does the Dacia Media Nav Evolution Toolbox offer any system update for v1 ("9.4" forum mention)?
- Exact software version on the unit; availability of an official 9.1.3 package for a hash comparison.
- MCU-side behaviour when the identical firmware.hex is flashed again (CE side always flashes).
- COREDLL ordinal names are taken from the 7.0.5.MD export table, not yet verified against 9.1.3.
