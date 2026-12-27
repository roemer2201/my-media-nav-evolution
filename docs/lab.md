# Media Nav Evolution lab

See the [lab plan](lab-plan.md) for the original scope.

The lab has three independent execution contexts. The boot trace comes from
the CE kernel, the queue display reads two live Blue.exe instances running
selected routines, and the FM dial is an example application built from C.
The CE kernel does **not** yet reach the LG desktop or launch either application.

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
for pull requests and pushes to `main`.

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

The experimental build uses Zig's Clang and LLD to compile one freestanding
C translation unit for little-endian MIPS II, soft float, 16-bit wide characters.
It emits a fixed-base PE32 at 0x10000 with machine 0x166, subsystem 9 version
6.0 and COREDLL ordinal imports. The entry function is `int start(void)`.
There is no CRT, dynamic loader, relocation support, threads or exception
unwinding. Use only the subset exercised by the example. The guest loader
limits each turn to 200,000 instructions and one second. The host implements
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
`ce.h`, add the binding in [build.py](../lab/build.py), implement the exact
test semantics in [display.py](../lab/display.py) and add a test. Use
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
hardware. The kernel reports an unknown Au1x00. There is no real timer tick
or interrupt delivery. The trace has a five-million instruction budget and
ten-second wall limit.

### Reproduced on 2026-12-27

- Used the third-party 9.1.3 package matching the repository SHA-256, both
  directly and as extracted files. No claim about the software on a specific car.
- NK.bin SHA-256 `f313bd6763f63a59ed7e7ba536e6bd940b220b94018833c76fe616121ebf1f5f`.
  106 records, entry 0x80100004, 1,934 named user COREDLL exports.
- The serial trace identifies LGE ULC2, cold boot, interrupt initialization
  and the OEMInit completion marker. `os_booted` stays false.
- The diagnostic command below continues past that marker and currently exits
  with an error. The last probed instruction at 0x8012184c attempts a store to
  0xd001fef8. Unicorn reports UC_ERR_WRITE_UNMAPPED and can reset PC to zero.
  The cause of the missing translation is unresolved.

```sh
"${PY}" -I lab/main.py explore --input "${CARD}/NK.bin"
```

Further board work starts with MIPS address translation and exception handling.
A working desktop will also require timer and interrupt delivery, storage,
display and touch support. The MICOM, tuner, Bluetooth transport and audio
devices are separate requirements for a complete head unit.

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
