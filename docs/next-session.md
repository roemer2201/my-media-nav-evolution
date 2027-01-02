# Media Nav Evolution lab handoff, 2027-01-02

## Start here

Fetch origin and check the current branch, active PRs and their CI
before relying on this snapshot. Main at `77f82c1` contains #22 through
#38. The merges up to `bf4607f` are listed here, followed by #36, #34,
#35, #37 and #38. Branches were retained.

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

Claude reviewed these branches on 2027-01-02 without CE firmware. They
merge without conflicts in this order. #43 contains the other four.

| PR | Result |
|---|---|
| [39](https://github.com/roemer2201/my-media-nav-evolution/pull/39) | MICOM image layout, processor not identified |
| [40](https://github.com/roemer2201/my-media-nav-evolution/pull/40) | Predicted MICOM replies to the open requests |
| [41](https://github.com/roemer2201/my-media-nav-evolution/pull/41) | Runtime probe on the CE desktop |
| [42](https://github.com/roemer2201/my-media-nav-evolution/pull/42) | Title screen on the CE desktop |
| [43](https://github.com/roemer2201/my-media-nav-evolution/pull/43) | Playable on the emulated CPU, **draft**, not yet run in CE |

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

Run the complete firmware suites once on the combined heads of #39 to
#42, then merge these four in order with merge commits. Leave #43 open.
No new features in this session.

### 6a. DOOM on the main CPU: run the game in CE

Continue on #43. Build the stick with `--self-test`, see
[the game](lab.md#native-ce-game). Boot the desktop profile with the 9.1.3
kernel, open the program from `\MD`, tap **Start**, walk, fire and leave
with **Ende**. Success needs the serial lines `title`, `level loaded`,
`moved` and `exit` in this order, a changing guest picture and the
original Explorer view afterwards. Add this as an optional firmware check
next to the title check of `build_title.py`. Fix only what fails here.

### 6b. DOOM on the main CPU: start from the LG screen

Requires 6a. Find out how AppMain starts the navigation program after the
caution screen and how it reacts when that program ends. Then choose the
smallest way to start the game from the LG screen in a private lab image
and to return to it. Change only the private copy. Keep the normal
navigation available. Record a negative result as well.

### 6c. DOOM on the main CPU: sound effects

Requires 6a. Play effects through `waveOut` as `lab/apps/speaker.c` does.
The engine hooks are empty stubs in `play.c`. Music stays out of scope.

### 7. LG playback window

#35 reached playback with a Media tap on the first home refresh. A tap at
refresh 490 failed. Narrow down the timing window and its cause. Check
separately whether a naturally saved mode 2 survives the next boot.

### 8. Answer the I/O status read

Use the [predicted reply](micom-replies.md#io-status-at-address-0x90) in a
separate, opt-in mode of `lab/micom.py`. The status byte is an input of the
experiment, not a measured value. Compare timeouts, LG startup and playback
with `boot-poll`. The existing modes stay unchanged.

## Closed questions

- **Item 2.** The [static check of firmware.hex](firmware-hex.md) found a
  plausible vector table shared by several processor families. #40 uses a
  decoding hypothesis that fits the serial vectors. The part is unknown.
- **Item 3.** The [MICOM reply analysis](micom-replies.md) traces the
  I/O read at 0x90 and the other requests in scope. The serial vectors
  and register accesses support a conditional decoding despite the
  unresolved part number in [#39](https://github.com/roemer2201/my-media-nav-evolution/pull/39).
  The code query was excluded. The lab peer is unchanged.
- **Bluetooth track change:** no verified PCM boundary. BT5 shortens a full
  48 kHz refill by 640 ms in the model.
- **Bluetooth pause:** the queue count and callback ownership make a small
  reset patch unsafe, see #34.
- **Two sticks:** the later MD event replaces MD2 before the first search,
  see #37. The services CLI keeps one direct stick.
- **USB writes:** the [sync utilities](lab.md#where-the-sync-utilities-write)
  settled within the observed interval.
- **Item 4.** The [native MIPS runtime probe](lab.md#native-ce-runtime-probe)
  ran in the 9.1.3 CE desktop. Image scaling, a file read from `\MD`,
  the 16 MiB page check and touch passed. Guest ticks advanced while
  the sampled local time stayed at noon. No game code or hardware test.
- **Item 5.** The [title path](lab.md#native-ce-game) drew the FreeDM title
  in the 9.1.3 desktop, checked on two guest frames.

## Boundaries for every experiment

See [AGENTS.md](../AGENTS.md#limits).
