# Phase 2 - Analysis of Media Nav Evolution 9.1.3 (read-only)

Date: 2026-12-09. Nothing was modified, nothing was executed from the firmware.
Source package is a third-party download (gps-carminat.com), analysis only.

Later [lab checks](lab.md) separately executed the two WinPlay routines and early
kernel startup. The 9.1.3 COREDLL export table confirms the eight waveOut
ordinal names below. The read-only phase 2 observations are preserved here.

## 1. Package

| Item | Value |
|---|---|
| File | firmwares/gps-carminat-com/upgrade.lgu |
| SHA-256 | 090ffaef5c4047a1bcd6c9a0114c4e8569e63513a11088c532c5b0f609aeb568 (matches user value) |
| Size | 222387531 bytes |
| Magic | ULC2 |
| Header u32 @0x04 / @0x08 | 7 / 1024 |
| Header length @0x0c | 222387531 (= file size) |
| Header CRC32 @0x18 | 41ac486b = CRC32 of the stored payload (0x400..EOF, AFTER XOR) |
| Label @0x2a0 (UTF-16) | *MEDIA-NAV2* |
| Content/version @0x2dc (UTF-16) | 9.1.3 |
| Time @0x3f4 | 1520550771 = 2018-03-08 23:12:51 UTC |
| Entries | 6885 files, all ZIP CRCs OK (manifest: extracted/913-gpscarminat.MANIFEST.sha256) |

Note: MediaNavMods dir2lgu.cpp writes the CRC of the ZIP BEFORE XOR into 0x18. The original LG
package stores the CRC of the payload AFTER XOR (verified). Our builder will follow the original.

Top level of the payload (`upgrade/`): booter_standalone.bin, firmware.hex, ulc_dab_bc_LGe.bin,
ulc_dab_uc_LGe.bin, `Storage Card/NK.bin`, `Storage Card/System/...` (6772 files recursively incl. Blue.exe,
UpgradeManager.exe, MicomManager.exe, Version_Info.txt), `Storage Card4/NNG/...` (108 files).

Version_Info.txt: 5 bytes ASCII "9.1.3", no newline, no BOM.

## 2. Blue.exe 9.1.3

| Item | Value |
|---|---|
| SHA-256 | 533bc46cd301437b88fc3beda9cc71b2bb95319ff21356e77af58e56500d4164 |
| Size | 1148416 |
| Machine | 0x166 (MIPS R4000, little-endian), ImageBase 0x10000, no relocations |
| TimeDateStamp | 1498091666 (2017-06-22) |
| PE CheckSum field | 0x00000000 (a computed value would be 0x127e36) |
| Differs from 7.0.5.MD | yes (7.0.5.MD: 5e659f51...) |

waveOut imports (COREDLL by ordinal; names via the MAX ordinal map taken from the 7.0.5.MD
coredll - assumption, not yet cross-checked against the 9.1.3 NK image):
Pause 388, PrepareHeader 385, Open 399, Close 384, UnprepareHeader 386, Reset 390,
Restart 389, Write 387. Import thunks at 0x8a21c (Pause) ... 0x8a2cc (Write).

### WinPlay logic - same structure as 7.0.5.MD, shifted

Function bounds from .pdata (MIPS RUNTIME_FUNCTION entries).

| Function / site | 9.1.3 VA (file off) | 7.0.5.MD (MAX docs) |
|---|---|---|
| Open: 25 WAVEHDRs, stride 0x6400 (25600), loop `sltiu 0x19`; logs 0x9c400 = 640000 | func 0x26970..0x26d58, loop 0x26c8c..0x26cbc | Open 0x266a4 (+0x2cc) |
| Callback: WOM_DONE 0x3bd, pending-- ; at 0: flag 0x338 = 0 + waveOutPause | func 0x266cc..0x2681c, 0x2673c / Pause 0x267ac | 0x26400 (+0x2cc) |
| Process: submit only if acc > 20480: `sltiu t1,t1,0x5001` | func 0x27110..0x273f0, 0x27254 (0x16654) bytes 01 50 29 2d | 0x26e14 (+0x2fc), 0x26f58 |
| waveOutWrite | 0x272c8 | |
| Restart gate `sltiu t2,t1,0xb` (pending < 11 -> skip) | **0x2730c (0x1670c) bytes 0b 00 2a 2d** | 0x27010 |
| waveOutRestart, then flag 0x338 = 1 | 0x2733c | 0x27040 |

