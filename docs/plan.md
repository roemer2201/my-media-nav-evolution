# Plan, decisions and open points

See the [session handoff](next-session.md) for the reviewed baseline,
open PRs, test commands and next experiments.

## Experiment plans

Keep new plans in `docs/` with descriptive names. Link them here.

- [Bluetooth latency](plan-bluetooth-latency.md)
- [CE audio output](plan-ce-audio.md)
- [Session-only USB writes](plan-usb-session-writes.md)
- [WinPlay stop](plan-winplay-stop.md)
- [Optional Nav menu](plan-nav-menu.md)

## Goal
Reduce the A2DP start buffering in Blue.exe of the Dacia Media Nav Evolution (first generation,
software 9.1.3, WinCE 6.0, MIPS32 LE, LG), so that play/pause and track changes react faster.
Provide a rollback package and a test protocol. On-device recovery is still unverified.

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
- Phase 2b replaced the initial full System folder proposal (variant B) with **B-min**.
  X01 and X02 contain only the original firmware.hex, Blue.exe and Version_Info.txt.
  Threshold **5** (BT5) was selected. BT3 is an option only if BT5 is stable but too slow.
- Version scheme: monotonically increasing suffix, e.g. `9.1.3.X01` (patch, threshold 5),
  `9.1.3.X02` (rollback), `9.1.3.X03` (patch, threshold 3). The updater compares the 40-byte
  UTF-16 content field lexically (wcscmp) against Version_Info.txt; only greater strings are
  installed. Max 19 characters.

## Returning to the original system
Both packages omit the bootloader, NK image and DAB firmware. The CE updater still requests a
MICOM update with the original firmware.hex. Whether the MCU rewrites that image is unknown.
Both runs can also affect settings on Storage Card2.

