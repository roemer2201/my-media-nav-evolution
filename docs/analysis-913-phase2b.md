# Phase 2b - Install flow, recovery, rollback and repack (9.1.3, read-only)

Date: 2026-12-09. Static analysis only; no firmware code was executed, nothing was installed.
Binaries: UpgradeManager.exe 9.1.3 (SHA-256 9e0c1ffa...), MicomManager.exe 9.1.3 and Blue.exe 9.1.3
from the gps-carminat.com package (see [analysis-913-phase2.md](analysis-913-phase2.md)).
Addresses are virtual addresses (ImageBase 0x10000). Function bounds come from .pdata.

Labels used below: **verified** = read directly from the code or data; **inferred** = follows from
the code but depends on runtime behaviour that was not observed.

The structure matches what the MediaNav-to-Evolution-Upgrade project (MAXmade) documented for
7.0.5.MD (analysis/updater-recovery-contracts.md, boot-update-contracts.md); addresses differ.

## 1. Install flow of a normal `\MD\upgrade.lgu` (USB stick root)

### 1.1 Detection and version check (verified)
- 0x18bfc (SearchUpgradeFiles) returns 1 for a valid package with a greater content string
  (see phase 2). The caller (0x16e3c, USB insert path) then sets the global DetectFileType
  (VA 0x4a85c) to -1 (store at 0x171cc; the start-up path does the same at 0x17ccc).
- The special `\MD\...` files (navigation_restore*, upgrade_root.lgu, update_checksum.md5 +
  CodeChecker/Synctool) are separate navigation paths and are not taken for upgrade.lgu.

### 1.2 Extraction stage, function 0x16ba0 (verified, partition mapping inferred)
- DetectFileType -1: `FormatPartition(2, 0, 0)` (0x16c14 -> 0x16cec), then extraction 0x1abd4.
- Value 0: no format. Values 8..12: delete `\Storage Card4\NNG\license`. Other values: close
  NAVI, format partitions 3 and 1 (navigation restore types).
- 0x1b838 formats by index on `DSK1:`. Index mapping **inferred** from usage: 1 = Storage Card2
  (it is backed up to `\Storage Card3\TFAT` before format 1 and restored afterwards), 2 = Storage
  Card3 (staging, formatted before extraction into it), 3 = Storage Card4 (NNG). Index 0 is never
  formatted by this code.
- Consequence: a normal upgrade.lgu does **not** format the system partition (`\Storage Card`,
  holding NK.bin and System) nor the navigation partition.
