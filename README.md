# my-media-nav-evolution

Tools and notes for modifying the software of a **Dacia Media Nav Evolution (first generation,
software 9.1.3)**: Windows CE 6.0, MIPS32 little-endian, LG, update packages `upgrade.lgu` (ULC2).

First goal: reduce the Bluetooth music (A2DP) start delay. Blue.exe waits until 11 audio buffers
of about 20 KB are queued before it starts playback (about 1.2-1.3 s), and it rebuilds this
reserve after every pause or track change. A one-byte change of that threshold is the planned patch.

**Status:** analysis done, patch package X01 (BT5) and rollback X02 built offline, nothing installed on the car yet. Every step that touches the unit
needs explicit approval.

## Documentation
- [docs/plan.md](docs/plan.md) - phases, decisions, way back to the original software, open points
- [docs/analysis-913-phase2.md](docs/analysis-913-phase2.md) - analysis of the 9.1.3 package:
  LGU format, Blue.exe buffer logic with addresses, UpgradeManager version check and payload handling
- [docs/analysis-913-phase2b.md](docs/analysis-913-phase2b.md) - install flow, formatting, markers,
  USB recovery, rollback, repack round-trip, choice of the patch value
- [docs/packages-x01-x02.md](docs/packages-x01-x02.md) - patch package X01 (BT5) and rollback X02:
  inputs, hashes, verification, test protocol draft

## Tools (`tools/`)
All tools are read-only and static; they never execute firmware code. ASCII only.

| Tool | Purpose |
|---|---|
| `lgu.py` | `info`, `list`, `extract` for LGU0/ULC2 packages; verifies header length and CRC, writes a SHA-256 manifest |
| `pe_imports.py` | PE imports of WinCE binaries, COREDLL ordinals resolved to names |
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

Example:

```
python3 -I tools/lgu.py info firmwares/.../upgrade.lgu
python3 -I tools/lgu.py extract firmwares/.../upgrade.lgu extracted/913
~/.venvs/medianav/bin/python -I tools/mips_scan.py ".../Blue.exe" dis 0x27300 20
```

## Not in this repository
No firmware files, no extracted firmware content, no third-party code. Firmware and third-party
projects are kept in separate directories outside the repository.

## Credits
The buffer analysis builds on the work of the MediaNav-to-Evolution-Upgrade project (MAXmade,
GPL-3.0) for 7.0.5.MD, and the LGU format description on MediaNavMods (EvoTech).