X02 has a higher header version than X01. Its payload restores the original Blue.exe and
Version_Info.txt ("9.1.3") from the base package. The updater ignores CopyFileW results, so
the displayed version alone cannot confirm that Blue.exe was restored. File identity with the
unit still needs confirmation. See [phase 2b, section 3](analysis-913-phase2b.md#3-rollback).

Caveat: if the rollback package stays on the USB stick, it will be offered again
("9.1.3.X02" > "9.1.3").

## Phase 2b results (2026-12-09)
- The inferred partition mapping points to a staging format (Storage Card3) before extraction
  and a separate settings backup/format/restore cycle (Storage Card2) after reboot.
- Repack: the original package is rebuilt byte-identically by tools/lgu_build.py.

## Open questions
- Which board revision matches this 9.1.3 build? The [MICOM image layout](firmware-hex.md)
  is consistent with several processors.
- Does the Dacia Media Nav Evolution Toolbox offer any system update for v1 ("9.4" forum mention)?
- Exact software version on the unit; availability of an official 9.1.3 package for a hash comparison.
- MCU response when the CE updater requests another flash of the same firmware.hex.
- Which MICOM messages follow the first boot status on real units?
  The [static reply analysis](micom-replies.md) covers the immediate
  responses to the observed requests in scope. Actual input levels and
  delivery timing remain unverified.
- What else does the navigation program require after it starts from Storage Card4?

## USB hub and two sticks (2026-12-31)

The [class 9 experiment](lab.md#usb-hub-probe) reached a hub descriptor
request in the 9.1.3 USB stack. The builder is in USBware.dll. The test
stops there. A separate [desktop hub](lab.md#two-high-speed-sticks-in-explorer)
implements high-speed ports, address routing and periodic interrupt IN.
Explorer opened distinct filesystems as `\MD` and `\MD2`. Keep LG services on
one direct disk. In the [LG comparison](lab.md#two-sticks-during-lg-startup)
both ports saw reads, but the only MP3 observed in MgrUSB followed
port 1. With an empty first disk the second track did not reach the
monitored path. Use the independent [mount comparison](lg-mounts.md)
to distinguish LG notification handling from directory enumeration.
Manual selection and hotplug remain open.

## Bluetooth control and audio timing (2026-12-30)

The [command experiment](lab.md#bluetooth-command-timing) reached the same
AVRCP enqueue points on the original, BT5 and the in-memory BT3 variant.
At 48 kHz, BT3 ran dry during a simulated 350 ms gap. BT5 survived that
gap but ran dry at 600 ms. A synthetic [stream suspension](lab.md#incoming-stream-suspension)
reached the real Blue.exe handler. It posted 0x3070901 and left the
pending buffers intact. The [AppMain receiver](lab.md#deliver-the-notification-to-appmain)
returned without issuing a command under either tested flag. A manual
drain led to waveOutPause at zero. Check concurrent events and the
phone round trip before predicting audible pause latency.

[WinPlay stop controls](lab.md#which-messages-stop-winplay) verified
two operation-5 paths. The isolated pause and track commands kept the
headers queued. The lab-only discard also had to clear partial PCM.
[Start and callback probes](lab.md#is-an-avdtp-start-a-reliable-track-boundary)
show a conditional operation-5 route. The [stereo probe](lab.md#track-change-notification-and-two-stereo-markers)
confirms AVRCP event 2 reaches Blue.exe. Old frames survived the event.
A logical track change still has no verified PCM timing boundary.
The [accepted Suspend simulation](lab.md#pause-after-an-accepted-suspend)
traced the callback lock, a partial block outside it and both false
drain and post-reopen duplicate cases. Do not ship a small reset patch.
Investigate thread retirement, driver unprepare behavior and producer
synchronization. BT5 changes refill only. No package or device test.

## Local image configuration

The [image configurator](lab.md#image-configurator) selects CE samples
and extra files separately from host launch flags. Preview estimates
per-volume usage. The builder checks actual FAT free space before
publishing a private MMC. Physical partition sizes remain unknown.

## ISO conversion (2026-12-29)

The [USB window startup](lab.md#usb-media-and-sound) now reports progress
while preparing an ISO. The FAT writer still slows down in large directories.
Keep the existing filename and size checks when optimizing it.

## LG media (2026-12-31)

The [MgrUSB experiment](lab.md#lg-media-indexing) confirmed discovery,
two opens of a generated MP3, a successful read and the indexing-complete
path in 9.1.3. The [virtual resume test](lab.md#missing-virtual-resume)
observed virtual pause but no matching AppMain 0x6f. A separate
MgrUSB dispatcher fixture reached the graph call with 0x6f.
The [passive trace](lab.md#passive-appmain-source-trace) saw initial
mode 1 and a cleared saved source on both boots of one private MMC.
The [mode stack trace](lab.md#where-the-initial-mode-comes-from)
shows a missing MgrSys.cfg, fallback to mode 1 and a later Media push
of 2 without a save. Static code ties persistence to ACC off and
filters USB by insertion at boot. The [first home refresh](lab.md#natural-lg-resume-on-the-first-home-refresh)
test reproduced a natural Run and 178560 frames of verified USB tone
twice. Determine the timing window and verify a natural save and
reload separately. Do not inject messages or settings.

## Lab update (2026-12-29)

The [launcher test](lab.md#trace-the-lg-launcher) follows the normal 9.1.3
startup path through ULC to the entry point of UpgradeManager. In separate
Explorer runs, AppMain and nngnavi reached their entry points. Explorer
responded to Back in both runs. The navigation map remains unverified.

The [services test](lab.md#trace-lg-services) now delivers UART1 transmit
interrupts. UpgradeManager can finish writing to COM2 and start MicomManager.
The manager creates its own configuration and backup on an empty Storage
Card2. Both files reopen on a second boot in the same private session.
By default COM2 receives no replies and AppMain is absent at the test deadline.

The make targets accept an explicit MICOM profile and a window setting.
Raw COM2 recording still requires the command-line option for each run.

The [optional MICOM experiment](lab.md#optional-micom-experiment) reached
the English six-tile LG home screen via ULC without launching AppMain from
Explorer. Acknowledgements alone did not reach AppMain. The successful run
used one synthetic acknowledgement and boot status, private volatile NOR,
COM4 interrupts and an idle UART0. The boot-status handler, CreateProcessW
return, AppMain entry and guest display have separate checks. Subsequent
commands still time out. A simulated tap opened Audio Settings. The guest
later displayed an [Authentication key prompt](lab.md#authentication-key-prompt).
The [no-input comparison](lab.md#who-does-what-before-input) traced
timer 2 and the launch to MicomManager. CodeChecker created a full-screen
window and drew the UI in both boot modes. AppMain's earlier window lookup
found no instance. A CE device handle, a window message and a COM2 transfer
are separate observations. The physical authorization state and the
component responsible for validating input remain unknown. The prompt was
left unanswered. Compare startup timing with a passive log from a compatible
unit if available, without collecting credentials or device payloads.

### MICOM after boot status

The [post-boot call table](lab.md#micom-after-boot-status) separates
event acknowledgements from reads that require payloads. The optional
`boot-poll` experiment acknowledges only the periodic empty command 255
after the boot handler runs. The same LG menu appeared with fewer timeouts.
[Manager 9 I/O status](lab.md#manager-9-io-status-read) now has a passive
request counter and code evidence for the illumination and ignition flags.
Establish the remaining bits and their source before modeling a reply.
Write effects and physical responses remain unverified.

### USB write policy

[Private USB writes](lab.md#session-only-usb-writes) are opt-in. The
9.1.3 LG startup and MP3 indexing control observed no writes. Explorer
launches of both NNG sync utilities caused writes on an empty stick.
The [extended sector audit](lab.md#where-the-sync-utilities-write) distinguishes
FAT copies, reachable directories and other data-area writes. Both utilities
settled within the extended observation window on a blank stick. A full
map update and exact historical file attribution remain open.
Keep all source images read-only.

### Timer and storage checks

The [interrupt tests](lab.md#interrupt-scheduling-and-mmc-status) reproduce
RTC starvation under continuous COM2 and MMC load. Limit repeated peripheral
interrupts and keep deferred USB requests eligible. Verify all nine-slot
windows under contention for COM2. COM4 participates in the same scheduler.
The joint regression includes touch, both MMC sources and USB, with a
separate sustained DMA run. The [LG boot test](lab.md#optional-micom-experiment)
connects a read-only stick when MicomManager handles boot status in
both `boot` and `boot-poll`.
The [reset control](lab.md#alignment-fault-with-the-stick-present-at-reset)
traced the bad exfat.dll pointer to an au16550.dll decrement on memory
reused by fsdmgr.dll. Investigate the serial context lifetime.
[AppMain dispatched the Settings tap](lab.md#settings-message-timing).
Release dispatch took longer with USB and overlapped display work.
Identify the target window. With a stick attached, two samples reached the
driver but the expected Audio Settings screen was absent at the comparison
point. Investigate guest input readiness. Separate sections cover media
indexing and guest audio.
Recheck translations after DMA in memory
and fault callbacks. The strict clock alternation control passed on both
library versions, leaving the historical native crash unexplained.
DMA completion now preserves command ready until acknowledged. The lost
status bit was reproduced in a synthetic transfer only. Compare the model
with hardware timing if a passive trace becomes available.

## Native CE runtime probe (2027-01-01)

The [MIPS probe](lab.md#native-ce-runtime-probe) ran from a private FAT32
stick in the 9.1.3 desktop. CE scaled a changing image, read the stick,
checked 16 MiB page by page and reported clock values and touch coordinates.
The tick counter advanced while local time stayed at noon in the samples.
The result covers the emulated desktop only. No engine, game data or
device installation was needed.

## Native CE game (2027-01-02)

The [CE port](lab.md#native-ce-game) shows the title in the 9.1.3 desktop.
The single-player program passes a self test on the emulated MIPS CPU
without firmware. Next come a run under the CE kernel, the start from the
LG screen and sound effects, see the [work queue](next-session.md#work-queue).
Installation on the radio is a separate decision of the owner.

## Guest audio (2026-12-30)

The optional [I2S monitor](lab.md#guest-i2s-audio) received a 48 kHz
waveOut test and a 44.1 kHz MP3 decoded by CE DirectShow from USB on
9.1.3. Both passed with the SDL dummy output. The 44.1 kHz conversion
now keeps its fractional position between DMA buffers. Check physical speakers
and continuity on a host with audio. The [LG player](lab.md#lg-player-comparison)
prepared the file and completed indexing. The first call from 0x13204
passes a constant that skips Run, before the Media tap. A local USB
route ACK alone did not start playback. The early Media tap described
above worked with the original boot-poll model.

## Optional Nav menu (2026-12-30)

The [lab window menu](lab.md#optional-nav-menu) preserves navigation,
runs Farbjagd separately and reports selected counters from the paused
board. The original warning appeared after choosing Navigation. A device
launcher, physical inventory and a working map are outside this result.

## Lab update (2026-12-28)

The guest TLB refill handler now services the mapped store after OEMInit.
The [desktop profile](lab.md#boot-the-windows-ce-desktop) reaches Windows CE
Explorer and can open a read-only USB stick. The virtual buttons control the
emulator display and host player. The [internal MMC model](lab.md#internal-storage)
also mounts four FAT32 partitions in Explorer. Guest writes to the internal
image are discarded at shutdown. No firmware or hardware was modified.

## Lab update (2026-12-27)

The lab reads COREDLL exports from the documented 9.1.3 NK.bin and checks the
ordinals it uses. The [lab guide](lab.md) explains how to use this verified
map with `tools/pe_imports.py`. Phase 5 remains open.
