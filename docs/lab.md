# Media Nav Evolution lab

See the [session handoff](next-session.md) for the reviewed baseline,
open PRs, test commands and next experiments.

See the [lab plan](lab-plan.md) for the original scope.

Use **desktop** for the Windows CE 6.0 Explorer in the 9.1.3 firmware.
For the LG home screen, see [services with synthetic MICOM](#optional-micom-experiment).
The **bench** runs a shorter kernel trace, two isolated Blue.exe instances
and a C example. **demo** runs the C example alone. Both application tests
use separate MIPS processes with a small subset of CE APIs.

## Run without firmware

From the repository root, use a Linux desktop with GNU Make, Python including
venv/pip and an SDL video backend for interactive use. Tested headlessly on Debian 13 x86-64, Python
3.12. The first run installs the pinned [dependencies](../lab/requirements.txt)
into `lab/.venv` and needs network access. Allow about 500 MB plus compiler
cache. No KVM, root, Windows installation or separate cross-compiler is needed.

```sh
make -C lab demo
```

Tap the presets, +/- or Mute. Exit closes the guest and Esc closes the window.
The frequency and mute flag are local state. There is no RF reception or sound.

![FM dial drawn by the example C program](lab-radio.png)

On a headless machine, `make -C lab smoke` compiles the same PE, sends a tap,
checks 98.4 to 98.5 MHz and exits. `make -C lab check` also runs the existing
offline suite, the loader and compilation tests and the display loop using
SDL's dummy driver. One firmware test is skipped unless explicitly enabled.
GitHub Actions runs `check` and `smoke` without firmware on Python 3.9 and 3.12
for pull requests and pushes to `main`. The 3.12 job also builds the board and
runs its firmware-free tests.

## Boot the Windows CE desktop

Use Linux with the tools above, plus Git, a C compiler and CMake (tested
with 3.31.6). On the first run, Make checks out Unicorn 2.1.4 at
`8028ec436f2d9376525352dd38ed9ed6b9f6be10`, checks that revision, applies
[the MIPS changes](../lab/unicorn-mips.patch) and builds a shared library in
`lab/.venv/board`. Only the board commands use that library. The normal lab
continues to use the pip version. The first build can take several minutes.

Run from the repository root with a trusted copy of the exact 9.1.3 kernel.
Make changes into `lab/`, so use absolute paths. For an extracted file there
is no additional firmware reader to set up.

```sh
NK="/path/to/upgrade/Storage Card/NK.bin"
MEDIANAV_LAB_INPUT="${NK}" make -C lab desktop
```

You can also pass the directory containing `NK.bin` or the full original
`upgrade.lgu`. For the latter, set up the [external LGU reader](#open-the-firmware-bench)
first. The desktop command verifies the package and reads just the NK member.
A partial update such as BT5 or rollback lacks this kernel. The remaining
LGU files do not become guest drives automatically.

```sh
MEDIANAV_LAB_INPUT="/path/to/upgrade.lgu" MEDIANAV_LAB_USB="/path/to/music.img" make -C lab desktop
```

The desktop took about 30 to 60 seconds to appear on the test host after
the build. Click or double-click the 800 x 480 LCD area with the left mouse
button. Allow a few seconds for a folder to open. The emulator sends down
and up samples through the CE touch driver. Dragging is unsupported.
If the guest stops servicing display refreshes for 30 seconds, the interactive
runner stops with a diagnostic. An unchanged picture is fine while timer
interrupts keep the refresh loop running.

### Virtual radio buttons

The strip below the guest display is part of the PC window. Its power
and volume controls follow the [Media Nav Evolution guide](https://cdn.group.renault.com/dac/ch/dacia-new-cars/user-manuals/Media-Nav-Evolution_Guide_DE.pdf).
The playback controls operate a separate SDL player on the PC. No button
sends commands to the MICOM or injects a tap into Windows CE.

| Button | Keyboard | Effect |
|---|---|---|
| Power | F8 | Show the PC clock and pause the player. Press again to resume. CE keeps running. |
| - / + | - / + | Change the player volume by five percentage points and unmute. |
| MUTE | M | Toggle mute while preserving the previous level. |
| PREV | | Play the previous file, wrapping to the last file. |
| PLAY / NEXT | F5 | Play the first MP3 or advance one file in sorted path order. |
| STOP | F6 | Stop and reset the track selection. |
| Close window | Esc | End the session and discard guest RAM. |

### USB media and sound

Select the first image **before startup** with `MEDIANAV_LAB_USB`. Restart to change
it. Open **My Device** and then **MD** in Explorer. The CE USBware driver
enumerates an emulated high-speed mass storage device and reads its sectors.
The host opens the source read-only and never mounts it.

- IMG accepts a FAT32 volume or an MBR with a primary FAT32 partition
  (type 0x0b or 0x0c) using 512-byte sectors.
- A data file with the `.iso` suffix is converted to a temporary FAT32 image
  using Joliet names when available or ISO 9660 names otherwise. Provide enough
  temporary disk space. The conversion allows up to 100,000 entries, files
  smaller than 4 GiB and a 30 GiB size estimate including directory overhead.
  Names invalid on FAT or ambiguous after version removal are rejected.
  Each folder lists valid short upper-case names such as `TRACK1.MP3` first.
  Spaced names such as `LIED 1.MP3` keep their long entries. The workaround
  applies only to conversion threads, even when two conversions overlap.
  Audio CDs and UDF-only images are unsupported. Before the window opens,
  the terminal reports scanning, then the number of converted files and
  directories out of the total. Progress goes to standard error at most
  once per second between entries, plus start and completion. A single
  large file can take longer. Use `--silent` to suppress progress. JSON
  stays on standard output. Conversion time still grows roughly with the square of the number of
  files in a folder. On a test host, 400 small files took 4 seconds and 1,500
  took 49 seconds. Build an image as shown below for larger collections.
- The player reads the same volume independently and decodes one MP3 of up to
  128 MiB at a time through the PC's SDL audio device. Use trusted media only.
  The lab provides no security isolation for image parsing or guest applications.
  If a file cannot be played, PREV and NEXT continue with its neighbors.

Create a new FAT32 image with dosfstools and mtools in a fresh directory
without root access or a mount.

```sh
work="$(mktemp -d "${PWD}/media.XXXXXXXX")" &&
  truncate -s 4G "${work}/music.img" &&
  mkfs.vfat -F 32 -n MUSIC "${work}/music.img" &&
  mcopy -s -i "${work}/music.img" "/path/to/Musik" ::/ &&
  printf '%s\n' "${work}/music.img"
```

On 2026-12-28, simulated double-clicks opened `\MD\Musik` and exposed
`Test 1.mp3` from a Joliet ISO. The player loaded a silent test MP3 and
passed playback, volume, mute, standby, previous and stop checks with dummy
SDL video and audio. For CE playback see [guest I2S audio](#guest-i2s-audio).

#### Session-only USB writes

The default remains write-protected. Opt in with `--usb-session-writes`
or the environment setting below. Use `--no-usb-session-writes` to
override the environment. The switch requires a primary disk and applies
to each connected disk independently, including both ports in Explorer.

```sh
MEDIANAV_LAB_INPUT="${ROOT}/Storage Card/NK.bin" MEDIANAV_LAB_STORAGE="${MMC}" \
  MEDIANAV_LAB_USB="/absolute/path/to/stick.img" MEDIANAV_LAB_USB_SESSION_WRITES=1 \
  make -C lab desktop
```

The source descriptor stays read-only. Each connection gets a private
copy-on-write mapping of the IMG or disposable FAT projection of an ISO.
CE sees its changes until exit. The host preview still reads the original
projection. The model accepts WRITE(10) only after validating direction,
length and bounds and receiving the entire payload. Reset drops unfinished
commands and keeps completed sectors in this session. A new session
starts from the source. Modified pages cost host memory.

In `kernel.usb` and per port in `kernel.usb_hub.ports`, `read_only`
describes the guest view. `write_commands` counts attempted SCSI write
commands including rejected and interrupted ones. `writes_completed`
counts nonempty writes committed to the private view. `sectors_written`
counts 512-byte sectors including repeats. These are bus counters, not
process attribution or a count of distinct files.

**9.1.3 observations.** On a fresh session with one generated MP3 using
`services --micom boot-poll`, there were zero write requests at LG home,
the file-size return at 0x19120, the MgrUSB indexing-complete path at
0x1f324 and the last sample at tick 230304. There were 1152 sectors read.
A separate CE test program creating a directory in `\MD` completed four
writes. Its new directory was visible in the private image. The source
hash stayed unchanged.

**Map utility controls.** In separate CE Explorer boots with an empty
64 MiB FAT32 stick, open My Device, Storage Card4, NNG and the indicated
program. No update media or physical unit was used. Match the first 128
executing bytes at each entry against its local PE before attributing
startup. Stop counting at desktop refresh 7100.

| Original executable | Entry | Entry tick | Completed writes / sectors |
|---|---|---:|---:|
| `synctool/synctool.exe` | 0x46b6f0 | 220014 | 1618 / 1618 |
| `synctool_update.exe` | 0x203f0 | 183308 | 11 / 11 |

An instrumented repeat of the first program saw no writes before its
double tap at refresh 4260. The first write arrived at tick 236792.
The count at refresh 7100 repeated exactly. Both source hashes stayed
unchanged. This establishes USB writes during the original utilities'
startup even on an empty stick. A complete map update, the purpose of
every write and the normal in-car workflow remain unverified.

#### Where the sync utilities write

The opt-in `--usb-write-regions` switch requires `--usb-session-writes`
and adds an aggregate `write_regions` object to each stick report.
It counts successful sector writes, including repetitions, against the
initial FAT32 BPB: reserved area, each FAT copy, reachable directory
clusters, other data-area sectors and outside-volume sectors. It reads
only the boot record, active FAT and reachable directory metadata at
report time. It does not record filenames, regular file contents,
individual sector addresses or a payload trace. Newly freed or deleted
directories may be classified as data/unidentified at a later sample;
this is not exact historical file attribution. The diagnostic bounds
distinct sector tracking and directory traversal; the report exposes
untracked writes, incomplete directory scans and changed initial layout.

**Extended 9.1.3 control.** The same separate Explorer launches were
observed through refresh 20000, with an empty 64 MiB one-sector-per-
cluster FAT32 volume. Both FATs had 1017 sectors; reserved sectors 32
and the data area began at 2066. Counts include repeats.

| Utility | At 7100 | At 11000 | At 15000 | At 20000 |
|---|---:|---:|---:|---:|
| synctool | 1618 | 4636 | 7673 | 8396 |
| synctool_update | 11 | 11 | 11 | 11 |

| Utility | FAT 1 | FAT 2 | Directory | Data or unidentified | Distinct sectors |
|---|---:|---:|---:|---:|---:|
| synctool | 767 | 767 | 3055 | 3807 | 775 |
| synctool_update | 1 | 1 | 5 | 4 | 4 |

The first/last completed writes in the local probe were ticks
236792/595768 for synctool, 183440/183928 for synctool_update.
At tick 722944/722880 respectively there were no further writes.
The observed activity therefore settled within the observation window;
a later write or a completed map update is not ruled in or out.
The source SHA-256 remained unchanged in both sessions.
No file contents were collected.

### Guest I2S audio

Add `--guest-audio` to an interactive `desktop` or to `services --micom boot
--window` (also `boot-poll`). The Makefile equivalent is
`MEDIANAV_LAB_GUEST_AUDIO=1`. It defaults to off. Use `--no-guest-audio`
to override the environment. This requires the native board build.

The strip says **CE AUDIO**. Volume and mute control the guest monitor.
Standby discards audio until the display wakes. Host PREV, PLAY/NEXT and
STOP are disabled so that playback by the PC cannot be mistaken for CE
output. `kernel.guest_audio` counts DMA buffers, non-silent buffers, frames,
rates and host drops. No raw samples are written. The monitor accepts up to one
queued block beyond the current one. The emulator waits at most 100 ms
for a slot and reports drops. Emulation can run slower than real time.
Audio can have gaps even with zero drops.

#### Reproduce the CE tests

From the repository root, set `ROOT` to the absolute extracted upgrade
directory. Install the normal lab dependencies, FFmpeg, dosfstools and
mtools. Use a new directory for the two lab applications and one test tone.

```sh
make -C lab setup
work="$(mktemp -d)"
lab/.venv/bin/python -I lab/main.py build --input lab/apps/speaker.c --output "${work}/Speaker.exe"
lab/.venv/bin/python -I lab/main.py build --input lab/apps/mp3test.c --output "${work}/MP3Test.exe"
ffmpeg -nostdin -n -loglevel error -f lavfi -i "sine=frequency=997:sample_rate=44100:duration=4" \
  -ac 2 -b:a 128k -map_metadata -1 -write_xing 0 -id3v2_version 0 "${work}/TONE16.MP3"
truncate -s 64M "${work}/audio.img"
mkfs.vfat -F 32 -n AUDIO "${work}/audio.img"
mcopy -i "${work}/audio.img" "${work}/Speaker.exe" "${work}/MP3Test.exe" "${work}/TONE16.MP3" ::/
MEDIANAV_LAB_INPUT="${ROOT}/Storage Card/NK.bin" MEDIANAV_LAB_USB="${work}/audio.img" \
  MEDIANAV_LAB_GUEST_AUDIO=1 make -C lab desktop
```

Open My Device, then MD. Start with low PC volume. Double-click Speaker
for a short 1 kHz stereo test, then MP3Test for the four-second clip.
MP3Test uses the fixed path `\MD\TONE16.MP3`. Both examples run only in
full CE. The lightweight demo backend has no COM or wave driver.

The optional `MEDIANAV_LAB_TEST_IMAGE` board tests build the programs in
private temporary directories, launch them with Explorer double-clicks and
check the outgoing samples without requiring speakers. The MP3 test uses
FFmpeg only to generate the input and skips if that encoder is unavailable.

#### Driver and firmware evidence

**Observed in 9.1.3.** NK contains wavedev2_i2s.dll and wavedev2_i2s2.dll.
The first initializes PSC2 at 0xc09088b4. CE wave device zero used TX
channel 2 at 0x14002200. Its two alternating 64-byte descriptor slots
point at PCM buffers and the FIFO at 0x10a0201c. Interrupt 75 is shared
with MMC. The driver switches clock at 0xc09085b4. It waits for device
ready to clear at 0xc0908618, then serial ready at 0xc0908640, and later
for both to return at 0xc0908778 and 0xc09087b4. A permanently ready
controller stalled the 48 to 44.1 kHz switch. The audio profile derives
these bits from control and configuration writes.

**Simulation.** Only the observed stereo PCM16 TX path at 44.1 and 48 kHz
is supported. A delivered RTC interrupt advances a synthetic millisecond.
The next valid page enters the output FIFO before the previous completion
interrupt is served. Waiting until after that IRQ lost the last 2944 bytes
when the driver stopped the channel. The speaker test now checks all 12000
stereo frames, including the short tail, and both channels across every
page boundary. There is no capture device, external codec, amplifier or
hardware timing model.

**Playback.** A separate CE test program creates the DirectShow graph,
renders the USB file and calls IMediaControl::Run. The original CE stack
decoded the MP3 and changed the output rate to 44.1 kHz. The local test
checks duration, both channels and the 997 Hz tone in two steady seconds.
The host monitor was tested with SDL dummy audio. Physical speaker output
and gap-free real-time playback remain unverified.

| 9.1.3 guest path | PCM frames | DMA buffers | Rate | SDL dummy drops |
|---|---:|---:|---:|---:|
| Speaker, waveOut | 12000 | 12 | 48000 Hz | 0 |
| MP3Test, DirectShow | 174848 | 176 | 44100 Hz | 0 |

All 250 periods of the speaker test reached the sink. The decoded MP3
produced about 3.965 seconds of samples, with 173 non-silent buffers.
The test allows for lead-in and trailing padding. It does not assert an
exact frame count for MP3.

**Host conversion.** The SDL monitor runs at 48 kHz. A local control
split the 174848 decoded frames into 4096-byte pieces and converted
each separately through SDL's WAV loader. The result was 190215 frames,
96 below the nearest whole-frame duration. The monitor now carries
the interpolation phase and both channel values between blocks. It
outputs floor(N x 160 / 147) stereo frames for N consecutive 44.1 kHz
input frames. It resets on standby, a dropped block or 48 kHz input.
This is simple linear interpolation for monitoring.

In the repeat with the original CE decoder the SDL sound buffers contained
190310 frames with zero reported drops. Both channels had 997 rising
zero crossings in each of two one-second windows starting 0.5 and 1.5
seconds into the converted stream. The measurement used the sound
buffers before the dummy device mixed them.

#### LG player comparison

**Observed.** A separate services run used the same generated clip as the
only file on a 64 MiB FAT32 stick, a fresh private internal card,
`--micom boot-poll` and the guest PCM sink. No PC preview was active. A
press at (395, 179) at refresh 490 and release at 497 targeted Media.
A local probe matched the executing bytes to the relevant 9.1.3 PE at
each instruction address. The ticks in this table are specific to this
run.

| Tick | Evidence |
|---:|---|
| 164545 | MgrUSB.exe returned S_OK at 0x1201c from the graph RenderFile call at 0x12014. Execution reached 0x12064. |
| 164651 | At 0x1c90c, S4 was 1. The branch to 0x1c9bc skipped the call at 0x1c95c. |
| 164671 | The alternate call at 0x1ca90 reached 0x1c5d8. |
| 164690 | MgrUSB reached its play-success diagnostic at 0x1cb14. |
| 167299 | The indexing-complete path at 0x1f324 ran. |
| 182094 | MicomManager.exe selected the USB audio route at 0x11748. |
| 182095..182465 | The send at 0x11814 returned zero at 0x1181c after timeouts. |

The trace did not reach the Run wrapper at 0x114a0 or its COM call
at 0x11504. Other static calls at 0x1cf80 and 0x20540 were not seen.
The guest produced zero PCM buffers through refresh 3200.

**No touch control.** With and without the Media tap, the first call
to 0x1c750 already ran at tick 155527, before refresh 450. The return
address 0x1ddbc points back to the wrapper at 0x1ddb4. The fourth argument
is saved in S4 at 0x1c780. In the untouched run, RenderFile returned
success at tick 164477 and S4 was again 1 at 0x1c90c (tick 164583).
The same branch skipped Run.

**Caller check.** A repeat with the Media tap identified the earlier
caller. At tick 155527 the word checked at 0x131d4 was zero. The
instruction at 0x131f8 sets A3 to the constant 1. A3 was 1 at the call
at 0x13204, and the wrapper at 0x1dda4 saw return address 0x1320c.
It forwarded this value of A3 to 0x1c750. The function returned 1 at
0x1320c at tick 164702 despite skipping Run. This preparation started
before the tap. The other call site at 0x2153c did not initiate it.

**Route control.** One local experiment supplied a synthetic transport ACK
only for the USB audio route command observed between 0x11748 and
0x1181c (manager 5, group 1, command 0, two payload bytes). The return
at 0x1181c changed to 1 at tick 182099. There was still no Run or PCM
through refresh 3200. This test ACK is absent from the shipped model.
The authentication dialog remained unanswered in all LG runs.

**Interpretation.** File preparation and the play-success diagnostic
alone are insufficient evidence of playback. The later route timeout
cannot explain the earlier branch. An ACK alone did not start playback.
Further source state changes or a later user action may be needed.

#### Missing virtual resume

**Observed on 9.1.3.** Repeat the Media comparison above with the
generated MP3, `boot-poll` and the PCM sink. Match executing code to
the PE before attributing each PC. At tick 164671 the earlier branch
with S4=1 had taken the preparation path. At 0x1ca70 the saved state
was zero. At 0x1ca84 the current state was 1. The store at 0x1ca88
copied it to the play-control object's +0x18c8 (manager +0x18d0) and
0x1ca90 called 0x1c5d8 with A1=1. This is a virtual pause, preserving
the previous play state. Global +0x1c was 1 at 0x1caa4.

| Tick | Event |
|---:|---|
| 179683 | MgrUSB 0x21010 received command 0x7b from AppMain. |
| 180923 | Command 0x7a arrived. Its payload was 1 at 0x217f8 in a matching repeat. The branch skipped 0x2184c. |
| 181839 | AppMain 0xce2e8 called CmnDll IpcSendMsg with sender 0x15, destination 5, command 0x6e. |
| 181850 | MgrUSB 0x21010 received 0x6e. Its handler at 0x215d8 posts internal 0x6d. |
| 181852 | The internal dispatcher at 0x21a2c received 0x6d (virtual pause). |

The AppMain sender for **virtual resume** at 0xce370 did not run.
Through tick 248192 (refresh 3200) there was no incoming 0x6f, internal
0x6e, 0x11504 call or PCM. The same number has different meanings in
the two dispatchers. A new play status (0x6c) was also absent.

**Isolated positive test.** With `MEDIANAV_LAB_TEST_IMAGE` pointing
to the Storage Card directory, `make -C lab check` also runs
`test_player_resume.py`. It loads a separate hash-checked MgrUSB.exe
and models the global object, registry, IPC queue, graph, timers, logging
and selected helpers. It never sends a message to live LG software.

1. With global +0x18 zero and +0x34 nonzero, AppMain command 0x6f at
   0x21010 selects 0x215f8. Replay the emitted internal 0x6e at 0x21a2c.
2. At 0x22478 the fast-play query must return zero. The call at 0x224d4
   reaches 0x1dd18 and 0x1d244. The saved state at 0x1d258 must equal 1.
3. The call at 0x1d290 enters 0x1ce90. The lookup at 0x1cf1c checks
   `HKLM\LGE\SystemStatus\USB\MassStorage` value `Inserted`.
   With this set, 0x1cf80 invokes 0x114a0. A non-null control at +4
   and graph state other than 2 at +0x24 let 0x11504 call vtable slot
   +0x1c. The test records the call to a stand-in Run and stops upon
   wrapper return. It does not decode audio.

The observed pause command and separate controls with readiness cleared,
fast status set, no saved play state, device absent or control missing
did not call Run. Other routes exist. A 0x6c request for play can take
0x214e8 when current state differs from 1, saved state is zero and
global +0x1c is set. Timer 1007 can reach 0x20540 if saved state is zero.
Neither explains a resume while the saved state remains 1.

**Late-tap control.** AppMain 0xce300 tests object +8 for 1 at 0xce318 and global
+0x21cc for zero at 0xce32c. The direct callers at 0xce0f4 and 0xd3308
were also absent in the trace. For a successful control see the
[first home refresh](#natural-lg-resume-on-the-first-home-refresh).
No prompt was answered.

#### Passive AppMain source trace

Use the directory containing NK.bin and System with the following
command. TONE is a local FAT32 image with the single test MP3.

```sh
LIBUNICORN_PATH="$PWD/lab/.venv/board" lab/.venv/bin/python -I lab/main.py services \
  --input "${ROOT}/Storage Card" --storage "$MMC" --usb "$TONE" \
  --micom boot-poll --window --guest-audio --lg-resume-trace
```

The optional observer compares both executable digests and matches
executing bytes at selected sites. It reports counts and first/last
ticks for a bounded set of values. Repeated instruction observations
are not necessarily separate user actions. No messages, registry edits
or guest patches are supplied to LG. PCM counts cover the entire
guest output, and a Run call alone does not establish playback.

**Static conditions.** At 0xce088 the mode stack at object +0x80 has
depth at +0xa8. A positive depth with top mode 2 dispatches via 0xce0f4
to 0xce300. The other caller is in requestChangeAudioSource (0xd2f8c).
At 0xd317c zero in +0x2234 branches to 0xd3350, skipping 0xd3308.
Otherwise the USB route requires saved and requested source 2 at
0xd324c and 0xd3254, then +0x21a0, +0x21cc and +0x20d4 all zero
at 0xd32e8, 0xd32f4 and 0xd3300. Both callers still require object
+8 equal to 1 (0xce318) and global +0x21cc zero (0xce32c) to reach
the 0x6f send at 0xce370.

**Observed with 9.1.3.** Two Media taps at refresh 490/497, one per
boot, used the same private MMC mapping. The second boot retained
only the prior guest's MMC writes. In both runs the initialization
at 0x127110 -> 0xd1e7c saw the USB insertion flag set, iPod absent
and a nonempty stack with top mode 1. The USB branch requires mode 2
at 0xd1f58. Both runs cleared +0x2234 at 0xd1f90 instead of selecting
2 at 0xd1f6c. The Media action requested 2 too late for that branch.

| Observation | Fresh | Second boot |
|---|---:|---:|
| Initial mode check | 150829 | 151543 |
| Source 2 requested | 180845 | 180040 |
| Saved source zero | 180910 | 180107 |
| Virtual pause | 181839 | 181029 |
| Last tick at refresh 3200 | 248192 | 248896 |
| Guest PCM frames | 0 | 0 |

Neither call to 0xce300, either inner guard, the 0x6f send nor the
graph Run call was observed. A fresh no-touch comparison did not
request source 2 or send the pause. Rebooting the private MMC alone
was insufficient. Preserve the unanswered authentication dialog.

#### Where the initial mode comes from

The same opt-in trace now counts settings load, stack operations,
source selection and save sites. It reports only allowlisted modes,
depths, flags and a failed-open sentinel (4294967295). Other values
are grouped as `other`. An attempted removal is not proof of a pop.
No file contents, handles or message payloads are exported.

**Static evidence in AppMain 9.1.3.** The constructor clears the
stack at object +0x80 (depth +0xa8), initializes the settings object
at +0x20d0 and calls 0xe21a0. The load at 0xe26c8 opens
`/Storage Card2/MgrSys.cfg` and expects a valid 128-byte record.
The fallback at 0xe2874 calls 0xe2aec, which sets the first mode and
depth to 1 (0xe2b14 and 0xe2b8c). The loop at 0xcd884 takes the count
from settings +0x54 and entries from +0x30, then calls 0xd3e10
at 0xcd898. This helper inserts the first mode (0xd3e5c), promotes an
existing one (0xd3ee0) or appends a new one (0xd3f04). The other
direct caller, 0xd3548, supplies the requested source at runtime.

At 0x1270b0 the startup code calls 0xd404c to filter saved modes.
Mode 2 tests `LGE\SystemStatus\USB\MassStorage` / `Inserted` at
0xd4108. Zero leads to a removal request via 0xd41b4. Thus a saved
USB mode must survive this check and end up on top before 0x127110.
Inserting a stick alone does not push mode 2 here. The later
initialization checks USB and iPod separately.

There is a normal persistence route. In the dispatch table at
0x1ba50 the halfword at event +4 selects 0x76 or 0x77 for calls to
0xd0140 with 1 or 0. A transition to ACC off takes the save path at
0xd02b0. A second route at 0x28538 also sets ACC off and calls save.
After a source push, 0xd3554 skips that save if +0x21a4 is zero.
0xd0cb4 copies stack entries and depth back into settings, then calls
0xe23e4 to write the record. A call alone does not confirm a write
or a valid record on the next boot.

**Where the power events originate.** With System/MicomManager.exe
present, the trace verifies that image as well. Check the `programs`
list before interpreting missing events. A missing file keeps the
two-program trace available. A mismatched file fails the opt-in trace.
The following links come from static control flow in 9.1.3.

- MicomManager at 0x24c64 dispatches group 2 command 2 to its ACC OFF
  branch at 0x2513c. The update guard at 0x251a0 and the flags at
  0x251b4 and 0x251c0 can skip the 0x76 notification at 0x251d0.
  Two other calls at 0x24e60 and 0x273ec also select 0x76.
- The common helper at 0x3bb18 looks for the AppMain window, then
  calls PostMessageW at 0x3bb58. The NK exports identify ordinals
  286 and 865. The trace reports the event number in decimal (118,
  119 or 120) or `other`. An attempted post does not prove delivery.
  AppMain dispatches 0x76 and 0x77 at 0x1be5c and 0x1be74.
- Group 2 command 3 branches at 0x24f10 to 0x250ec and selects 0x78
  at 0x25118. AppMain's 0x78 entry calls procPowerOff at 0x1beac.
  Its save at 0xd0f0c needs a nonempty stack with top 2, USB connected
  (+8 equal to 1) and active search (+0x21d4 nonzero). This differs
  from the ACC-off transition at 0xd02b0. Each save call has its
  own counter, separate from the stack copy and file write return.

These are candidate routes to persistence. Physical ignition timing,
packet contents, receipt and persistence on a real unit are unknown.
No additional MICOM input or AppMain event was supplied.

**Observation.** With the same private MMC mapping across two boots,
a generated MP3 and a Media tap at refresh 490/497, the file open
failed both times. Both boots ran the default branch. First-hit ticks:

| Site | Fresh | Same private MMC |
|---|---:|---:|
| Settings fallback | 103570 | 104240 |
| First push, mode 1 | 103857 | 104525 |
| Filter result 1 | 150784 | 151492 |
| USB check sees mode 1 | 150829 | 151543 |
| Runtime append of mode 2, ACC off flag 0 | 181793 | 180983 |

Neither run reached the monitored stack save, settings write return
or graph Run. PCM frames remained zero through refresh 3200.

**Hypothesis to verify.** An ordinary USB selection followed by a
guest-managed ACC-off save could preserve mode 2 on the next boot.
Closing the lab window did not exercise that transition. Verify it
only with naturally produced state.

#### Natural LG resume on the first home refresh

The normal UI also has a route to playback with **initial mode 1**.
In a fresh private boot of 9.1.3, the direct stick held a single
four-second, 997 Hz MP3. The only input was one Media tap (395, 179),
down on the first verified English home image and up seven refreshes
later. The synthetic peer used the unchanged boot-poll profile. No
settings file, IPC command or extra device reply was supplied.

| Tick | Full trace with the early tap |
|---:|---|
| 146496 | First home image, Media down |
| 151532 | Top mode 1, saved source cleared |
| 181538 | Request for source 2 |
| 182289 | Append mode 2, ACC-off flag zero |
| 182309 | Branch at 0xd3854 sees zero at +0x6b8 |
| 182320 | 0xd38a4 calls 0xce088, top mode 2 reaches 0xce300 |
| 182329 | AppMain sends virtual resume |
| 182336, 182338 | MgrUSB receives external 0x6f and internal 0x6e |
| 182365 | MgrUSB calls graph Run at 0x11504 |
| 186802 | Run returns, before the later pause |
| 201735 | AppMain sends virtual pause |

The second route uses the **new** top of the stack. It does not need
the saved source to equal 2. Selecting Media early did not put 2
on the stack before 0x127110. In the late-tap control (490/497)
the push occurred at 182994 and virtual pause followed at 183040.
A separate late-attach control connected the test stick at refresh
390 and tapped at 490/497. The insertion check at 150971 was zero.
The stick received 1152 sector reads, with no observed request for
mode 2. Neither control produced PCM through refresh 3200.

To reproduce the early tap, use a fresh lab image with no saved
MgrSys.cfg and the same environment variables as for the board tests.
The following optional check needs the board library and FFmpeg.
It creates a temporary FAT32 stick, observes the original executable
sites and checks the guest I2S output in memory.

```sh
LIBUNICORN_PATH="$PWD/lab/.venv/board" \
  MEDIANAV_LAB_TEST_IMAGE="${ROOT}/Storage Card" \
  MEDIANAV_LAB_TEST_STORAGE="$MMC" \
  lab/.venv/bin/python -I lab/lg_playback_check.py -v
```

In two independent boots with the reduced observer the call was at
182362, its return value was 1 at 186801 and the nonnegative branch
at 0x11548 ran at 201462. All 178560 stereo frames at 44100 Hz came
after the call, including 177 non-silent buffers out of 180. The
test requires 3.8 to 4.2 seconds and checks the level and frequency
(994 to 1000 positive crossings per second) in each channel over
two steady one-second windows. It rejects the same tone played
entirely before Run. No PCM or firmware files are retained by the test.

This confirms guest LG playback for this timing and fixture. The
measurement starts at the Run call, not its return. It does not show
automatic restoration of USB, identify the full timing window or
test a physical speaker. No prompt was answered.

### Two high-speed sticks in Explorer

The desktop profile can connect the same media through a virtual two-port
USB 2.0 hub. Select the topology before startup. These examples assume
`MEDIANAV_LAB_INPUT` already points to the local NK or upgrade.

```sh
MEDIANAV_LAB_USB=/path/first.img MEDIANAV_LAB_USB_HUB=1 make -C lab desktop
MEDIANAV_LAB_USB=/path/first.img MEDIANAV_LAB_USB_SECOND=/path/second.iso make -C lab desktop
```

The CLI equivalents are `--usb first.img --usb-hub` and
`--usb first.img --usb-second second.iso`. A second disk implies the hub.
Both disks default to read-only and can be FAT32 images or data ISOs.
The PC player and the existing `usb` report refer to the first disk.
`usb_hub` reports hub configuration, descriptor and interrupt counts
and each connected port's address, capacity and sector reads.

**Observed with NK 9.1.3.** First a single high-speed stick enumerated
behind the hub. With two, CE assigned addresses 2 to the hub and 3 and 4
to the sticks. Explorer showed both `\MD` and `\MD2`. Opening them via the
touch path showed TONE16 on the first and OTHER16 on the second. The
distinct directory contents verify the mapping independently of the USB
counters. The optional firmware regression checks that both drives with
different capacities are configured and read. It does not infer a drive
name from those reads.

**Model limits.** The hub returns a class descriptor and port status,
reports changes on interrupt IN and handles power, reset and change
acknowledgements. Address zero belongs to the device being enumerated
until SET_ADDRESS completes. Transfers route by address and endpoint.
The periodic walker advances by one frame per poll, visits interrupt
queue heads and leaves a NAKed transfer pending. It does not reproduce
microframe bandwidth, hotplug, isochronous transfers or split transactions
for low- or full-speed devices. The LG services profile still takes one
direct stick. A local control tested two devices separately below.

#### Two sticks during LG startup

**Local observation, 9.1.3.** A temporary test connected the same
two-port hub as Explorer at the normal boot-status attachment point in
`services --micom boot-poll`. This was a laboratory control outside the
CLI. It used a fresh internal session and no user input. Each nonempty
FAT32 disk held one generated MP3. The executing code at the monitored
PCs was matched to MgrUSB.exe. The observations below concern the file
size returned at 0x19120 after the open at 0x190dc.

| Port 1 | Port 2 | Sectors read, ports 1 / 2 | MgrUSB observed size | Last tick |
|---|---|---|---|---|
| 64783 bytes | 32600 bytes | 1152 / 1148 | 64783 once | 230784 |
| 32600 bytes | 64783 bytes | 1215 / 1021 | 32600 once | 230816 |
| empty | 32600 bytes | 1022 / 1148 | none | 248704 |

Both devices were configured at addresses 3 and 4 in all three runs.
In the first two, the scanner at 0x1383c, second open return at 0x1a6f4
and indexing-complete site at 0x1f324 were each seen once. The empty
first disk control monitored size, play and indexing completion. None
of those sites ran. No run produced PCM.

**Interpretation.** The observed file selection followed port 1. CE
sector reads on port 2 do not prove application-level indexing. There
was no evidence of automatic playback preparation for the second
stick, even with no track on the first. Later selection, other file
paths and physical hubs remain untested. Keep the LG CLI restriction.

The [mount comparison](lg-mounts.md) follows MD and MD2 from the
notification queues through MgrUSB dispatch to directory enumeration.

### USB hub probe

A test-only class 9 device replaces the stick for one desktop boot in
`check-board` when `MEDIANAV_LAB_TEST_IMAGE` is set. Its device and interface
descriptors identify a high-speed hub with one interrupt IN endpoint.
After configuration, the test stops on exactly the nine-byte hub descriptor
request (bmRequestType 0xa0, bRequest 0x06, wValue 0x2900, wIndex 0,
wLength 9). The offline tests check partial descriptor reads, wrong setup
fields and a request before configuration. No hub descriptor is returned.

**Observed on 9.1.3.** CE selected configuration 1 and issued this request
at board tick 53504, with zero disk sectors read. A separate local trace
matched the ROM module ranges with the executed physical addresses.
USBware2.dll entered at 0xc07d202c (physical 0x00b7a02c). The code that
built the request belongs to USBware.dll. At 0xc09d7014 and 0xc09d7018
it loads 0xa0 and 6, selects descriptor type 0x29 at 0xc09d7034, sets
length 9 at 0xc09d703c and submits at 0xc09d705c (physical 0x00e8805c).
The last observed submission preceded the setup packet by six ticks.

The probe isolates hub discovery in the combined CE stack. It does not
establish independent hub support inside USBware2.dll. The
[two-stick desktop run](#two-high-speed-sticks-in-explorer) continues
through downstream enumeration in a separate test.
See the [hub class definitions](https://codebrowser.dev/linux/linux/include/uapi/linux/usb/ch11.h.html).

### Internal storage

The optional internal MMC is independent of the USB stick. For the full update,
use the existing [LGU reader setup](#open-the-firmware-bench). Run the following
commands from the repository root with a new extraction directory and image.
For an already extracted package, start with the directory named `upgrade`.

```sh
export MEDIANAV_WORKDIR="${HOME}/media-nav-evolution-mod"
BASE="${MEDIANAV_WORKDIR}/firmwares/gps-carminat-com/upgrade.lgu"
OUT="${MEDIANAV_WORKDIR}/extracted/913"
make -C lab setup
lab/.venv/bin/python -I tools/lgu.py extract "${BASE}" "${OUT}"
ROOT="${OUT}/upgrade"
MMC="${MEDIANAV_WORKDIR}/internal.img"
MEDIANAV_LAB_INPUT="${ROOT}" MEDIANAV_LAB_OUTPUT="${MMC}" make -C lab storage
MEDIANAV_LAB_INPUT="${ROOT}/Storage Card/NK.bin" MEDIANAV_LAB_STORAGE="${MMC}" make -C lab desktop
```

Open **My Device**. Add `MEDIANAV_LAB_USB="/path/to/music.iso"` to the last
command to mount an independent USB device as `MD`. The JSON report lists the
internal sector counts and partition numbers accessed under `storage`.
Opening Explorer is a separate check that the guest mounted the volumes.

| Input directory under `upgrade` | Synthetic size | Files from the tested 9.1.3 package |
|---|---:|---:|
| Storage Card | 384 MiB | 6,773 including NK.bin and System |
| Storage Card2 | 64 MiB | 0 |
| Storage Card3 | 64 MiB | 0 |
| Storage Card4 | 384 MiB | 108 under NNG |

The builder accepts any subset of these directories and creates empty FAT32
volumes for missing directories. It excludes files outside those four trees.
Use ordinary directories and files. Symbolic links, duplicate names ignoring
case and existing output paths are rejected. Keep the output outside the
source volumes. Use a Linux filesystem supporting hard links and sparse files.
The image has a logical size of 4 GiB with unused space after the partitions.
Allow several minutes for a full build. The test image used about 328 MiB on
disk. Keep it private alongside the original firmware, outside Git.

Each desktop launch maps the image read-only with a private copy of modified
pages. CE can write files during the session. Closing the emulator discards
changes. To supply different files, build a fresh image from a local tree.
The layout, capacity and card identity are lab choices. Never flash this image
or use it to test the safety of an on-device upgrade.

The [MMC model](../lab/mmc.py) supplies command responses on SD0 and transfers
data through the CE driver's descriptor buffers. See the Linux
[Alchemy SD controller definitions](https://github.com/torvalds/linux/blob/master/arch/mips/include/asm/mach-au1x00/au1100_mmc.h),
[DMA definitions](https://github.com/torvalds/linux/blob/master/arch/mips/include/asm/mach-au1x00/au1xxx_dbdma.h)
and [response layout](https://android.googlesource.com/kernel/common/+/f81cbfc4f82a75ca0a2dc181a9c93b88f0e6509d/drivers/mmc/host/au1xmmc.c).
The implementation covers the command sequence observed with 9.1.3.
It does not emulate flash wear, provisioning, boot partitions or timing.

### Image configurator

Use this from the repository root with the extracted upgrade directory
and a **new** image path. It creates private emulator images only.
No radio update, embedded credentials, changes to Blue.exe or autostart.

```sh
make -C lab setup
lab/.venv/bin/python -I lab/image_config.py --input "$ROOT" \
  --output "$HOME/medianav-test.img" --reserve-mib 2 --interactive
```

Toggle entries by number. Choose **p** for a JSON preview, **b** to
build a ready selection, **q** to leave. Without an action the CLI
only previews. For automation, repeat `--mod` and add `--build` to
create the image. Example without writing an image:

```sh
lab/.venv/bin/python -I lab/image_config.py --input "$ROOT" \
  --output "$HOME/medianav-test.img" --mod farbjagd --mod radio \
  --mod speaker --mod mp3test --mod nav-menu --mod guest-audio
```

- The four CE samples are compiled locally into
  `\Storage Card2\LabApps`. Open them manually from My Device in the
  desktop profile. The MP3 sample needs a separate USB stick containing
  `TONE16.MP3`. Repeated `--add FILE` copies extra regular files by
  basename. The builder reserves literal short names before creating
  aliases in both input directories and LabApps. Rename spaced upper-case
  8.3 names or names over 127 UTF-16 code units before building.
  Existing LabApps directories are never overwritten.
- Nav menu, guest audio and temporary USB writes are host options in
  the returned launch command. USB writes require `--usb PATH`. Use a
  clean lab environment and build the board library with
  `make -C lab check-board` first. The command is printed only if the
  source NK.bin matches the known kernel and capacity checks passed.
  The builder does not start programs or verify every LG dependency.
- The estimate reads FAT32 geometry from a temporary empty format,
  rounds file sizes to clusters and budgets directory and long-name
  entries conservatively. It reports each volume separately, estimates
  host space for a sparse image and checks the requested free reserve
  per partition. The builder counts free clusters again before publishing
  the new image. Disk allocation, quotas and short-name collisions can
  still cause a build to fail. No partial output is published.
- The FAT library cannot create names over 127 characters or short
  upper-case names with a space, such as `MY FILE.MP3`. The preview names
  the file. Rename it, for example to `My File.mp3`.
- The full local 9.1.3 test with all four apps matched the estimated
  free space on every partition. The four binaries were read back
  byte-for-byte. This does not measure storage on a physical radio.

### Interrupt scheduling and MMC status

The board delivers one interrupt per timer opportunity. With RTC enabled,
a repeated UART1, SD0 or DMA source yields to IRQ 84. A mixed burst can
occupy up to three consecutive slots to keep short command and DMA
sequences together. If a scheduled USB slot is taken by the clock,
the board rechecks the pending USB request on the next tick. A pending COM2
interrupt gets priority over touch, storage and USB on its eighth
consecutive pending slot. One mandatory RTC slot can delay it to the ninth.
COM4 no longer takes odd slots before this decision. Its pending count
also rises across other devices' slots. At eight it precedes USB and MMC
but still yields to mandatory RTC, overdue COM2 and a due touch sample.
An offline regression checks every sliding window over 900 acknowledged
interrupts with both UARTs, RTC, touch and alternating SD0/DMA. It repeats
with USB enabled and with USB plus continuous DMA (IRQ 89). The previous
COM4 shortcut failed all three cases.
This is a lab scheduling policy. Hardware priority and timing are unknown.

The firmware-free MIPS driver in `make -C lab check-board` sends 738 bytes
in bursts of up to 16. Of the first 49 interrupts, the old board delivered
47 UART and two RTC interrupts. The new board delivered 25 UART and 24 RTC
interrupts, completing all 47 bursts within 99 ticks. A continuously asserted
SD0 or DMA source could likewise displace every RTC interrupt. USB alone
allowed 36 of 48 ticks through even before this change.

The Linux [status definitions](https://codebrowser.dev/linux/linux/arch/mips/include/asm/mach-au1x00/au1100_mmc.h.html#164)
give command ready and data done distinct bits. The [interrupt handler](https://codebrowser.dev/linux/linux/drivers/mmc/host/au1xmmc.c.html#814)
tests command ready and writes the observed status back. The model preserves
an unacknowledged command bit when the last descriptor completes. A synthetic
test covers both acknowledgement orders. In a separate 9.1.3 services trace
on the original model, none of 286 completed transfers still had command
ready set. There is no evidence this race caused a guest startup failure.

An earlier strict alternation of the sources crashed the native emulator.
Unicorn kept using a TLB entry looked up before a memory hook, although DMA
in that hook can refill the same slot. The guest then read a wrong interrupt
number, or the host access failed. One in 256 RAM pages shares the slot of the
interrupt controller. The [board patch](../lab/unicorn-mips.patch) now looks
the entry up again. A firmware-free MIPS test reproduced the read of zero
instead of IRQ 90 with the original library. A second test also reproduced
a wrong load and a misdirected store after a protection callback restored
access and performed DMA. The patch checks the live translation on return
from successful protection and unmapped handlers too. Unhandled faults
still return the original read/write protection or unmapped errors.

For a separate 9.1.3 control, the combined MMC/USB desktop test used a
local scheduling variant forcing one RTC slot immediately after every
device interrupt. Both the original and patched libraries passed, with
and without USB deferral. The two historical failures were native crashes
in emu_start. The transient implementation was not preserved. The TLB
defect is demonstrated independently, but the cause of those crashes
remains unconfirmed. The strict variant is not the shipped scheduler.

### Trace the LG launcher

Use the [internal storage image](#internal-storage) built from a trusted,
unmodified 9.1.3 update. From the repository root, run

```sh
MEDIANAV_LAB_INPUT="${ROOT}/Storage Card/NK.bin" MEDIANAV_LAB_STORAGE="${MMC}" make -C lab launcher
```

This headless test leaves the boot argument `bRunExplorer` at zero in guest
RAM. Windows CE starts the original `ulc_launcher.exe`. The test checks the
physical and virtual entry addresses of GWES, the LCD driver and the launcher.
It stops at the entry of `UpgradeManager.exe` on the virtual card. It opens
no window and accepts neither USB media nor a screenshot output path.
Use `make -C lab desktop` for interactive Explorer sessions.

On the full test image, all four partitions were read and no sectors were
written before the stop. The kernel reported `os_booted: true` and
`explorer_taskbar: false`. Exit status zero requires the verified program
entry at `0x2be20`. A card missing the program produced
`[LAUNCHER] Launching failed. [0x00000002]` and a nonzero exit status.
This test does not establish that the LG home screen works or that an update
would succeed on hardware.

The `kernel.applications` object records the first observed entry PC and
guest clock tick for selected 9.1.3 programs. The profiles check 128 bytes
of code in the active physical page against the expected SHA-256 digest.
Different CE processes can execute at the same virtual address. The digest
identifies that code fragment only. It cannot verify a whole executable or
tell whether the process stayed alive.

### LG media indexing

**Observed in local 9.1.3 emulation.** With a fresh private internal card,
`services --micom boot` and one FAT32 image attached at the boot-status
handler, MgrUSB found and opened `\MD\TONE16.MP3`. There was no click or
host player action. The file was a four-second generated test tone. A
second measurement compared the two CreateFileW input pointers against
only the known test path, including the terminating NUL. Both matched.
The temporary translation probe, media and recordings stayed local.

To repeat the input, use an empty private directory with FFmpeg, dosfstools
and mtools. Results below refer to a 64 MiB image with one root file.
Other encoders or layouts can change file size and timing.

```sh
ffmpeg -n -loglevel error -f lavfi -i "sine=frequency=997:sample_rate=44100:duration=4" \
  -ac 2 -b:a 128k -map_metadata -1 -write_xing 0 -id3v2_version 0 TONE16.MP3
truncate -s 64M tone.img
mkfs.vfat -F 32 -n TONE16 tone.img
mcopy -i tone.img TONE16.MP3 ::/
```

With the same NK and MMC as in the LG experiment, use
`MEDIANAV_LAB_USB=/absolute/path/to/tone.img MEDIANAV_LAB_MICOM=boot MEDIANAV_LAB_WINDOW=1 make -C lab services`.
Keep the window open through indexing. The regular JSON report identifies
process entry and sector reads. The table gives separate local observations
at MgrUSB.exe call sites after matching the executing code against its PE
image. Virtual PC alone is ambiguous between CE processes.

| Board tick | Virtual PC | Evidence |
|---:|---|---|
| 156520-156527 | 0x13834, 0x1383c | FindFirstFileW returned a valid handle. |
| 156684 | 0x13c18 | Scanner selected the .MP3 comparison, literal at 0x284c4. |
| 156799-156811 | 0x190dc, 0x190e4 | CreateFileW on the test path returned a valid handle. |
| 156811 | 0x19120 | GetFileSize returned 64783, matching the generated file. |
| 156865 | 0x19160 | ReadFile succeeded with ten bytes read, the requested length. |
| 165008-165012 | 0x1a6ec, 0x1a6f4 | Second successful open of the same path. |
| 165057 | 0x1cb14 | The manager reached its play-success diagnostic. |
| 167071 | 0x1f324 | The manager reached its indexing-complete diagnostic. |

The file opened before indexing completed. In the 400-file ISO control
the same extension comparison ran 400 times and the indexing-complete
path ran once. Neither of the two test-track open sites ran there.
The trace establishes discovery, indexing and a successful guest file
read. It provides no evidence of decoded PCM reaching an audio device.
The PC player is independent. No hardware was involved.

### Trace LG services

Use the same trusted 9.1.3 kernel and the four-volume [internal image](#internal-storage).
The following headless command runs beyond the launcher test with no USB
device. Changes to the virtual card remain private to the session.

```sh
MEDIANAV_LAB_INPUT="${ROOT}/Storage Card/NK.bin" MEDIANAV_LAB_STORAGE="${MMC}" make -C lab services
```

The first COM2 write previously stalled after nine bytes. With transmit
interrupts enabled, UpgradeManager completes the write and starts
`MicomManager.exe` at `0x53f44`. The test observes another 32,768 board
ticks after entry. Exit status zero requires the launcher, UpgradeManager,
MicomManager and COM2 transmit activity with an acknowledged interrupt.
Check the JSON report for the remaining limitations.

| Field under `kernel` | Observation with the unmodified update |
|---|---|
| `applications` | UpgradeManager followed by MicomManager. AppMain did not start during the observation period. |
| `com2` | 738 bytes transmitted, 138 transmit interrupts acknowledged, zero bytes received. |
| `micom_timeout_lines` | 134 serial log lines containing a MICOM command timeout. Retries can produce several lines per request. |
| `file_opens` | Selected file and device open results for the original 9.1.3 programs. |

These are observations from one image. Counts can vary. The [UART model](../lab/uart.py)
discards transmitted data by default and has no physical serial connection. It raises
the transmit-empty interrupt on UART1 through GPIC bank 0, bit 17, and
acknowledges it on an interrupt identification register read. See the Linux
[Au1300 register definitions](https://codebrowser.dev/linux/linux/arch/mips/include/asm/mach-au1x00/au1000.h.html)
and [UART interrupt flags](https://codebrowser.dev/linux/linux/include/uapi/linux/serial_reg.h.html).
The default profile sends no replies. See the [optional MICOM experiment](#optional-micom-experiment) for the LG home screen.

#### Configuration files and devices

The [file trace](../lab/startup.py) matches the physical and virtual COREDLL
`CreateFileW` addresses, known caller and string literal addresses, and
the stack pointer at return. It records the first completed open at each
selected site after the corresponding program entry. Names are labels for
the original build. Modified executables can invalidate those labels.
`opened` reports whether the call returned a handle. It says nothing about
the validity of the contents or a later read or write.

| Program | Observed with an initially empty Storage Card2 |
|---|---|
| UpgradeManager | Opened `COM2:`. Reads of `MgrSys.cfg` and `pwr_count.bin` could not open the files. |
| MicomManager | Opened `COM2:` and `COM4:`. Could not open `stationlist.cfg`, `stationorder.cfg`, `DriveInfo.cfg`, `MgrSys.cfg` or `\Storage Card\System\ULC_DTC.tbl`. |
| MicomManager | Created `mgrmcm2.cfg` and `mgrmcm2_backup.cfg` on Storage Card2, each 2,560 bytes. A second boot sharing the same private card opened both for reading. The timeout messages persisted. |
| AppMain, launched separately in Explorer | Could not open `MgrSys.cfg`, `Navi_Time.cfg`, `AppBt_setting.cfg` or `EcoDrive.cfg` for reading. Then opened `EcoDrive.cfg` for writing. |

Opening `\Storage Card\System\AppMain.exe` in Explorer reached `0x1356d4`.
In the serial message `[error] 1543188 file open error 0x00000002`, the
decimal number is the address `0x178c14` of the string
`/Storage Card2/MgrSys.cfg`. AppMain takes its default settings path and
continues to other files. The error alone does not explain the missing LG
interface. Explorer remained responsive to Back.

### Optional MICOM experiment

The peer is synthetic. The [static check of the 9.1.3 MICOM image](firmware-hex.md)
left the processor type unresolved.

By default `services` has no peer. From the repository root, use the same
inputs as the [services test](#trace-lg-services) and run

```sh
export MEDIANAV_LAB_INPUT="${ROOT}/Storage Card/NK.bin" MEDIANAV_LAB_STORAGE="${MMC}"
MEDIANAV_LAB_MICOM=ack make -C lab services
MEDIANAV_LAB_MICOM=boot MEDIANAV_LAB_OUTPUT="${HOME}/medianav-home.png" make -C lab services
MEDIANAV_LAB_MICOM=boot MEDIANAV_LAB_WINDOW=1 make -C lab services
```

Choose an existing private directory and a new filename. Omit both the
output and the window to check the display headlessly without saving it.
The options `--micom`, `--output` and `--window` override these variables.
Use `--micom off --no-window` for the default headless control when both
features are enabled in the environment. An unknown profile is rejected
before any capture file is created.
The optional window uses the same touch input and host controls as Explorer.
Escape closes the window. To connect a single read-only image on the
synthetic boot path, select it before startup, for example

```sh
MEDIANAV_LAB_MICOM=boot MEDIANAV_LAB_WINDOW=1 MEDIANAV_LAB_USB="/path/to/music.iso" make -C lab services
```

Both `services --micom boot` and `services --micom boot-poll` accept USB.
With the same input and MMC, `--usb /path/to/music.img` also works headless.
The [media and sound limits](#usb-media-and-sound) apply. The launcher,
default services and ACK-only control still reject USB media. LG home
recognition and guest USB reads are independent. Check `usb.configured`
and `usb.sectors_read` for the latter.

**Connection timing.** Explorer sees a stick at reset. In both LG boot profiles
the guest sees an empty port until the verified MicomManager boot-status
handler at 0x22eb8. The lab then connects the stick once and raises EHCI
port change detect without clearing other pending events. This leaves both
UARTs, RTC, MMC, touch and USB on the shared interrupt scheduler.

**Local 9.1.3 results.** Connecting at reset worked with a small ISO and
empty FAT32 volume. With a 400-file ISO, CE read 1210 sectors but then
reported repeated alignment exceptions at 0xc0342820 in exfat.dll. The
status handler was never observed and the guest missed the LG menu.
The underlying cause is unknown. Deferring connection until the status
handler let the same ISO reach the reference menu both headlessly and
in an SDL dummy window at tick 147008. Both runs read 1210 sectors,
acknowledged eight COM4 interrupts and logged no alignment exceptions.

**EHCI page control.** The [page walker](../lab/usb.py) starts at C_Page
and uses the offset in pointer 0, ignoring reserved low bits in pointers
1 to 4, as in [QEMU's ehci_init_transfer](https://qemu.googlesource.com/qemu/+/d5393e5a03103ba964ae5753a7ace3a65f6d77eb/hw/usb/hcd-ehci.c#1254).
The synthetic regression checks both DMA directions across non-contiguous
pages including untouched neighbors. For the firmware comparison, local
counters inspected every active qTD processed, including zero-length stages.
Each row gives the counts **per revision** on both `64a7e75` and `b568670`.

| 400-file ISO in 9.1.3 | qTDs | Reserved bits set | Nonzero C_Page | Spanning pages | Result on both revisions |
|---|---:|---:|---:|---:|---|
| Connected at reset, headless control | 518 | 0 | 0 | 0 | 474 reports at 0xc0342820, serial output limit at tick 210810 |
| Attached at boot status, Settings tap | 504 | 0 | 0 | 0 | Home at tick 147008, two touch samples, still home at refresh 2250 |

The reset control used the same local experiment on both revisions, with
the device present from controller initialization. Both read 1210 sectors.
The Settings control without media on `b568670` showed Audio Settings by
refresh 1650. The corrected DMA behavior could not affect these transfers
and does not explain either symptom. The reset variant is not a CLI mode.

A separate FAT32 boot is covered by the optional board tests. The
[MgrUSB test](#lg-media-indexing) traces indexing and a guest file open.
Guest audio output and arbitrary hotplug remain unverified.

**Touch limitation.** In two SDL dummy sessions a mouse press on Settings
800 display refreshes after home and release seven refreshes later reached
the touch driver. Without USB, Audio Settings was visible by refresh 1650.
With the 400-file ISO, the frame at refresh 2250 still matched home. That
run delivered interrupts 17, 27, 67, 75, 84, 89 and 90, including two touch
samples and 4665 DMA interrupts. The small ISO gave the same visible result.
Delaying attachment until COM4 returned or AppMain entered also did not
restore this interaction in the sampled interval. The cause remains open.
A separate no-touch run with the large ISO later showed the unanswered
Authentication key prompt. Menu recognition alone does not prove that the
guest is ready to act on a tap.

Only the option `--capture-com2` saves raw guest TX, including the initial
UpgradeManager traffic. It has no environment variable. After one `make` run
has built the board, call the program directly from the repository root.

```sh
LIBUNICORN_PATH="${PWD}/lab/.venv/board" lab/.venv/bin/python -I lab/main.py services \
  --micom boot --capture-com2 "/new/private/path/trace.com2"
```

It opens a new file exclusively
with owner-only permissions. Keep it outside the repository. No input from
a host serial device or recording is supported. A stopped boot can leave
a partial capture. The JSON contains counters and the separate CE console.

#### Alignment fault with the stick present at reset

**Observed in a local 9.1.3 control.** The 400-file ISO was present from
the start, using the same private MMC and local variant as the EHCI
comparison. The following trace tracked writes to one physical RAM word
(0x0969fd6c), including writes through aliases and the lab's USB and MMC
DMA paths. The trace did not change the guest or repair the pointer.

| Tick | Writer and use |
|---:|---|
| 76905 | au16550.dll computes the object address plus 12 at 0xc0823168, saves the address at SP+0x1c and calls the increment helper at 0xc0823170. The store at 0xc006bd34 returned to 0xc0823178. |
| 79129 | fsdmgr.dll stores its pointer in the same word at 0xc03bdc18. |
| 84030 | au16550.dll uses the saved address for the decrement at 0xc08234f0. The load, subtract-one and store are at 0xc006bd4c, 0xc006bd54 and 0xc006bd58 in k.coredll.dll. The return address is 0xc08234f8. |
| 84515 | fsdmgr.dll loads the field at 0xc03c692c. At 0xc03c6930 the object was 0xdbcedd60 and the pointer was 0xdb8ae4ff. It was still 0xdb8ae4ff on entry to 0xc03c4edc. |

The serial driver's decrement was the last write before the bad load.
A second run observed the exact transition from 0xdb8ae500 to
0xdb8ae4ff. The driver's increment and decrement both used address
0xdbcedd6c and stack pointer 0xdcc7fd80. No intervening DMA write to this
word was observed. The dispatch at 0xc03c4fc8 passes the pointer to
exfat.dll, where 0xc034280c saves it in S1. The word load at 0xc0342820
uses S1+0x14, hence the unaligned address 0xdb8ae513. The probe counted
475 visits with this pointer, including the last partial serial report.
The UART limit allowed 474 complete exception reports.

**Interpretation.** The two uses of the same memory explain this fault.
A serial operation appears to outlive its context. Why the word became
available to the filesystem, and whether the same lifetime overlap can
occur outside this emulation, remain open. Keep the existing delayed USB
connection. Do not mask the guest pointer or suppress alignment traps.

#### Settings message timing

A local probe compared executing code with AppMain.exe before counting
messages. The comparison used the same SDL mouse down at refresh 800
and release at 807 as above. AppMain dispatches the messages at
0x12a7fc and returns to 0x12a804. The numbers are board ticks.

| Media | WM_LBUTTONDOWN | WM_LBUTTONUP | Return from release | Ticks in dispatch |
|---|---:|---:|---:|---:|
| None | 176092 | 176898 | 200647 | 23749 |
| 400-file ISO | 180267 | 180933 | 225752 | 44819 |

With USB, MgrUSB reached indexing completion at tick 170666. CodeChecker
entered at tick 179951, before the button down dispatch. Without USB it
entered at 201328, after the release returned. Both runs showed a
WM_KILLFOCUS in the AppMain window procedure at 0x127414 before button
down (180238 with USB and 176078 without). Focus loss alone therefore
does not distinguish these runs. The button messages had the same target
handle in each run. Dispatch proves delivery to the AppMain message loop
but does not identify the specific control. With USB the sample at refresh
2250 (tick 219008) fell inside release dispatch. By refresh 2400 the
unanswered authentication prompt was visible. Without USB, Audio Settings
was visible at both refreshes 1650 and 2250.

A separate local probe sampled the interrupted PC from CP0.EPC. In the
15000 samples in the three consecutive 5000-tick intervals starting
around tick 195000, at least 14872 landed inside ddi_au13xxlcd.dll.
Frequent PCs included 0xc0894a44, 0xc08957ec and 0xc089c2b4. The driver
was doing display work while dispatch was outstanding. In the control
without USB all 5000 samples around ticks 185000-189999 also fell inside
the same driver. These system-wide
samples cannot attribute every drawing operation to AppMain or prove
that a particular wait object blocked its thread. The observations
narrow the delay to synchronous message processing and overlapping
display activity. No missing touch IRQ or missing USB enumeration was
seen in this comparison. The authentication prompt was left alone.

#### Frame evidence

All addresses below are virtual instruction addresses in the unmodified
9.1.3 `MicomManager.exe` unless another module is named. Offsets count
from zero. The [peer](../lab/micom.py) matches complete polls including their XOR byte.

| Offset | Meaning | Evidence |
|---|---|---|
| 0 | Start byte 0xAA | Builder 0x2be10, receiver 0x2bf10-0x2bf14 |
| 1 | Manager in high nibble, group in low nibble | Shifts and masks at 0x2bde4-0x2be0c. Group dispatch at 0x24c94-0x24ca0 |
| 2 | Command, or requested byte count for a group 5 read | 0x2bde8-0x2bdf4, 0x18584-0x185b4 and 0x24eb8 |
| 3 | Payload count N in bytes | 0x2bde0, 0x2bdf8, 0x2bd38 and 0x2c010-0x2c028 |
| 4 through 3+N | Payload. Group 5 sends a four-byte little-endian address | 0x2be18-0x2be50 and 0x1854c-0x185b8 |
| 4+N | XOR of every preceding byte, including the start | 0x2bd38-0x2bd78 and 0x2c068-0x2c0b0. WriteFile sends N+5 at 0x2bd88-0x2bd94 |

The guest accepts 0xA6 alone (0x2bf04-0x2bf08, 0x2c0f8). It signals
the waiting event at 0x18b84-0x18b88 and 0x18bd4-0x18bdc. A group 13 frame
copies data and signals the same event at 0x18bb8-0x18bdc. A separate
0xAB path reads one more byte (0x2bf1c-0x2bf8c). Its meaning is unverified.
The model supplies neither group 13 data nor 0xAB. SendCommandEx waits
for the caller timeout plus 50 ms and sends at most three times
(0x18f34-0x18f68, 0x18f9c-0x18fa8). The corresponding read loop is at
0x18588-0x185cc and 0x18654-0x18664. A later timer poll is a separate call.

A local default run produced 138 valid frames totaling 738 bytes. Twelve
had four payload bytes and 126 had none. All XOR checks passed. These
counts measure guest output only. They are not a physical MICOM capture.

#### MICOM after boot status

Use `MEDIANAV_LAB_MICOM=boot-poll make -C lab services` or
`services --micom boot-poll` with the same input and MMC as above. This
separate synthetic profile also sends a single 0xA6 per valid empty 1/1/255
request after the verified status handler runs. The default remains off.
The ordinary `boot` profile never answers these polls. Neither mode returns
read data or acknowledges writes. The JSON counts `micom.periodic_polls`
and `micom.periodic_acks` separately. Raw TX still requires `--capture-com2`.

**Observed on 9.1.3.** A no-touch window run in `boot` mode reached the
status handler at tick 80269 and ended at 218400. An explicit local TX
capture contained 158 checksum-valid frames in 28 header combinations after
the status was sent. Two were retries of the initial poll before the handler
ran. The other 156 were the following requests, also seen in timeout
diagnostics. Numbers in the request columns are decimal. Call sites are
virtual addresses of the calls in MicomManager.exe, eight bytes before the
observed MIPS return addresses. Counts include retries.

| Group | Manager | Command or requested count | TX frames | Call sites in command order |
|---|---|---|---:|---|
| 1 | 1 | 255 | 48 | 0x191e4 |
| 1 | 1 | 1, 12 | 6, 3 | 0x1ec08, 0x29b4c |
| 1 | 3 | 50, 33 | 3 each | 0x2d538, 0x2f944 |
| 1 | 5 | 19, 32, 33, 34, 35, 36 | 3 each | 0x11314, 0x113d8, 0x11434, 0x11490, 0x114ec, 0x11548 |
| 1 | 5 | 65, 64, 18, 0 | 3 each | 0x1fdac, 0x1ff14, 0x12f00, 0x11814 |
| 1 | 7 | 2 | 3 | 0x1fcd4 |
| 5 | 1 | 1 | 6 | 0x22fbc, 0x23008 |
| 5 | 13 | 52 | 18 | 0x20950 |
| 5 | 0 | 1 | 3 | 0x23084 |
| 5 | 1 | 4, 15, 16 | 3 each | 0x23a84, 0x23aac, 0x1ef74 |
| 5 | 9 | 1 | 3 | 0x24878 |
| 6 | 9, 1 | 1, 2 respectively | 3 each | 0x1137c, 0x24858 |
| 6 | 3 | 1 | 12 | 0x2eba4 twice, 0x2ec04, 0x31c00 |
| 6 | 4 | 1 | 3 | 0x31be0 |

**What the guest accepts.** All three paths wait on the receive event
described above. Their uses of the result differ.

- Group 1 uses SendCommandEx (0x18e98). The send at 0x18f48 and wait
  at 0x18f60 lead to success at 0x18f68 and 0x18fdc on a signaled event.
  A bare ACK suffices for that wait. It does not establish any command
  side effect. Command 255 is first sent at 0x19198 before boot. A
  separate 7500 ms wait at 0x191b8-0x191c4 calls 0x191e4 on timeout.
  Sixteen such calls caused the 48 transmissions in the table.
- Group 5 uses SendReadCmd (0x184cc). The builder at 0x18598-0x185b8
  sends a four-byte address. After waiting at 0x185c8 the caller gets the
  stored reply at 0x185d8. On success 0x185f0 branches to 0x186a4,
  copies the returned payload and returns its length at 0x186cc. The
  group 13 receive path stores data at 0x18bcc. An ACK alone supplies no
  read result. The [static MICOM analysis](micom-replies.md#read-replies-group-5)
  identifies the sources and lengths for the reads in scope.
- Group 6 uses SendWriteCmd (0x18700). The payload has four address bytes
  plus the write count (0x187f4, 0x18814-0x18830). A successful wait at
  0x18844-0x1884c goes to 0x188b8 without reading a payload. An ACK could
  signal success without the lab modeling the requested state change.

**Comparison.** With identical local inputs both headless runs rendered the
same LG pixels. In `boot-poll`, eight periodic ACKs raised COM2 RX from 8 to
16 bytes and reduced timeout lines from 135 to 113 by the first menu.
In two 2250-refresh window runs, command 255 timeout lines fell from
51 to 3 (the initial call), total timeout lines from 173 to 125. The
read and write diagnostics persisted. Console lines include earlier
activity and summaries, so they cannot be equated to frame counts.
No real control unit or physical MICOM exchange was measured.

#### Manager 9 I/O status read

The 9.1.3 call at 0x24878 requests one byte from manager 9 at address
0x90. See 0x24864-0x2487c for the count, output buffer and arguments.
SendReadCmd stores the address low byte first at 0x1854c-0x1856c and
passes group 5 and a four-byte payload at 0x18598-0x185b8. The optional
peer counts complete, checksum-valid requests in `micom.io_status_reads`
including retries. It does not answer them or retain the payload.

**Observed on 9.1.3.** Two headless boots from the same private MMC
each counted three matching requests up to the LG home screen. In
`boot`, COM2 received eight bytes. In `boot-poll`, eight periodic ACKs
raised that total to 16. The reads elicited no bytes in either mode.

**Code evidence.** A zero return at 0x24880 skips decoding. On success
0x2488c-0x24890 saves the byte at context offset 0xb00. The diagnostic
at 0x24908 (format at 0x61a58) identifies I/O status, illumination and
ignition detection. The code at 0x2489c-0x248b0 turns mask 0x02 into the
illumination flag and 0x248d8-0x248ec turns 0x04 into the ignition flag.
The branch at 0x248b4-0x248d0 also stores a boolean from 0x20 at offset
0xaed. Its meaning is unverified. These masks do not establish the actual
state of a vehicle, the other bits or a valid complete response.

The [MICOM handler for 0x90](micom-replies.md#io-status-at-address-0x90)
builds a manager 1, group 13 frame with one input-dependent status byte
under the documented decoding assumptions. The lab still counts these
requests without answering them.

#### What triggers AppMain

1. Timer state 5 dispatches through the table at 0x27a88 to 0x27c50.
   The call at 0x27c70 polls manager 1, group 1, command 0 with no payload
   and a 100 ms timeout. The earlier command 0x0F sets up this state at
   0x27d3c-0x27d50. In an extended run without input the poll was called
   182 times in 145,000 board ticks after manager entry.
2. An ordinary frame goes through the receive queue and message 0x401
   (0x18c14-0x18c54). The dispatcher calls slot 0x0C of each manager
   (0x2b3e8-0x2b450). The table at 0x5e608 points to 0x24c64.
   Group 2 and command 0 select 0x25410 via 0x24ca0 and 0x24ef0.
3. When the flag at object offset 0x34 is clear, 0x25420 calls
   OnCmdAppBootStatNoti at 0x22eb8. It checks the context pointer at
   0x22ef4 and reads a 16-bit status at 0x22efc. Bits 0-2 clear select
   the branch labeled Virgin (0x22f18-0x22f64). The timer stops at 0x22f94.
4. The handler checks FindWindowW for AppMain (0x24ac0-0x24ac8).
   If absent it can sleep up to 30 times for 100 ms (0x24adc-0x24afc).
   After configuration work it requests Blue at 0x24c0c and AppMain at
   0x24c20 with the path at 0x61804. The wrapper calls CreateProcessW
   at 0x1ea94 via 0x53360 and COREDLL ordinal 493.

The synthetic peer is armed only after verified MicomManager entry. It
does not reply to register reads, firmware updates or other managers.
The acknowledgement-only experiment targets just the poll above. The
boot experiment also supplies one group 2 command 0 notification, reusing
the poll's manager nibble and using the minimal two-byte all-clear status.
This selects the branch identified above. Physical values, timing, ordering
and any additional fields on a real unit remain unknown.

#### Boot experiment and controls

The profiles use the original ULC path with `bRunExplorer=0`. Neither the
launcher nor the lab opens AppMain directly. In the following runs, the
kernel and four-volume image came from the same unmodified 9.1.3 update.

| Profile | Guest RX | Result |
|---|---|---|
| Default | 0 bytes | 134 timeout lines and no AppMain at tick 108384 |
| `--micom ack` | 38 bytes | 24 timeout lines and no AppMain at tick 108384 |
| `--micom boot` | 8 bytes | One ACK and one status frame. AppMain at tick 103653 and LG home at 146400. Other commands still timed out. |

An ACK alone reduced retries during the observation period. The boot
experiment also supplies the following board resources, only in this mode.

- After the boot notification, `physical_manager.dll` resets a flash device
  at 0xc09a18bc and reads settings at 0xc09a2364. The command writes at
  0xc09a18f8, 0xc09a1908, 0xc09a1944, 0xc09a19d4 and 0xc09a1a10 precede
  a halfword program at 0xc09a1f68. The [NOR model](../lab/nor.py) maps a
  control page and two initially erased settings sectors in private RAM.
  The observed run erased one sector and programmed two words. No file or
  physical flash backs this device. Other commands fail the experiment.
- The call at 0x246b8 reaches the COM4 path at 0x28674. The string reference
  at 0x286cc points to 0x5f914. Writes at 0x28a8c, 0x28ac4 and 0x28af8 sent
  109 bytes on UART3. Without transmitter interrupts the call had not returned
  by tick 246000. With IRQ 27 enabled it returned at 0x246c0 after eight
  acknowledged interrupts. COM4 now shares the interrupt scheduler.
- The AppMain wrapper returned 1 at 0x24c28 even in a run that did not
  reach AppMain entry by tick 260608. `au16550_dma.dll` reads UART0 IIR
  at 0xc0831724-0xc083172c and checks bit 0 at 0xc0831734. Zero selects
  0xc083179c and the driver repeatedly read modem status at 0xc08312f4.
  Setting the idle UART0 to no interrupt (IIR bit 0 set) let the guest reach
  AppMain. There is no Bluetooth peer. See the [Au1300 ports](https://codebrowser.dev/linux/linux/arch/mips/include/asm/mach-au1x00/au1000.h.html)
  and [UART flags](https://codebrowser.dev/linux/linux/include/uapi/linux/serial_reg.h.html).

The JSON distinguishes the four verified MicomManager call sites under
`micom.checkpoints`, PE entry under `applications` and LCD recognition under
`micom.home_ticks`. Both code checks match 128 bytes at the active physical
translation. The boot mode requires UpgradeManager, MicomManager and AppMain
in order, COM2 transmission, interrupt acknowledgement and input, plus the
known English six-tile area in lines 116 through 397 of the active 800x480
RGB565 display. A different language, theme or saved configuration may fail
this strict visual check. It excludes the clock. The test stops at the first
match or fails at the startup limit. The window stays open until closed.

In a separate run with SDL's dummy display, a synthetic mouse press and
release on Settings after the panel settled opened Audio Settings. An earlier
tap right after startup had no visible effect. The longer run subsequently
showed an Authentication key prompt. It remained unanswered. The home check
covers the first rendered menu only.

This demonstrates one sufficient path on the virtual board. Whether a real
MICOM would send this status after this poll, which other conditions can
start AppMain, and which subsequent messages are required for normal use
remain unknown. Bluetooth transport, GPS and tuner are unverified. For USB
playback with boot-poll see the [early Media tap](#natural-lg-resume-on-the-first-home-refresh).

#### Authentication key prompt

**Observation.** With 9.1.3, a fresh private MMC mapping and synthetic
`--micom boot`, the LG menu appeared at board tick 146400. The display
changed by 202400 and showed the Authentication key prompt at 204000.
No touch samples were delivered. The final image matched the earlier
run that opened Settings. Opening Settings is unnecessary to reproduce it.

**Observed trigger.** Code-verified hooks on the running guest established
this sequence. Addresses refer to MicomManager.exe unless specified.

1. The startup call at 0x24828 entered 0x21fbc and took the deferred
   path at 0x22018 to 0x1fd34. The alternative direct call at 0x22028
   was not observed. At tick 93363 the call at 0x1fee4 requested
   SetTimer with ID 2 and a 60000 ms interval. Board ticks count
   interrupt opportunities, not milliseconds.
2. At tick 178922 the timer dispatch at 0x29970 reached KillTimer for
   ID 2 at 0x29b70 and called 0x222fc from 0x29b8c. The call at 0x22304
   reached 0x21f30. This was the caller seen at runtime.
3. At tick 179526 the launch wrapper at 0x1ea44 was called from 0x21f74
   with the CodeChecker.exe path at 0x60708. The wrapper returned to
   0x21f7c and CodeChecker.exe reached its PE entry at 0x1af28 at tick
   179665. AppMain had earlier checked for a CodeChecker window at
   0x1278cc and requested a separate timer at 0x1278e8. The observed
   launch came from MicomManager.

The evidence links the delayed program launch and the subsequent visible
prompt in this lab run. It does not explain the underlying authorization
state of a physical radio or establish that a specific missing MICOM
response causes the prompt. No key was inspected, entered or guessed.
The prompt was left in place.

##### Who does what before input

The [Dacia Media Nav Evolution guide, page 20](https://cdn.group.renault.com/dac/ch/dacia-new-cars/user-manuals/Media-Nav-Evolution_Guide_DE.pdf#page=20)
describes the four-digit security code after loss of power.
[Renault's Media Nav Evolution manual, German section, page 82](https://world.e-guides.renault.com/sites/default/files/vehicule-multimedia-version/media-nav-evolution-nx1332-9_fra-deu-nld.pdf#page=178)
describes four empty positions, a numeric keypad and OK. The observed
9.1.3 screen has those features under the English heading "Authentication
key". This strongly supports the radio-code interpretation. The manuals
describe the user interface. They do not specify which component checks
the code or why the virtual unit asks for it.

**Process boundaries in 9.1.3.** Addresses below are virtual addresses
within the named image. These applications share virtual addresses,
so each local probe also checked code in the active physical mapping.

- MicomManager.exe opened COM2 (literal 0x66488, call at 0x2baa0)
  and set up a CE window class named MGRMCM (literal 0x65c6c,
  passed at 0x2b6d0 to the registration helper at 0x2b61c). The call
  at 0x2b718 creates its window. Timer 2 and the launch of CodeChecker
  belong to this process as described above.
- AppMain.exe looks up the CodeChecker window (literal 0x17fc98 at
  0x1278d0). The return at 0x1278d4 distinguishes finding a window
  from having called FindWindowW. This lookup is separate from the
  process launch by MicomManager.
- CodeChecker.exe registers its own window procedure at 0x1a7a0
  through RegisterClassW at 0x1a970. At 0x1a684 it selects the
  CodeChecker class (0x1d5e0). The CreateWindowExW call at 0x1a6b8
  requests an 800 by 480 window. ShowWindow at 0x1a6dc and
  UpdateWindow at 0x1a6e4 precede the GetMessageW and DispatchMessageW
  loop at 0x1aa50 and 0x1aa3c.

**Two interfaces must be distinguished.** MGRMCM is a window class.
CodeChecker contains FindWindowW calls for it at 0x19054 and 0x1a7f0
and PostMessageW calls at 0x19074 and 0x1a83c. The second pair belongs
to the WM_DESTROY path (message 2 at 0x1a7bc-0x1a7c0). Their presence
alone does not establish a message exchange while the prompt is idle.

`MGR1:` is a CE device name used as a CreateFileW argument in both
executables. See CodeChecker at 0x115e4-0x11608 and MicomManager at
0x203c4-0x203cc and 0x20480-0x20488. The ROM module drvmgr.dll exports
MGR_Open, MGR_IOControl and MGR_Close at 0xc09619f0, 0xc0961c08 and
0xc0961a04 respectively. A shared device prefix does not identify a
caller or imply that a request goes over the serial port. A search for
the literal UTF-16 device name `COM2:` found it in MicomManager and not
in CodeChecker. This does not exclude indirect communication.

**Scope of the measurements.** Use a fresh private mapping of the same
9.1.3 MMC for each run, no USB and no user input. Select `services`
with `--window` so the lab keeps running past LG home. The ordinary
headless run ends too early for this observation. The private checks
below used the board view callback to keep the guest running, ended
the session from the host and compared the display separately. No prompt
buttons were pressed. Local hooks checked the program counter
and matched up to 96 bytes of code on the same page against the
corresponding executable. Driver probes checked virtual and physical
addresses. These observations do not affect boot criteria. The regular
lab JSON does not report these extra sites.

| First observed milestone (board ticks) | boot | boot-poll |
|---|---:|---:|
| Successful COM2 open in MicomManager at 0x2baa8 | 75918 | 75918 |
| Nonzero MGRMCM window handle at 0x2b720 | 77411 | 77411 |
| Timer request at 0x1fee4 | 93363 | 92889 |
| AppMain lookup returned no window at 0x1278d4 | 107701 | 106758 |
| Timer cancellation at 0x29b70 | 178922 | 176854 |
| Launch wrapper call at 0x21f74 | 179526 | 177458 |
| CodeChecker entry at 0x1af28 | 179665 | 177597 |
| CreateWindowExW call at 0x1a6b8 | 179777 | 177875 |
| Window procedure entered at 0x1a7a0 | 179784 | 177881 |
| BitBlt via 0x1b734 | 186410 | 184642 |
| DrawTextW via 0x1b724 | 194435 | 192662 |
| CreateWindowExW returned a window at 0x1a6c0 | 206398 | 204696 |
| First GetMessageW at 0x1aa50 | 206534 | 204718 |

Window creation dispatched the window procedure and drawing calls
before CreateWindowExW returned. Entry into CodeChecker, a visible
screen and the message loop are distinct observations.

**Display control.** The two observation windows ended at tick 225024
for boot and 243200 for boot-poll, both with zero touch samples. No raw
COM2 traffic was saved. An initial direct RGB comparison was inconclusive
because a 16-bit display surface and a PNG loaded back into memory can
use different channel rounding. Two further runs without the extra PC
hooks used the same PNG encoder as the existing local reference. Sampling
every 320 ticks, the first byte-for-byte match to the untouched prompt
was at tick 204160 in boot and 202560 in boot-poll. The totals at the
respective cutoffs were 8 and 28 COM2 RX bytes, including 0 and 20
periodic acknowledgements. These are counts at different deadlines,
not rates. Acknowledging the periodic poll did not prevent the prompt
in this experiment.

**What was absent before input.** Both runs reached three BitBlt and
sixteen DrawTextW calls through the CodeChecker stubs above. Neither
run showed a CodeChecker call through its FindWindowW or PostMessageW
stub (0x1aaf8 and 0x1aa88), a return from its MGR1: open at 0x11608,
or either DeviceIoControl call at 0x1174c and 0x118ac. These are
observations at the named sites only. In the boot-poll control the
three driver probes were active early in startup. The last observed
MGR_IOControl entry was at tick 175782, before CodeChecker entered.
No MGR_Open, MGR_IOControl or MGR_Close entry was observed between
CodeChecker entry and the end of that control. That timing gives no
basis for attributing an earlier driver call to CodeChecker.

**Limits.** The simulated COM2 peer supplies synthetic boot traffic and
optional periodic acknowledgements. It is not a physical MICOM. The
private settings flash starts erased. Neither fact proves why the
firmware requests authorization. The observations establish a launch
and display sequence only. No input was submitted, no credential or
device payload was read by the probes, and no response was simulated
for the prompt. Where the code is checked, where state persists and
whether a particular radio's code applies to this guest remain unknown.

### Headless boot and tests

```sh
MEDIANAV_LAB_INPUT="${NK}" MEDIANAV_LAB_OUTPUT="/path/to/new-desktop.png" make -C lab desktop
make -C lab check smoke check-board
MEDIANAV_LAB_TEST_IMAGE="/path/to/upgrade/Storage Card" make -C lab check check-board
```

The output path must be new, which is checked before the boot. A successful
headless run saves the guest LCD alone and exits. Check the JSON fields
`os_booted`, `explorer_taskbar`, `entered` and, with an image,
`usb.configured` and `usb.sectors_read`.
The last test command enables local firmware checks with both `NK.bin` and
`System/Blue.exe`. It includes a combined MMC/USB boot and an Explorer test of
the compiled C app. The ULC tests cover an empty card and, if available,
`System/UpgradeManager.exe`. Allow a few minutes. The full LGU works here
too with the reader set up.

To reproduce the services, AppMain and navigation tests, supply the original
four-volume image without additional files. The default services test boots twice
using one private card mapping. A separate boot verifies the LG home screen
with a synthetic MICOM and a fresh private mapping. The Explorer tests double-click fixed
positions in the known Explorer layout, verify the program entry, then press
Back and compare the address bar with the original parent directory.
Use only a trusted image built from the unmodified update.

```sh
MEDIANAV_LAB_TEST_IMAGE="${ROOT}/Storage Card" MEDIANAV_LAB_TEST_STORAGE="${MMC}" make -C lab check-board
```

## Open the firmware bench

Use a trusted local copy of the [documented 9.1.3 build](analysis-913-phase2.md).
For the fastest start, point the lab at an already extracted `Storage Card`
containing `NK.bin` and `System/Blue.exe`. No reference repository is needed
for these two files. Change the absolute path to your own work directory.

```sh
export MEDIANAV_WORKDIR="${HOME}/media-nav-evolution-mod"
CARD="${MEDIANAV_WORKDIR}/extracted/913/upgrade/Storage Card"
MEDIANAV_LAB_INPUT="${CARD}" make -C lab bench
```

Alternatively use the full `upgrade.lgu`. The existing LGU reader needs the
external MediaNavMods checkout described in the [README](../README.md).
If absent, prepare it once outside this repository. The tested revision is
`5400541e340e6368a7fbd86c4ccd14d3768694b9`.

```sh
mkdir -p "${MEDIANAV_WORKDIR}/thirdparty"
git clone https://github.com/yosicovich/MediaNavMods.git "${MEDIANAV_WORKDIR}/thirdparty/MediaNavMods"
git -C "${MEDIANAV_WORKDIR}/thirdparty/MediaNavMods" checkout --detach 5400541e340e6368a7fbd86c4ccd14d3768694b9
```

```sh
BASE="${MEDIANAV_WORKDIR}/firmwares/gps-carminat-com/upgrade.lgu"
MEDIANAV_LAB_INPUT="${BASE}" make -C lab bench
```

The archive path takes longer and uses more RAM. It checks the full package
hash, uses the existing reader and decompresses only the two needed members
in memory. A B-min package lacks NK.bin. Select the extracted BT5 Blue.exe
with the `blue` command to test that variant separately.

| Host tab | Action and result |
|---|---|
| NK.bin trace | Read the serial output captured during early boot. The test stops at the OEMInit completion message. |
| Blue.exe A/B | Press **Add buffer** five times. BT5 should run while the original is paused. At eleven both should run. **Complete one** injects a completion. **Drain queue** empties both queues. |
| C application | Use the independent 800 x 480 guest surface. Its Exit button closes the entire bench. |

![A/B bench after six input buffers](lab-bt.png)

Use the same inputs for repeatable headless checks. All Makefile paths in
environment variables should be absolute because Make changes into `lab/`.

```sh
MEDIANAV_LAB_INPUT="${CARD}" make -C lab firmware
MEDIANAV_LAB_TEST_IMAGE="${CARD}" make -C lab check
```

For individual commands run `make -C lab setup` first. The runner prints JSON,
accepts `--silent` or `--verbose`, and returns nonzero on errors. See `--help`
for environment equivalents. These commands do not update a device or write
firmware. Use a fresh path for any redirected report.

```sh
PY="${PWD}/lab/.venv/bin/python"
"${PY}" -I lab/main.py boot --input "${CARD}/NK.bin" --verbose
"${PY}" -I lab/main.py blue --input "${CARD}/System/Blue.exe"
"${PY}" -I lab/main.py exports --input "${CARD}/NK.bin" > "${MEDIANAV_WORKDIR}/coredll-913.json"
"${PY}" -I tools/pe_imports.py "${CARD}/System/Blue.exe" --ordinals "${MEDIANAV_WORKDIR}/coredll-913.json" --filter waveOut
```

## Build your own application

Copy [radio.c](../lab/apps/radio.c) to a local working directory, edit it and
use `demo --input` for repeated compile/run cycles. The supplied
[ce.h](../lab/apps/ce.h) is automatically on the include path. Each `build`
needs a new output file. Use trusted code only. Unicorn and the local compiler
are development tools. They provide no security isolation.

```sh
PY="${PWD}/lab/.venv/bin/python"
APPDIR="$(mktemp -d)"
cp lab/apps/radio.c "${APPDIR}/myradio.c"
"${PY}" -I lab/main.py demo --input "${APPDIR}/myradio.c"
"${PY}" -I lab/main.py build --input "${APPDIR}/myradio.c" --output "${APPDIR}/myradio.exe"
"${PY}" -I lab/main.py run --input "${APPDIR}/myradio.exe"
```

### Run the compiled app inside Windows CE

After `make -C lab setup`, use the following commands with a local kernel.
The small image requires only the test program. This avoids rebuilding the
whole firmware tree on each edit. To test your own C source, add
`--input "/path/to/your.c"` to the build command.

```sh
NK="/path/to/upgrade/Storage Card/NK.bin"
TESTDIR="$(mktemp -d)"
mkdir "${TESTDIR}/Storage Card2"
lab/.venv/bin/python -I lab/main.py build --output "${TESTDIR}/Storage Card2/VirtualRadio.exe"
MEDIANAV_LAB_INPUT="${TESTDIR}" MEDIANAV_LAB_OUTPUT="${TESTDIR}/apps.img" make -C lab storage
MEDIANAV_LAB_INPUT="${NK}" MEDIANAV_LAB_STORAGE="${TESTDIR}/apps.img" make -C lab desktop
```

Open **My Device**, then **Storage Card2** and double-click **VirtualRadio**.
The original CE loader runs the MIPS executable and the guest handles its
window and drawing calls. The example starts at 98.4 MHz. Press **+** for
98.5 MHz, then **EXIT** to return to Explorer. The FM dial is a simulation.
This path was exercised with the 9.1.3 kernel and is included in the optional
firmware tests. It has no installation step on the physical radio.

### Native CE runtime probe

[probe.c](../lab/apps/probe.c) runs under the 9.1.3 CE desktop on the
emulated MIPS main CPU. It uses all 32 import slots in the existing
single-file builder. It needs full CE. The standalone `demo` and `run`
commands lack the required APIs.

Set `NK` to the absolute path of the original 9.1.3 `NK.bin`. From the
repository root, build a temporary FAT32 stick with four known test bytes.

```sh
make -C lab setup
work="$(mktemp -d)"
lab/.venv/bin/python -I lab/main.py build --input lab/apps/probe.c --output "${work}/Demo.exe"
lab/.venv/bin/python -I - "${work}" <<'PY'
import sys
from pathlib import Path
from pyfatfs.PyFat import PyFat
from pyfatfs.PyFatFS import PyFatFS

stick = Path(sys.argv[1]) / "stick.img"
stick.touch(exist_ok=False)
fat = PyFat()
fat.mkfs(str(stick), 32, size=64 << 20, volume_id=121)
fat.close()
with PyFatFS(str(stick)) as volume:
    volume.writebytes("/Demo.exe", (stick.parent / "Demo.exe").read_bytes())
    volume.writebytes("/PROBE.BIN", bytes.fromhex("00 5A C3 FF"))
PY
MEDIANAV_LAB_INPUT="${NK}" MEDIANAV_LAB_USB="${work}/stick.img" make -C lab desktop
```

In **My Device** open **MD** and double-click **Demo**. Tap a color bar
to display the release coordinates in screen pixels. **EXIT** at the top
right frees the buffer and returns to Explorer.

**Observed on 9.1.3 in the lab.** The 6,144-byte executable reserved and
committed 16 MiB and checked one word per 4 KiB page before reusing the
start of that memory for a 320 x 200 RGB565 image. CE scaled the eight
bars to 100 pixels each across the 800 x 480 display. The white stripe
moved. Composing the frame off-screen kept the labels visible during
scaling. The first four bytes of `\MD\PROBE.BIN` appeared as `005AC3FF`.
A missing file reports `OPEN FAILED`, a short or failed read `READ FAILED`.
The optional board test sent a tap at (327, 176). Both the guest display
and serial output showed `TOUCH  327 / 176`. After **EXIT**, the Explorer
address bar matched the original `\MD` view.

The first two `GetTickCount` samples were 118492 and 127716 ms.
`GetLocalTime` read 12:00:00 in both. The tick counter measures guest
time. These observations establish neither clock accuracy nor speed on
the radio. No game code or data is involved.

### Native CE game

The goal is DOOM as a native program for the MIPS main CPU. Two steps use
[doomgeneric](https://github.com/ozkl/doomgeneric) at a pinned revision. The
scripts fetch it into a private directory outside the repository. Only the
CE layer is in Git, under GPL-2.0 like the engine. No game data is included.

`lab/ce_title` shows only the title picture. `lab/ce_play` contains the
single-player game with touch controls. Use the free Freedoom data or your
own IWAD. Commercial, registered and shareware data are told apart by
their maps.

```sh
make -C lab setup
lab/.venv/bin/python -I lab/ce_play/build_play.py --work /absolute/private/path \
  --iwad /absolute/path/to/freedoom1.wad --self-test
```

The script prints the path of a FAT32 stick with `Play.exe` and `PLAY.WAD`.
Use it in the [desktop profile](#boot-the-windows-ce-desktop) and open **My
Device**, **MD**, **Play**. Each side of the picture has six buttons. Hold
**Vor**, **Links**, **Rechts**, **Zurueck**, **Seit**, **Feuer** or **Laufen**.
Tap **Start**, **Waffe** and **Ende**. **Nutzen** opens doors and restarts
the map after death. The program handles one finger at a time.

**Checked without firmware.** The self test runs the linked program on the
emulated MIPS CPU with substitutes for the CE calls. It starts a game, moves,
fires, selects every weapon, completes each map of the first episode or all
30 regular maps, respawns on the same map and leaves. Files, memory, the
window and the touch capture are released, also in eight error cases. The
test sets the values for a completed map and for death directly.
Freedoom 0.13.0 phases 1 and 2 and the shareware 1.9 data passed.

CI does not download the engine, so it cannot build these two programs. Run
both self tests after a change to `lab/apps/ce.h` or `lab/build.py`.

**Open.** The game has not run under the CE kernel yet, neither in the
desktop nor from LG. There is no sound, status bar, intermission, menu or
saved game. Nothing here measures the speed of the radio.

### Compiler and standalone demo limits

The experimental build uses Zig's Clang and LLD to compile one freestanding
C translation unit for little-endian MIPS II, soft float, 16-bit wide characters.
It emits a fixed-base PE32 at 0x10000 with machine 0x166, subsystem 9 version
6.0 and COREDLL ordinal imports. The entry function is `int start(void)`.
There is no CRT, dynamic loader, relocation support, threads or exception
unwinding. Use only the subset exercised by the example.

In the standalone `demo` and `run` commands, the process emulator limits
each turn to 200,000 instructions and one second. The host implements
one window, a small GDI subset, centered single-line text with substitute
fonts, WM_PAINT and WM_LBUTTONUP. Other APIs, general message dispatch and
real window callbacks are unsupported. Unsupported calls stop execution.
Drawing outside 800 x 480 also stops the guest, where real GDI would clip.
Only fonts can be selected and only solid brushes can fill. Drawing calls
require an acquired handle from GetDC. The lab uses a shared display
context and tracks acquisitions by window. Deleted object handles
and fully released display context handles stay invalid throughout the run.
Invalid handles, including attempts to delete a selected or stock font, stop
the guest with an explicit diagnostic. Floating-point arithmetic and 64-bit
division can require compiler helper functions that are not linked. Operations
that need these helpers fail at build time with an undefined symbol.

For another call, check its ordinal with `exports`, add the prototype to
`ce.h` and add the binding in [build.py](../lab/build.py). For standalone
support, also implement the call in [display.py](../lab/display.py) and add a test. Use
`--verbose` to compare executable hashes. The example PE is **unverified on
the actual radio**. There is no installation step or auto-launch package.

For a vendor SDK workflow, [Visual Studio 2008 Smart Device development](https://developer.toradex.com/windows-ce/knowledge-base/how-to-setup-development-environment-for-wince-and-vs2008/)
supports CE 6 with an appropriate installed SDK. A [MediaNavMods project](https://github.com/yosicovich/MediaNavMods/blob/5400541e340e6368a7fbd86c4ccd14d3768694b9/ce/medianav/button/bouton.vcproj)
targets `DbAu13xx (MIPSII)`. The linked Toradex guide describes an ARM platform,
so its SDK is unsuitable for this device. A matching MIPS SDK is not included.
[Platform Builder for CE 6](https://news.microsoft.com/source/2006/11/01/microsoft-announces-worldwide-availability-of-sixth-generation-windows-embedded-ce-6-0/)
uses Visual Studio 2005 for OS development. An isolated x86 Windows VM under
KVM can host legacy development tools if you have them.

## What the kernel test covers

The [QEMU MIPS board list](https://www.qemu.org/docs/master/system/target-mips.html)
and [CERF catalog](https://cerf.cx/devices/) have no matching Media Nav board.
KVM on x86 cannot execute the MIPS guest directly. The lab uses
[Unicorn](https://www.unicorn-engine.org/) for CPU emulation.

The loader checks the [CE B000FF records](https://cerf.cx/articles/rom-containers/),
their lengths, sums, address ranges, overlap and entry point. It reads the
single XIP region's ROMHDR, TOC and uncompressed COREDLL export directory.
Execution requires the exact kernel SHA-256 below. Startup begins at the BIN
entry, with a generic MIPS32 CPU, 256 MiB modeled RAM, UART2 TX ready, stored
GPIC configuration, scratch registers, synthetic PLL value 56 and stable
oscillator status. See [Linux Alchemy register definitions](https://github.com/torvalds/linux/blob/master/arch/mips/include/asm/mach-au1x00/au1000.h)
and [UART offsets](https://android.googlesource.com/kernel/msm/+/6d72b7952fa7d7c61d021398970c29afde6a4443/include/asm-mips/mach-au1x00/au1000.h).
These are test inputs. Neither the CPU ID nor clock readings represent the
hardware. The short `boot` and `bench` traces still stop at OEMInit with
`os_booted` false and a five-million instruction budget.

### Desktop boot evidence and limits (2026-12-29)

- Tested the documented third-party 9.1.3 package and its extracted kernel.
  NK.bin SHA-256 `f313bd6763f63a59ed7e7ba536e6bd940b220b94018833c76fe616121ebf1f5f`.
  106 records, entry 0x80100004, 1,934 named user COREDLL exports.
- The guest handles the write to 0xd001fef8 through its TLB refill vector.
  The board build uses a 32-entry TLB, exception delivery, branch delay
  handling, synthetic CP0 Count and interrupts. The timer is due after 6,000
  guest instructions and also interrupts loops that only compute or wait.
  With an extracted kernel, `MEDIANAV_LAB_INPUT="${NK}" make -C lab boot-psc`
  tests startup through the PSC1 SPI initialization message. The diagnostic
  `explore` profile only implements the early board and exits nonzero at an
  unsupported operation.
- The desktop profile sets the boot argument `bRunExplorer=1` in RAM. It
  checks entry into GWES, the LCD driver and Explorer using both virtual and
  physical addresses, the serial taskbar message and a known banner hash in
  the active RGB565 framebuffer. Only then does it report an OS boot.
  Mouse events feed calibrated samples at the touch driver's PDD/MDD boundary.
- The device model covers the observed startup sequence and a subset of
  [EHCI](https://github.com/torvalds/linux/blob/master/include/linux/usb/ehci_def.h)
  and [USB bulk-only mass storage](https://www.usb.org/sites/default/files/usbmassbulk_10.pdf).
  Timing is synthetic. The optional LG profile models synthetic MICOM input
  and a volatile settings area. Physical flash, 3D acceleration, GPS, tuner,
  Bluetooth transport and the external audio codec are outside this model.
  The optional [guest monitor](#guest-i2s-audio) follows PSC2 TX DMA.

### Optional Nav menu

Set `ROOT` to the extracted upgrade directory and `MMC` to the internal
image, both absolute paths. Start the LG window in the emulator.

```sh
MEDIANAV_LAB_INPUT="${ROOT}/Storage Card/NK.bin" MEDIANAV_LAB_STORAGE="${MMC}" \
  MEDIANAV_LAB_MICOM=boot-poll MEDIANAV_LAB_WINDOW=1 MEDIANAV_LAB_NAV_MENU=1 \
  make -C lab services
```

The equivalent option is `--nav-menu`. It defaults to off and requires
`services --micom boot` or `boot-poll` with `--window`. Use `--no-nav-menu`
to override the environment. Tap **Nav** on the verified English 9.1.3
home screen. Both ends of the tap must be in the tile. The host pauses
the guest while the menu is visible. Escape goes back one level.

- **Navigation** forwards the original press and release to CE. Original
  prompts, including the driving warning, stay in the normal LG flow.
- **Farbjagd** runs a locally compiled MIPS application in the separate
  lab GUI backend. Tap the orange square nine times in sequence. A miss
  on a different square resets the score. Choose **Ende** to return.
- **Hardware** shows the emulated CPU model, mapped RAM, display format,
  RTC and touch counts, synthetic MICOM profile, COM2 byte counts, storage
  activity and optional PCM count. The model and memory size describe the
  lab configuration. Counters are sampled on entry. **In Bericht aufnehmen**
  keeps the latest selected sample under `kernel.lab_snapshot` in the
  usual JSON output at exit. Omit silent mode to see it. No export or
  network transfer is initiated. The snapshot omits paths, identifiers
  and raw traffic. Other parts of the normal boot report can contain
  local paths and serial diagnostics. Share only the selected object.

**Observed with 9.1.3.** A dummy SDL window on the original boot-poll
home screen accepted all nine hits, returned to the menu and collected a
snapshot with zero guest touch samples. After returning home and selecting
Navigation, CE recorded exactly two samples and displayed the normal
caution screen. The test stopped there. This is a lab window feature.
It neither replaces the installed navigation program nor measures the
physical unit. Standalone CE compilation uses the same build command as
the other examples with `--input lab/apps/Farbjagd.c`.

### Navigation startup observation

A separate test used an unmodified copy of the update's `Storage Card4/NNG`
directory on a FAT32 image. Launching `\MD\NNG\nngnavi.exe` in Explorer
reached the executable's entry at 0x00ae9920. A diagnostic trace recorded
file requests for `sys.txt`, `data.zip`, `branding.zip`, device configuration
and `\Storage Card2\nng\save\preloads\preloadmgr_A.prl`. A request alone
does not establish that the read succeeded.

With the internal image built from the update, all 6,881 files on the four
partitions matched the extracted input byte for byte. CE displayed the four
drives alongside the USB device. Creating a folder on Storage Card2 changed
four sectors in a test session. Reopening the image confirmed the folder was gone.
Launching `\Storage Card4\NNG\nngnavi.exe` reached the same entry point
and was followed by writes to Storage Card2 and Storage Card4. The initial
test stalled with Explorer still visible. The serial log reported that
`SPI_GETBOOTMENAME` was unsupported during a device information request.
After enabling timer interrupts in chained translation blocks, the repeated
test reached the same entry point, recorded 555 sector writes in private
memory and kept Explorer responsive. Pressing Back returned to
`\Storage Card4`. The device information warning persisted. The tested
update has no `NNG/content/map` files. Neither map display nor routing has
been confirmed.

### What the Bluetooth test proves

The lab accepts only the [known original and BT5 hashes](packages-x01-x02.md).
It reconstructs both variants in private memory and checks both digests before
running WinPlay at 0x27110 and the message loop at 0x266cc. It supplies
prepared headers, a connected session, a synthetic PCM source and single-threaded
COREDLL substitutes. The downstream filter and internal log sink are stubbed.
A completion is a simulated WOM_DONE followed by a loop exit.

The automatic test checks that 20,480 bytes alone produce no write, adds
four bytes and submits 13 more complete buffers, then drains the queue.
It repeats this cycle to wrap the 25-slot ring. In both cycles the original
issued waveOutRestart at 11 pending buffers and BT5 at 5. Both issued
waveOutPause at zero. This confirms the branch behavior under the stated
conditions. Real latency, dropouts, update safety and rollback remain untested.

### Bluetooth command timing

Use the verified original 9.1.3 or BT5 file. The default `blue` comparison
above is unchanged. The separate timing test also derives BT3 in private
memory and checks its SHA-256. No patched file or trace is written.

```sh
make -C lab setup
lab/.venv/bin/python -I lab/main.py blue-timing \
  --input "${ROOT}/Storage Card/System/Blue.exe" --rate 48000 --peer-ms 0 --gap-ms 350
```

The rate can be 44100 or 48000 Hz. The peer delay is 0 to 100 ms and the
extra gap after block 16 is 0 to 5000 ms. The environment equivalents are
`MEDIANAV_LAB_RATE`, `MEDIANAV_LAB_PEER_MS` and `MEDIANAV_LAB_GAP_MS`.
Every run includes a regular stream. Use `--gap-ms 600` for a longer stall.

**Observed with the local 9.1.3 executable.** The input is an internal
message at Blue.exe 0x2f2b0, read at 0x2f2c8. An initialized, connected
session is supplied. The actual MIPS dispatch selects these branches.

| Input | Message | Dispatch call | Handler | Operation | Steps to queue |
|---|---|---|---|---|---:|
| Play | 0x1070502 | 0x2f348 via 0x20a60 | 0x2084c | 0x44 | 391 |
| Next | 0x1070301 | 0x2f368 | 0x1f1bc | 0x4b | 119 |
| Previous | 0x1070401 | 0x2f358 | 0x1f224 | 0x4c | 98 |
| Pause after play | 0x1070201 | 0x2f4fc | 0x1efbc | 0x46 | 172 |

The handler at 0x1efbc checks state at 0x1f0e8. Repeating the same message
after pause produced play (0x1f118) instead of pause (0x1f138). The request
builder at 0x1ed00 checks link state and writes primitive 0x202, the operation
at offset 5 and state 2 at offset 6 (0x1ed48..0x1ed7c). The call at 0x78e28
submits class 0x11b. The test substitutes allocation and the scheduler queue
in RAM. It counts instructions in the guest code range until this boundary,
including the lab jump stubs. Counts depend on the fixture and execution path.
The play path requests timer 12 for 3000 ms at 0x182d0. Enqueue occurred
in the same invocation without waiting for timer expiry.

All three builds gave the same step counts. Dispatch did not call a wave
operation or change the live queue synchronously. Independently calling
WinPlay stop at 0x27028 with 14 pending headers requested waveOutReset
at 0x2705c then waveOutPause at 0x270ac. The test supplies successful
wave calls and returns the cancelled headers through the real callback.
This does not establish that a remote pause notification reaches that stop.

**Model.** A synthetic peer consumes the queued operation, starts or stops
supplying PCM and tags blocks with a track number. The tags measure when
the new track reaches the front of the simulated queue. The model assumes
an unchanged PCM stream across track switches and no flush on pause.
It feeds 5121 frames per stereo PCM16 block at the chosen rate. Completion
uses the actual WinPlay callback. At a tie, input arrives before completion.
Times start at the simulated command, with zero transport time except the
selected response delay. Instruction counts are a separate measurement.

| Variant | First restart at 48 kHz, no delay | Extra gap 350 ms | Extra gap 600 ms |
|---|---:|---|---|
| Original | 1173.56 ms | continuous | continuous |
| BT5 | 533.44 ms | continuous | underrun |
| BT3 | 320.06 ms | underrun | underrun |

In the same synthetic stream, only the queued blocks left after one
normal inter-arrival interval can cover an extra gap. For N blocks this
gives (N - 1) x 5121 frames of margin. Paired 9.1.3 trials at each of
the following adjacent whole-millisecond inputs confirmed where the
first underrun occurs. The model accepts input first at an exact tie.

| Rate | Original, last continuous / first underrun | BT5 | BT3 |
|---|---:|---:|---:|
| 48000 Hz | 1066 / 1067 ms | 426 / 427 ms | 213 / 214 ms |
| 44100 Hz | 1161 / 1162 ms | 464 / 465 ms | 232 / 233 ms |

At 48 kHz with zero peer delay and regular input, the simulated pause
tail equalled the startup time in the first table. A 426 ms stall on
BT5 reduced that tail to 107.44 ms because the source did not catch up.
With a 427 ms stall WinPlay ran dry, refilled and the tail returned to
533.44 ms. The queue fill when pause arrives matters even at a fixed
threshold. These are isolated playback scenarios, not measured network
tolerances.

#### Incoming stream suspension

A separate experiment (`remote_suspend` in the JSON) injects one
synthetic AVDTP Suspend indication into Blue.exe after sending pause.
This is an audio stream event, distinct from an AVRCP command confirmation.
The run enters the original HandleAvSuspendInd at 0x1b4a8, downstream of
the Bluetooth packet decoder. It assumes one active WinPlay filter and
one stream in state 3. The label, stream handle and window are test IDs.
Whether and when a real phone sends this event remains unknown.

| 9.1.3 virtual PC | Observation in the isolated process |
|---|---|
| 0x1b508, 0x1b578, 0x1b584 | Checks stream handle and state. |
| 0x1b5b0..0x1b5d8, 0x783f0 | Emits response 0x1c, result zero, to scheduler class 0x11a. |
| 0x1b5e4, 0x1b5f8, 0x1b5fc | Sets both state fields to 2 and requests notification 0x3070901. |
| 0x33758, 0x8a2fc | PostMessageW (COREDLL ordinal 865) gets message 0x8066 and that notification as wParam under the chosen window mapping. |
| 0x1b58c, 0x1b644, 0x1b67c | Repeating Suspend in state 2 returns error 0x31 and posts no second notification. |

In each build pause still took 172 steps to enqueue. Immediately after
the handler returned, all 11, 5 or 3 pending headers respectively were
still queued. Neither indication issued a wave call. When the test then
supplied WOM_DONE for each header, WinPlay called waveOutPause at zero.
PostMessageW returned success in the fixture.

#### Deliver the notification to AppMain

Use a Storage Card directory or the full original LGU as input to also
exercise the pinned 9.1.3 AppMain.exe. Giving only Blue.exe keeps the
experiment limited to that process.

```sh
lab/.venv/bin/python -I lab/main.py blue-timing --input "${ROOT}/Storage Card" --gap-ms 600
```

**Observation.** Blue.exe looks up window 2 using the name at 0x10fc98
(Homer, lookup at 0x33684..0x336b4). AppMain names HOMER at 0x10b958
and sets its procedure at 0x10b954..0x10b960. The test passes the four
arguments observed at PostMessageW to that procedure at 0x10bb2c in a
separate MIPS process. The object pointers and handles are synthetic.
It tries both values of the flag at offset 0x6d0 checked at 0x1129bc.

- The procedure recognized 0x8066 at 0x10bcc4 and called 0x112988 at
  0x10bd08. With flag 0 the branch at 0x1129d4 went to the epilogue.
- With flag 1 it reached 0x113c28 via 0x113b2c. A local substitute for
  CmnDll.DbgDebugPrint saw 0x3070901. The equality branch at 0x113cd4
  went directly to the return path at 0x115760.

Both runs returned zero with identical before/after snapshots of writable
memory outside the stack. Neither issued another command. The experiment
delivers one message synchronously and cannot rule out other messages,
timers or threads changing playback.

**Open.** The timings exclude LG touch handling, HCI radio, phone, SBC
decoding, message delivery time and physical speaker timing.
The lower threshold shortened the simulated start. A faster command or a
shorter audible pause on the car is unproven.

#### Which messages stop WinPlay?

**9.1.3 observations.** The `stop_trials` section of `blue-timing`
uses a connected synthetic session with one active filter. The original
dispatcher at 0x2f2b0 took two distinct routes to filter operation 5.

| Internal message | Executed calls up to the filter dispatcher |
|---|---|
| 0x1070503 stop | 0x2f378 -> 0x1f174, 0x1f1a0 -> 0x1ee64, 0x1eef4 -> 0x25d28 |
| 0x1070505 navigation stop | 0x2f3d8 -> 0x1cd04, 0x1cdcc -> 0x25d28 |

With filter state 3, slot +0x20 of the table at 0x10f328 points to
0x27028. The indirect call at 0x26100 reached that routine. It requested
waveOutReset at 0x2705c and waveOutPause at 0x270ac. The controls end on
return from dispatch at 0x1eefc or 0x1cdd4, before teardown. Static
inspection also finds operation 5 at 0x1adc0 (AV start indication) and
0x2b590 (SPP stop). These two alternatives were not replayed.

**Comparison.** Pause after Play, including the accepted simulated Suspend,
and the Next and Previous requests did not enter 0x27028. The queued
headers and playing flag survived. No phone or subsequent unsolicited
track notification was involved. This does not exclude other asynchronous
routes to Stop.

**Lab-only proposal.** Discard queued output on confirmed suspension.
For a track change first establish a reliable boundary between old and new
PCM. A key press alone is insufficient. The experiment assumes that
boundary for Next and Previous. It directly invokes the existing WinPlay
stop routine and returns pending headers via simulated WOM_DONE. It does
not issue a full session stop. A single stereo frame still remained in
the partial buffer (byte count at state +0x334, read at 0x271a8 and
updated at 0x27250). Reset alone therefore leaves stale input. The model
clears that count in private memory after completion. The next 20480 bytes
no longer submit a header until four more arrive. Playback restarted
after 11, 5 and 3 fresh headers respectively. Discarding avoids the
modeled tail but does not reduce refill time. Concurrent callbacks,
locking and a real peer boundary remain open. No installable change
or update package was made.

#### Is an AVDTP Start a reliable track boundary?

Run the same blue-timing command above. The new `boundary_trials` report
is a separate, bounded experiment with the pinned Blue.exe variants,
not a new discard implementation. It replays synthetic indications
downstream of the radio decoder. The stream and configuration objects
are fixtures; the phone is absent.

**Observed in 9.1.3.** A synthetic accepted Suspend (stream 3 -> 2) and
its rejected repeat (error 0x31) leave the queued headers, one partial
stereo frame and the WinPlay playing flag intact. Start handler 0x1aca0
checks the matching handle and stream state 2 at 0x1ad98. A Start in
state 3 is rejected with 0x31 and does not change output. For a suspended
stream, the byte at session +0x268 -> +0x11c selects the restart path:

| Fixture condition | Original code reached | Output |
|---|---|---|
| Start in state 2, flag 0 | 0x1ada8 -> 0x1af88 -> 0x1afc8 | response 0x1a success, stream 3, posts 0x3070801 and 0x3071101, retains old PCM |
| Start in state 2, flag 1 | 0x1adc0 -> 0x27028 -> 0x1adf0 | waveOutReset and waveOutPause, headers still pending, partial count 4 |

The flag-1 probe stops **before** the subsequent close/open/start chain
and before the Start response. It does not claim successful restart or
identify the real source of that flag. Playback status indication
0x1dc98 saves status at remote +0x218 and posts 0x3070801 for status 1,
otherwise 0x3070901 (tested 0, 1, 2). It too leaves output unchanged.
A static search of diagnostic names found playback, system and volume
notifications, but no named track-change handler. This does not exclude
an unnamed handler or later asynchronous event.

**Callback negative controls.** Across BT11, BT5 and BT3 the actual
WinPlay callback at 0x266cc decremented the byte at state +5 after
WOM_DONE regardless of the previous ownership of the header.
Submitting one new full block before the reset callbacks drain
restarted output with threshold+1 headers, including the old headers.
A valid late completion decremented this total to threshold.
After all callbacks drained, an injected duplicate at zero wrapped the
count to 255. In a separate fixture with 25 new headers, including a
reused old header, a duplicate old callback left the simulated driver
queue at 25 and the guest count at 24. These are deliberately injected
duplicates, not evidence that the actual CE wave driver emits them.
The existing reset left partial count 4; the fixture cleared it only
in private memory.

**Conclusion.** No safe universal track-change discard trigger has been
proved. Start/Suspend and playback status describe stream or playback
state, not track identity. Accepted Suspend is a candidate for a
transport pause boundary, not a title-change guarantee. A
counterfactual discard needs a verified input boundary, exclusion of
new PCM until all old headers are returned exactly once, and clearing
the partial count under appropriate synchronization before refilling.
Header reuse prevents a naked header address from identifying a stale
callback. Real phone ordering, driver completion guarantees, and
locking are still unverified; no firmware or update package was changed.

#### Track-change notification and two stereo markers

**Stronger evidence than the name search above.** The original 9.1.3
Blue.exe does handle a track event. See the Bluetooth SIG
[AVRCP tables 6.31-6.32 and Appendix H](https://files.bluetooth.com/wp-content/uploads/dlm_uploads/2024/10/AVRCP_v1.6.3.pdf#page=64).
Each variant in `boundary_trials` includes `notifications`. The inputs
are synthetic and start inside the response handler. The lab models
an outstanding transaction with automatic re-registration disabled.
It replays only the queued indication into the original dispatcher.

1. With no pending registration object, 0x705dc checks the transaction
   label and response 0x0d (CHANGED). Event 2 and length 22 select
   0x529a8. The eight identifier bytes are reversed by 0x78e3c.
   A wrong label, wrong length or INTERIM on this branch did not enqueue
   the indication. A separate path at 0x70644 also calls the builder on
   INTERIM with a pending request. Never treat the common builder alone
   as proof of a change.
2. Primitive 0x821e enters 0x20e24 -> 0x20f7c -> 0x20080. With a nonzero
   first internal byte, the handler copied eight bytes to remote +0x235
   and +0x219. With an all-zero identifier or a different nonzero
   identifier ending in zero on the wire, the old copies survived.
   The comparison at 0x200e8 passes length **one**. A zero identifier is
   permissible without browsing. After a successful synthetic 0x8201
   confirmation, a repeated or ignored identifier still yielded request
   0x20c with the cached identifier. Events 3 and 4 (end/start) yielded
   0x821f and 0x8220. None of these cases reset WinPlay.
3. At 0x27174 and 0x2718c both stream gates (+0x11c and +0x11d) must
   be open to accept PCM. Play in the fixture scheduled timer 12 at
   3000 ms. 0x18274 sets the first gate and arms that timer. The next
   and previous handlers call 0x1ed00 without closing either gate.
   The gates remained open during the track-change test.

**Sample-level control.** The fixture filled the queue and submitted
1024 old stereo frames, then 5121 different stereo frames after each
event. It checked the actual WAVEHDR size and every signed little-endian
sample in both channels. After Next, Previous, Pause, event 2 or reset
and drain alone the next header contained 1024 old then 5121 new frames.
Only the private reset, drain and explicit partial-count clear yielded
5121 exclusively new frames. At 48 kHz the old fragment alone is
21.33 ms. This is a chosen input, not a measured phone delay.

**Limit.** Event 2 with CHANGED is a candidate for a logical transition.
No sample timestamp, proof of subscription on a particular phone or
ordering relative to delayed A2DP data has been established. It is
unsafe to infer a PCM cut solely from this message or a changed UID.

#### Pause after an accepted Suspend

The `pause_trials` section of `blue-timing` runs the pinned 9.1.3 Blue.exe
at the selected rate. This isolated MIPS experiment has no CE kernel,
phone, real wave driver or simultaneous threads. It writes no executable
or update. It models what would happen **after** a successful incoming
Suspend. A remote command alone gives no such guarantee.

**Observed code and calls.** The handler called at 0x1c8fc accepts a
matching Suspend (stream 3 to 2, response 0x1c, result 0, UI post
0x3070901). It does not reset output. A repeat returns 0x31 without a
second post. The WinPlay table at 0x10f328 has Stop at +0x20 and the
PCM filter at +0x24. The experiment records Enter/LeaveCriticalSection
on 0x10ff3c at selected sites. The calls are modeled, with no exclusion
provided by the emulator.

| Execution path | Inside 0x10ff3c | Outside in this trace |
|---|---|---|
| PCM filter 0x27110 | Select slot, initialize +0x330/+0x334 at 0x266a8/0x266ac, increment pending byte +5 at 0x272b4 | Copy at 0x271fc, grow partial at 0x27250, clear at 0x27360 and advance slot +6 at 0x2736c |
| Message thread 0x266cc, passed to CreateThread at 0x26aac | WOM_DONE clears header state, decrements +5 at 0x26788, pauses on zero | GetMessageW waits outside the lock |
| Filter lifecycle | Close calls waveOutClose under the lock | Stop clears playing at 0x27050. Close clears +5 and +0x334 at 0x26eac and 0x26eb8 after leaving |

**Who feeds the filter?** The APP task registered at 0x248cc uses
0x2ebf4 as handler. Class 0x11a goes through 0x2ed1c to 0x1c670.
Its jump table at 0x1c6c0 handles media (0x800d via 0x1c764), Suspend
(0x800a via 0x1c8fc) and Start (0x8008 via 0x1c89c). The state check
at 0x19714 precedes the call to the first filter at 0x19748. With the
SBC decoder first, its path at 0x253f0 calls the next filter directly
through slot +0x24. With WinPlay second, the caller runs 0x27110.
Only the completion loop has its own confirmed thread here. This
suggests ordered processing of media and Suspend by the APP task.
The lab cannot establish CE thread IDs, scheduler reentry or every
possible producer. The lock does not cover the whole submission.

**Transport control.** The media_dispatch trial uses the registered
decoder table and a matching synthetic stream. In state 3 the packet
reaches decoder entry 0x25130. After the same dispatcher accepts
Suspend, a simulated Reset returns all but one header. With no
additional input gate, the next packet now reaches the release
helper at 0x855a4 with the same test pointer, leaving 4096 partial
bytes. The experiment stops at each helper entry. It does not decode
a packet. Direct PCM calls below test WinPlay downstream of this check.

**Simulation.** Only after acceptance the harness calls the input gate
at 0x18354 and Stop at 0x27028. It returns all but one old header, then
offers 5121 new stereo frames. The gate drops them. With no gate the
next header includes 1024 old frames followed by those 5121 new ones.
Even after the final valid callback, 4096 partial bytes remain. The
harness clears their count while idle. Start at 0x1aca0 with +0x11c set
runs the existing Stop/Close/Open/Start path, including a request to
terminate the old callback thread in this fixture. A successful response,
both UI posts, both gates, 25 prepared headers and fresh stereo markers
are checked before accepting the measured restart threshold.

**Stress controls.** All three variants at both rates also produced
these results under deliberately forced input conditions.

- In forced_preemption a producer on a separate guest stack stops at
  0x27250 after copying old PCM, with no lock held. The simulated
  Suspend, gate, Reset, complete drain and partial clear leave both
  counts at zero. Resuming just the saved CPU context submits one
  old header of 6145 frames (128.02 ms at 48 kHz, 139.34 ms at
  44.1 kHz). Output is still paused. A serialized APP task would
  exclude this ordering. This is a stress case, not an observed race.
- In full_ring a forced extra 1024 frames with all 25 headers pending
  overwrite the first 1024 frames of the last queued block. The filter
  clears +5 at 0x27380 outside the lock. The driver still owns 25
  headers. This deliberately exceeds the normal harness limit.
  Whether upstream flow control prevents this is unknown.

**Reopen.** This result depends on the modeled API returns. At 0x26dec a successful
unprepare repeats the same header. Returning zero once then 34 on the
repeat lets the procedure advance. Returning zero every time reaches
our stop on the third call for header zero, before a Start response.
Real driver behavior and thread termination timing are unknown.

| Build | Queued audio at 48 kHz | At 44.1 kHz | Driver / guest after one duplicate on a reused header |
|---|---:|---:|---:|
| BT11 | 1173.56 ms | 1277.35 ms | 11 / 10 |
| BT5 | 533.44 ms | 580.61 ms | 5 / 4 |
| BT3 | 320.06 ms | 348.37 ms | 3 / 2 |

The table assumes exactly the threshold number of full, unplayed
5121-frame headers at Suspend. This is potential tail removal and also
the time needed to refill at normal cadence. It excludes time to
Suspend, reset, driver buffering, lost early frames and any stall.
There is no guaranteed millisecond saving on a radio.

**Decision.** A small Pause patch is unsafe on this evidence. A duplicate
before the last real completion makes the guest count zero with one old
header still owned by the driver. After reopen an old completion can
decrement a new queue using the same address despite a changed handle.
These are injected negative controls. A design would need to serialize
PCM producers, drain or retire the callback thread with a bounded failure
path, distinguish header generations and decide how to handle early data.
For track changes BT5 remains a tested startup/refill compromise. It does
not limit a running queue or discard stale PCM. At 48 kHz reducing
the threshold from 11 to 5 saves 640.125 ms on a full refill, at
44.1 kHz about 696.735 ms. In the 350 ms gap trial only BT3 ran
empty at either rate. A track notification still gives no verified
audio boundary or guaranteed saving on an uninterrupted stream.