- Extraction 0x1abd4 unzips to `\Storage Card3\upgrade\`. Only after "File Extract Successfully"
  it creates the zero-byte marker `\Storage Card3\upgrade\filecopy_success.bin` (0x1b024/0x1b034).
  ZIP member CRCs are checked by the inflate code (zlib strings "incorrect data check" etc.).

### 1.3 Firmware stage before the reboot, function 0x187dc (verified)
Order: close Blue and NAVI, then
1. `booter_standalone.bin` only if present (absent in our packages: "not found", continue),
2. `Storage Card\NK.bin` only if present (absent: skipped),
3. `Storage Card\system\UpgradeManager.exe` only if present (absent: skipped),
4. DAB only if both ulc_dab files are present (absent: "DAB Firmware Not found", continue),
5. MICOM: FindWindow("MgrMcm") and PostMessage(0x8064, 0xc70300, 0x1234) **unconditionally**.

MicomManager 9.1.3: command c7 with marker 0x1234 selects `\Storage Card3\upgrade\firmware.hex`
(0x276bc) and calls 0x26764. That function loads the HEX (0x21068) and sends command 5 to the
MICOM whether the load succeeded or not (0x26844..0x26860); there is no version comparison on
the CE side. Same pattern as in 7.0.5.MD, where MAX traced that a missing HEX leads to a frame of
1024 zero bytes. **Therefore every package must contain the original firmware.hex.** With it,
each installation reflashes the MICOM with the identical image, exactly like the official 9.1.3
update does. Whether the MCU itself skips an identical image is unknown.

### 1.4 Post-reboot stage, PostProcessUpgrade 0x162d8 (verified)
Called at start-up (0x13cc0 in 0x13be4) **before** MicomManager is launched (0x13e58), so Blue.exe
is not running while it is replaced (inferred: Blue is started later by the system).

1. If `\Storage Card3\upgrade` exists but `filecopy_success.bin` does not: delete the whole
   staging directory (0x16994) and stop. Nothing is installed.
2. Otherwise (marker present):
   - NNG files are deleted only if a staged replacement exists (not the case for our packages).
   - Settings partition: if `\Storage Card2\scan_done_flag.bin` exists, format Storage Card2 and
     delete the TFAT backup (0x166dc..0x166ec) - settings are lost in this branch. Otherwise create
     the flag, scan, copy Storage Card2 to `\Storage Card3\TFAT` (0x19758), format Storage Card2,
     move the backup back (0x19990), delete the flag. No step checks a result.
   - Delete `OLD_UpgradeManager.exe`, and the staged firmware.hex and DAB images (already used).
   - DoMoveFile 0x194ac: recursive, for each file `CopyFileW(src, dst, FALSE)` (0x19668), result
     **ignored**, then `DeleteFileW(src)` (0x1968c). Target = same relative path below the root,
     e.g. `upgrade\Storage Card\System\Blue.exe` -> `\Storage Card\System\Blue.exe`. Files in the
     staging root (the marker) go to `\filecopy_success.bin`.
   - Finally the staging directory is deleted recursively (0x16994).

### 1.5 Consequences for our package (variant B-min, see section 5)
| Interruption point | Result | Label |
|---|---|---|
| During download/extraction | no marker; next boot deletes staging; nothing changed | verified |
| During MICOM flash | same risk as the official 9.1.3 update; MCU recovery behaviour unknown | open |
| During Storage Card2 backup/format/restore | settings (e.g. pairings, presets) may be reset; system files untouched | verified (control flow) |
| During copy of Blue.exe | Blue.exe may be incomplete -> Bluetooth broken; marker still staged, so the next boot repeats the move with the still-present source | inferred |
| After Blue.exe, before Version_Info.txt | new Blue.exe, old version string; package is offered again | inferred |

Copy order follows the FAT directory order of the staging folder, which is very likely the
extraction order = ZIP member order (inferred, not measured). Our builder writes Blue.exe before
Version_Info.txt, and the marker is created after extraction, so it is enumerated last.

## 2. USB recovery
- UpgradeManager.exe, MicomManager.exe, NK.bin and the boot loader are not touched by our
  packages. The update path (USB insert -> 0x16e3c) runs inside UpgradeManager and does not
  depend on Blue.exe. **Inferred:** if the patched Blue.exe misbehaves or crashes, the rollback
  package can still be installed from USB the same way.
- No independent system recovery path was found in 9.1.3 for the System folder (the `\MD\`
  special files only restore navigation). If UpgradeManager or the OS were damaged, there is no
  known USB recovery - which is why our packages never contain them.
- There is no way to read files back from the unit; success can only be judged by behaviour and
  by the version string shown by the unit (if it displays Version_Info.txt - not verified).

## 3. Rollback
Rollback package: `upgrade/Storage Card/System/Blue.exe` (original), `.../Version_Info.txt`
(original, "9.1.3"), `upgrade/firmware.hex` (original), header content e.g. "9.1.3.X02".
- Accepted because "9.1.3.X02" > "9.1.3.X01" (wcscmp). Verified.
- After installation Blue.exe and Version_Info.txt are copies of the original files, i.e.
  byte-identical **if CopyFileW succeeds** (not checked by the updater). The unit then reports
  "9.1.3" again.
- Not reverted, same as after any official update: Storage Card2 backup/format/restore, MICOM
  reflash with the same image, marker file in the root, OLD_UpgradeManager.exe deleted.
- Precondition: the original files in the package must be identical to those on the unit.
  They come from the third-party gps-carminat.com download; identity with the unit's files can
  only be assumed if the unit runs exactly this 9.1.3 build. **Open.**

## 4. Repack round-trip (tools/lgu_build.py)
| Check | Result |
|---|---|
| Parse payload ZIP (6885 members) and re-serialize with own writer | identical bytes |
| Re-XOR and re-wrap with the original header | identical file, SHA-256 090ffaef...aeb568 |
| Own ZipCrypto: decrypt + inflate + re-encrypt all 6773 members under `Storage Card/System/` and firmware.hex | all identical ciphertext, all CRCs OK |
| Encryption header check byte | CRC high byte in all 6773 (no data descriptors) |
| Fresh build (new deflate, random enc. headers, content "9.1.3.TEST") of Blue.exe + Version_Info.txt + firmware.hex, read back with Python zipfile (independent ZipCrypto) | header fields and contents OK |
| Same fresh build for the whole System folder (6772 members, 120.9 MB) | OK |

ZIP facts of the original: no directory entries, no data descriptors, no comment, all members
encrypted (flag 1), method 8 (6400) or 0 (485; e.g. Version_Info.txt), extra field 36 bytes.
Header: copied from the original; changed fields 0x0c (length), 0x18 (CRC32 of the XORed payload),
0x2dc (content, 0x28 bytes, zero-padded), 0x3f4 (time) - the same fields MediaNavMods dir2lgu sets,
except that dir2lgu stores the CRC before XOR.

## 5. Package scope - proposal "B-min"
Section 1 shows that only files present in the package are written, and that nothing formats
the system partition. A package with only three members is therefore sufficient:

    upgrade/firmware.hex                          (original; required, see 1.3)
    upgrade/Storage Card/System/Blue.exe          (patched / original)
    upgrade/Storage Card/System/Version_Info.txt  ("9.1.3.X01" / "9.1.3")

Compared with the earlier decision (complete System folder), B-min writes 2 files instead of
about 6770, so a silent copy failure can only affect Blue.exe and Version_Info.txt. Decision is
the owner's.

## 6. Patch value 5 or 3
- The threshold is used exactly once (0x2730c, `sltiu t2, t1, 0xb`, pending count = byte at +5);
  the pool size 25 (0x19) is used separately and is unchanged.
- Underrun behaviour (from phase 2): when the pending count reaches 0 the callback pauses
  waveOut and clears flag 0x338; playback restarts when the threshold is reached again. A lower
  threshold therefore cannot block playback; the worst case is audible dropouts (re-buffering)
  when Bluetooth data arrives unevenly. This is inferred from the code, not measured.
- Start reserve (PCM model): 11 -> 1.17-1.28 s, 5 -> 0.53-0.58 s, 3 -> 0.32-0.35 s.
- Every installation includes a MICOM reflash and a Storage Card2 cycle, so the number of
  installations should be kept small. Recommendation: **one package with 5**; build 3 only if 5
  is stable and still too slow.

## 7. Open points needing the owner
1. Exact software version on the unit (must be this 9.1.3 build for sections 1-3 to apply).
2. Availability of an official 9.1.3 upgrade.lgu (to compare hashes with the third-party copy).
3. Decision B-min vs complete System folder; decision 5 vs 3.

Tools added: `tools/fsum.py` (function summaries: string refs, IAT calls, calls),
`tools/lgu_build.py` (ZIP/LGU writer, round-trip and self-test; writes no package yet).
