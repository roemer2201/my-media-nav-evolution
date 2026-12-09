# Plan, decisions and open points

## Goal
Reduce the A2DP start buffering in Blue.exe of the Dacia Media Nav Evolution (first generation,
software 9.1.3, WinCE 6.0, MIPS32 LE, LG), so that play/pause and track changes react faster.
Provide a tested way back to the original software and a test protocol.

## Phases

| Phase | Content | Status |
|---|---|---|
| 2 | Read-only analysis of the 9.1.3 package, Blue.exe and UpgradeManager | done, see [analysis-913-phase2.md](analysis-913-phase2.md) |
| 2b | Read-only analysis of format/copy/marker flow in UpgradeManager 9.1.3 (needed for variant B) | open |
| 3 | Offline patch tool: verify original hash and byte preimage, change exactly one byte, produce variants BT5 and BT3, byte-compare result | open |
| 4 | Offline package builder (ULC2), patch package and rollback package, round-trip verification | open |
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
byte-identical to the original. To be verified in phase 2b (copy order, no other version checks).

Caveat: if the rollback package stays on the USB stick, it will be offered again
("9.1.3.X02" > "9.1.3").

## Open questions
- Does the Dacia Media Nav Evolution Toolbox offer any system update for v1 ("9.4" forum mention)?
- Exact behaviour of the "Storage Card Format" step and the copy helper in 9.1.3.
- MicomManager 9.1.3 behaviour with the unchanged firmware.hex (reflash of the same version?).
- COREDLL ordinal names are taken from the 7.0.5.MD export table, not yet verified against 9.1.3.