Offset delta versus 7.0.5.MD: +0x2cc (open, callback), +0x2fc (process routine).
The 640000-byte pool size was only seen as a logged constant; the allocation itself was not traced.
"5001" in the MAX notes is hexadecimal (0x5001 = 20481).

Uniqueness: the 4-byte pattern `0b 00 2a 2d` occurs exactly once in the file (0x1670c);
`01 50 29 2d` exactly once (0x16654).

Patch candidate: one byte at file offset 0x1670c: 0x0b -> 0x05 (variant BT5) or 0x03 (BT3).
Arithmetic start reserve (PCM model, not measured): 11 x 20481 B = 225291 B = 1.28 s @44.1k stereo,
1.17 s @48k; with 5: 0.58 / 0.53 s; with 3: 0.35 / 0.32 s.

## 3. UpgradeManager.exe 9.1.3 (differs from 7.0.5.MD: 9e0c1ffa... vs 4d6ffa36...)

Version check, function 0x18bfc..0x190cc (.pdata):
- Reads `\Storage Card\system\Version_Info.txt` (ASCII, converted to UTF-16, max 0x103 chars).
- Reads 0x7f8 header bytes of the package; requires label == "*MEDIA-NAV2*" (wcscmp),
  magic "ULC2", u32@4 == 7, u32@8 == 0x400.
- Copies 0x28 bytes (40 bytes = 19 chars + NUL) of the content field to a buffer.
- `wcscmp(new, current)`: 0 -> "CUR and NEW versions are same" (nothing);
  > 0 -> "New version detected" (sets upgrade flag); < 0 -> "Old version detected" (no flag).
  Lexical comparison, as found by MAX for 7.0.5.MD.
- Special cases bypass the normal compare: content "nng_content", "nng_restore",
  "nng_restore_demo" and paths \MD\upgrade_root.lgu, \MD\navigation_restore*.lgu (not analyzed).
- If Version_Info.txt is missing ("No Version Info"), the flag path is taken regardless (inference
  from control flow, not tested).

Post-extraction stage, function 0x187dc..0x18bfc (.pdata):
- booter_standalone.bin: only if present in SC3; otherwise log "BootLoader Upgrade File is not
  found" and continue.
- NK.bin: only if present ("NK.bin exists in SC3"); then old NK.bin is copied to NA.bin and replaced.
- UpgradeManager.exe: if present, self-replacement (old kept as OLD_UpgradeManager.exe).
- DAB: only if both ulc_dab_*.bin present; otherwise log and continue.
- MICOM: "Start MICOM Firmware upgrade", FindWindow("MgrMcm"), then PostMessage(0x8064,
  0xc70300, 0x1234) **unconditionally** - no check for firmware.hex in this function.
  Same pattern MAX found in 7.0.5.MD. Consequence: a package without firmware.hex still starts
  the MICOM route. MicomManager 9.1.3 (hash differs from 7.0.5.MD) not yet analyzed.

Not yet analyzed for 9.1.3 (open): copy helper result checks, marker handling
(filecopy_success.bin, scan_done_flag.bin), which partition "Storage Card Format" formats,
handling of Storage Card4/NNG when absent.

## 4. Assessment
- A unique one-byte patch is possible: offset 0x1670c, 0x0b -> 0x05 or 0x03.
- The original PE checksum field is zero. This alone does not establish which integrity checks run on the unit.
- Version strings: "9.1.3.BT5" > "9.1.3" lexically. A rollback package needs a string greater
  than the patch package (e.g. a monotonically increasing suffix).

Tools used (own, read-only): tools/lgu.py, tools/pe_imports.py, tools/mips_scan.py.
