# Media Nav Evolution lab handoff, 2026-12-30

## Start here

1. Run `git fetch origin` and `git status --short --branch`. Check the
   current PR heads, reviews and CI. The table below is a dated snapshot.
   The last verified main was `952dd72`, with #15 through #21 merged
   in order using merge commits.
2. **Claude reviewed the follow-ups on 2026-12-30.** See the notes below
   the table. Each starts from that main. Select the relevant head for testing. A fresh detached
   worktree also works, for example
   `git worktree add --detach ../nav-review origin/feature/ce-nav-menu`.
   Use a new directory. Never publish a temporary integration merge.
3. Review any new commits before continuing. Keep independent topics on
   separate branches from current main. Preserve history and branches.
   No force-push. Check the CI jobs on each current head and the firmware
   tests before a future authorized merge. Document the actual firmware
   coverage in every PR.

| PR | Branch | Firmware-tested head | Reviewed head | Scope |
|---|---|---|---|---|
| [22](https://github.com/roemer2201/my-media-nav-evolution/pull/22) | feature/ce-winplay-stop | ff26ec4 | ff26ec4 | WinPlay stop and PCM discard |
| [23](https://github.com/roemer2201/my-media-nav-evolution/pull/23) | feature/ce-player-resume | 8ea19fb | db0d04e | Isolated MgrUSB virtual resume |
| [24](https://github.com/roemer2201/my-media-nav-evolution/pull/24) | feature/ce-usb-session-writes | dc8f4c1 | 5d694d9 | Private USB writes and counters |
| [25](https://github.com/roemer2201/my-media-nav-evolution/pull/25) | feature/ce-lg-second-stick | 434a4b5 | 434a4b5 | LG two-stick observations only |
| [26](https://github.com/roemer2201/my-media-nav-evolution/pull/26) | feature/ce-nav-menu | b53485f | 07fa4df | Optional lab menu and board snapshot |

**Review notes.** #24 now opens writable stick images larger than RAM and
swap. The internal storage uses the same mapping function. #26 has tests
for the report binding, sliding taps and standby. #23 has a corrected
registry path in the text. The review had no firmware. Repeat the firmware
suites on the combined reviewed heads before merging.

Every branch without an open PR was fully contained in main at `952dd72`.
Check with `git branch -r --merged origin/main`. Delete branches only when
the owner asks for it.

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

Record skips separately. On main, the local firmware run passed all 17
tool, 131 lab and 35 board tests. The board cases ran in isolated
processes. The pre-merge tree matched main. The direct-stick LG screen
matched before and after the root reset fix at tick 146848, with 1022
sectors read. Explorer showed both MD and MD2. Hub and guest audio
together delivered 12000 stereo frames to dummy SDL without drops.
No physical speakers were tested.

All five follow-up heads passed CI on Python 3.9 and 3.12. A private
combined merge was conflict-free. It passed smoke, firmware-free checks
and 17 tool plus 147 lab tests with firmware. The full firmware board
suite was run on main. Repeat it on any revised integration tree.
Firmware, generated executables, media, private traces and local
one-off probes are intentionally absent from Git.

## Next experiments

### 1. Find the normal LG resume transition

Start with #23 and [the Media comparison](lab.md#lg-player-comparison).
Use the single generated MP3, fresh MMC session, boot-poll and guest
audio. Repeat the Media touch at refresh 490/497 and compare a no-touch
control. Match executing code bytes with the right PE at every PC.
Record only command kinds, counters and branch decisions.

**Observed.** AppMain 0xce2e8 sent 0x6e. MgrUSB 0x21010 forwarded it as
internal 0x6d (virtual pause). AppMain 0xce370 did not send 0x6f.
In the isolated fixture, 0x6f generated internal 0x6e and reached the
graph call at 0x11504 with a stand-in endpoint.

**Next.** Trace the callers of 0xce300 at 0xce0f4 and 0xd3308 and
the guards at 0xce318 and 0xce32c. Determine which normal UI action or
state transition reaches them. Keep 0x6c play status and timer 1007
separate. Do not inject a resume into live LG software or change the
preparation constant. Look for actual guest PCM after a natural Run.
Do not infer playback from the file-open or play-success diagnostics.

### 2. Establish the Bluetooth track boundary

On #22 use the original Blue.exe and AppMain.exe in the Storage Card tree.

```sh
lab/.venv/bin/python -I lab/main.py blue-timing \
  --input "${ROOT}/Storage Card" --rate 48000 --peer-ms 0 --gap-ms 350
```

Inspect `stop_trials`. Compare the stop and navigation stop controls
with pause after Play and both track commands. Only the stop controls
reached 0x27028. The partial PCM count at state +0x334 survived reset.
The synthetic discard is an experiment. Locate a confirmed boundary
for old and new PCM before considering any behavioral change. Check
late WOM_DONE, suspend rejection and duplicate completion ordering.
Keep all simulations inside the lab. Do not build an update package.

### 3. Separate USB metadata writes from application work

On #24 use `MEDIANAV_LAB_USB_SESSION_WRITES=1` with a disposable FAT32
test volume. Compare fresh sessions at identical refresh counts. Keep
the host source read-only and compare its hash before and after.
LG boot and MP3 indexing produced zero requests. On blank media the
Explorer launches of synctool and synctool_update produced 1618 and 11
completed writes by refresh 7100. For synctool, refresh 11000 showed
4637 attempts, 4636 completions and 430 distinct sector addresses.
Classify sector ranges against the FAT layout without collecting file
contents. Check whether the writes settle. These controls do not
establish a completed map update.

### 4. Keep two-stick testing isolated

#25 documents a local hub attached at the LG boot-status event. The
normal services CLI still takes a direct stick. Swapping the two tracks
changed the observed file size with port 1. An empty first disk did
not produce a track open from port 2. If following up, compare the
manager's mount notifications and directory enumeration for MD and
MD2. Do not infer indexing from CE sector reads alone.

### 5. Exercise the Nav menu

Run on #26 after building the board library with the baseline commands.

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
  images, extracted files, traces or third-party source.
- Use ASCII in scripts and program code. Support Python 3.9 and 3.12.
  Give every new success or stop condition a firmware-free negative test.
  Preserve existing tests. Keep the lab and plan documents current.
- Use Codex as author and committer via per-command identity. If the
  connector lacks author fields, use the Codex co-author trailer and
  verify the committed identity. Leave personal Git settings unchanged.
