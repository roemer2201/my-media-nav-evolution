# Media Nav Evolution lab handoff, 2027-01-01

## Start here

Fetch origin and check the current branch, active PRs and their CI
before relying on this snapshot. Main at `bf4607f` contains #22 through
#27, followed by these merge commits in order. Branches were retained.

| PR | Tested head | Merge | Scope |
|---|---|---|---|
| [33](https://github.com/roemer2201/my-media-nav-evolution/pull/33) | 9db334b | 3a39595 | ISO long names and concurrent conversion |
| [28](https://github.com/roemer2201/my-media-nav-evolution/pull/28) | d622763 | 1af3202 | DOOM launcher for the PC, removed again in the queue below |
| [29](https://github.com/roemer2201/my-media-nav-evolution/pull/29) | 558b89e | b0f2312 | USB write regions |
| [30](https://github.com/roemer2201/my-media-nav-evolution/pull/30) | f3f9ba6 | 918d061 | Passive LG resume trace |
| [31](https://github.com/roemer2201/my-media-nav-evolution/pull/31) | f07bf4f | 20c61af | Bluetooth boundary probes |
| [32](https://github.com/roemer2201/my-media-nav-evolution/pull/32) | c9e778f | bf4607f | Image configurator and FAT short names |

The standing rules for every session are in [AGENTS.md](../AGENTS.md).

## Reviewed and waiting for the merge

Claude reviewed these heads on 2027-01-01 without firmware. They merge
without conflicts in any order and pass the firmware-free suites together.

| PR or branch | Head | Result |
|---|---|---|
| [34](https://github.com/roemer2201/my-media-nav-evolution/pull/34) | 9a84492 | A small Bluetooth pause patch is unsafe on this evidence |
| [35](https://github.com/roemer2201/my-media-nav-evolution/pull/35) | 4df7ed6 | The LG player plays a USB track after an early Media tap |
| [37](https://github.com/roemer2201/my-media-nav-evolution/pull/37) | 374b0f0 | MgrUSB receives both mounts but searches only MD |
| claude/remove-pc-doom | 34bf034 | Removes the PC launcher, no PR yet |

The plans, the working agreement and this handoff are already in main
through [#36](https://github.com/roemer2201/my-media-nav-evolution/pull/36).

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

## Work queue

One item per session, in this order. Each item has its own branch and PR.
Remove an item here when its PR is ready for review.

### 1. Merge the reviewed work

Open a PR for claude/remove-pc-doom. Merge all four privately, run the
complete firmware suites once and the playback check from #35. Then merge
#34, #35, #37 and the DOOM removal with merge commits. Run the suites on
main again. No new features in this session.

### 2. Identify the chip behind firmware.hex

Static analysis of the original `upgrade/firmware.hex`, see the hash in
[the package notes](packages-x01-x02.md). Determine the file format,
record checksums, address ranges, gaps and entropy per range. Look for
a vector table, a plausible instruction set and version strings. Name
the chip family only with evidence. If the content is encrypted or the
architecture stays ambiguous, document that and stop. Do not disassemble
further in this item.

### 3. Find the MICOM replies to open requests

Requires a result from item 2. Locate the serial parser by the known frame
format in `lab/micom.py`: start byte 0xaa, XOR checksum, acknowledgement
0xa6. Follow the command dispatch for the requests that the lab leaves
unanswered, see [the command table](lab.md#micom-after-boot-status). Start
with the one-byte I/O status read at address 0x90. Document layout and
conditions of each reply. Changes to the peer are a later item.

### 4. DOOM on the main CPU: runtime probe

The target is a native Windows CE 6.0 program for the MIPS main CPU, not
for the MICOM and not for the PC. First write a small CE test program
without any game code. In the desktop profile it should draw a changing
320 x 200 image scaled to the 800 x 480 display, read a file from `\MD`,
allocate 16 MiB, read the clock and report touch positions.
`lab/build.py` currently links one C file with at most 32 imports and no
C library. Extend it only as far as the probe needs. Emulator speed says
nothing about the speed of the radio.

### 5. DOOM on the main CPU: title screen

Build a portable engine such as doomgeneric, which needs six small
platform functions. Check its license first. A script fetches a pinned
revision with a known hash into a private cache outside the repository.
Only the platform layer and the build script belong in Git. Use the
owner's IWAD or the free Freedoom data on a private stick image. Success
is the title screen in emulated CE, verified on the guest frame.

### 6. DOOM on the main CPU: playable

Add touch controls and a clean exit, then start it from the LG screen in
the lab. Sound comes last. Installation on the radio is a separate
decision of the owner.

### 7. LG playback window

#35 reached playback with a Media tap on the first home refresh. A tap at
refresh 490 failed. Narrow down the timing window and its cause. Check
separately whether a naturally saved mode 2 survives the next boot.

## Closed questions

- **Bluetooth track change:** no verified PCM boundary. BT5 shortens a full
  48 kHz refill by 640 ms in the model.
- **Bluetooth pause:** the queue count and callback ownership make a small
  reset patch unsafe, see #34.
- **Two sticks:** the later MD event replaces MD2 before the first search,
  see #37. The services CLI keeps one direct stick.
- **USB writes:** the [sync utilities](lab.md#where-the-sync-utilities-write)
  settled within the observed interval.

## Boundaries for every experiment

See [AGENTS.md](../AGENTS.md#limits).
