# Media Nav Evolution lab handoff, 2026-12-31

## Start here

Fetch origin and check the current branch, active PRs and their CI
before relying on this snapshot. Main at `bf4607f` contains #22 through
#27, followed by these merge commits in order. Branches were retained.

| PR | Tested head | Merge | Scope |
|---|---|---|---|
| [33](https://github.com/roemer2201/my-media-nav-evolution/pull/33) | 9db334b | 3a39595 | ISO long names and concurrent conversion |
| [28](https://github.com/roemer2201/my-media-nav-evolution/pull/28) | d622763 | 1af3202 | Optional host launcher and audio pause tests |
| [29](https://github.com/roemer2201/my-media-nav-evolution/pull/29) | 558b89e | b0f2312 | USB write regions |
| [30](https://github.com/roemer2201/my-media-nav-evolution/pull/30) | f3f9ba6 | 918d061 | Passive LG resume trace |
| [31](https://github.com/roemer2201/my-media-nav-evolution/pull/31) | f07bf4f | 20c61af | Bluetooth boundary probes |
| [32](https://github.com/roemer2201/my-media-nav-evolution/pull/32) | c9e778f | bf4607f | Image configurator and FAT short names |

Keep follow-ups separate from the current main. Claude reviews the new
PRs before any future authorized merge. Check CI at the actual heads,
merge privately in a fresh worktree, and repeat the firmware tests.
Never publish the integration merge. Keep [new plans](plan.md#experiment-plans)
under `docs/`. State the firmware coverage and limitations in each PR.

## Reproduce the baseline

Use a Linux checkout and the local full 9.1.3 files. See
[internal storage](lab.md#internal-storage) to prepare a new private MMC
if needed. Set ROOT to the absolute path of the extracted upgrade
directory and MMC to an absolute path of the corresponding image.
Install FFmpeg for the MP3 regression. From the repository root run

```sh
git rev-parse HEAD
make -C lab check smoke check-board
MEDIANAV_LAB_TEST_IMAGE="${ROOT}/Storage Card" \
  MEDIANAV_LAB_TEST_STORAGE="${MMC}" make -C lab check check-board
```

Record skips separately. The six reviewed heads passed CI. The private
merge matched main tree `820d64c`. With firmware, all 17 tool, 179 lab
and 35 board tests passed on that tree. Without firmware the optional
3 lab and 16 board cases skipped. Smoke passed. No device was used.

- An Explorer probe enumerated and checked the lengths and checksums
  of three distinct generated tracks, `LIED 1.MP3`, `LIED1.MP3` and
  `Lied 2.mp3`. On the three-track ISO MgrUSB reached 0x13c98 for
  each matching name and indexing completion at tick 169248.
- The [configurator](lab.md#image-configurator) built all four samples
  with a 2 MiB reserve, Nav, guest audio, a test USB disk and private
  writes. Its unmodified launch command reached LG home at tick 146496.
  Capacity estimates refer to the synthetic lab partitions.
- The combined window test used `--usb-session-writes`,
  `--usb-write-regions`, `--lg-resume-trace`, `--guest-audio` and
  `--nav-menu`. LG reached home, the Media tap produced two CE samples
  and the source digest was unchanged. No writes, graph Run or PCM
  were observed through refresh 3200. SDL used dummy drivers.
- The optional host game launcher was covered by tests. No game data,
  game performance, speaker output or physical partition sizes were verified.

## Follow-ups for review

### 1. Bluetooth pause only

[PR #34](https://github.com/roemer2201/my-media-nav-evolution/pull/34)
runs `blue-timing` at 44100 or 48000 Hz with the accepted Suspend as
the only proposed discard trigger. Recheck the late duplicate before
drain and after address reuse, the early PCM gate and the driver return
policy during reopen. Pending zero is insufficient.

The media and Suspend handlers share the APP dispatcher. Compare
`media_dispatch` (pre-decoder release in state 2) with the direct PCM
tests. Treat `forced_preemption` and `full_ring` as stress controls.
Before proposing a patch, establish whether a second producer can
run during the dispatch and whether the driver can return an old
header after the callback thread retires. BT5 shortened a full
48 kHz refill by 640.125 ms in the model. The running queue can
still grow past five headers. No reliable track boundary was found.

### 2. LG playback

[PR #35](https://github.com/roemer2201/my-media-nav-evolution/pull/35)
tracks the source stack. AppMain used default mode 1 twice after failing
to open MgrSys.cfg. Selecting Media appended 2 after initialization.
With the full directory, confirm MicomManager appears in the
trace's `programs` list. Distinguish an attempted notification,
AppMain dispatch, the save call and a successful file write. Check
the ACC-off path and the separate procPowerOff path, whose USB
save requires active search. For naturally saved state, verify
that mode 2 is restored and survives USB filtering on a later boot.
Do not inject messages, fabricate settings or answer the dialog.
Require a natural graph Run followed by actual PCM for playback.

### 3. USB observations

The [sync utility comparison](lab.md#where-the-sync-utilities-write)
found 8396 and 11 completed writes through refresh 20000. Activity
settled in the observed interval. A completed map update was not
established. Keep only counters and never collect file data.

### 4. Keep two-stick testing isolated

#25 documents a local hub attached at the LG boot-status event. The
normal services CLI still takes a direct stick. Swapping the two tracks
changed the observed file size with port 1. An empty first disk did
not produce a track open from port 2. If following up, compare the
manager's mount notifications and directory enumeration for MD and
MD2. Do not infer indexing from CE sector reads alone.

### 5. Exercise the Nav menu

Run on main after building the board library with the baseline commands.

```sh
MEDIANAV_LAB_INPUT="${ROOT}/Storage Card/NK.bin" MEDIANAV_LAB_STORAGE="${MMC}" \
  MEDIANAV_LAB_MICOM=boot-poll MEDIANAV_LAB_WINDOW=1 MEDIANAV_LAB_NAV_MENU=1 \
  make -C lab services
```

Tap Nav on the English home screen. Play all nine Farbjagd targets and
exit. Open Hardware and select the snapshot explicitly. Only selected
lab values go into `kernel.lab_snapshot`. Check that menu gestures add
zero CE samples and that Navigation forwards exactly one down/up pair.
The original warning screen matched the unmodified run. The game uses
the isolated MIPS display backend while CE pauses. For a future native
launcher first verify CE process creation, arguments and return behavior
in a disposable lab session. The current tool reports emulated hardware.

## Boundaries for every experiment

- Leave the Authentication key dialog unanswered. Do not read, guess
  or bypass credentials or emulate a successful authentication.
- Do not install or run anything on a real unit. Phase 5 requires explicit
  approval. Keep raw traffic local and opt-in. Never publish firmware,
  images, extracted files, traces, game data or third-party source.
- Use ASCII in scripts and program code. Support Python 3.9 and 3.12.
  Give every new success or stop condition a firmware-free negative test.
  Preserve existing tests. Keep the lab and plan documents current.
- Use Codex as author and committer via per-command identity. If the
  connector lacks author fields, use the Codex co-author trailer and
  verify the committed identity. Leave personal Git settings unchanged.
