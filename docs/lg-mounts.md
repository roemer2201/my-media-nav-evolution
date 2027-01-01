# LG mount notifications on two USB ports

The [earlier hub control](lab.md#two-sticks-during-lg-startup)
found only the track on port 1. This experiment separates four
steps on the original 9.1.3 MgrUSB path. CE can read both devices
before LG chooses a search root.

## Repeat the comparison

Use an extracted 9.1.3 tree, a private lab MMC and two disposable
FAT32 test images. Build the board library with `make -C lab check-board`
first. Each stick should contain a different generated test MP3 in
its root. Also prepare an empty FAT32 image. Set the three USB
paths below to absolute local paths.

```sh
export MEDIANAV_LAB_TEST_IMAGE="${ROOT}/Storage Card"
export MEDIANAV_LAB_TEST_STORAGE="$MMC"
export LIBUNICORN_PATH="$PWD/lab/.venv/board"
lab/.venv/bin/python -I lab/lg_mount_check.py "$FIRST" "$SECOND"
lab/.venv/bin/python -I lab/lg_mount_check.py "$SECOND" "$FIRST"
lab/.venv/bin/python -I lab/lg_mount_check.py "$EMPTY" "$SECOND"
```

The test process connects the existing two-port high-speed hub at
the normal boot-status attachment point. This changes only the
emulated peripherals for this check. The regular services CLI keeps
its direct-stick restriction. Each run uses a fresh private mapping,
read-only media, boot-poll and no user input. Observation stops
after 2650 home-screen refreshes, subject to the instruction budget.
A completed boot requires two configured, read-only ports with
sector reads. Inspect the counters separately for evidence of mounts
and indexing. Missing counters mean the site was not observed.

## What the counters measure

The observer requires the expected executable digest and checks the
executing instructions at every site. It exports counts and first
and last ticks for fixed categories. It never outputs arbitrary
directory names, register values, queue contents or samples.

1. The two calls at 0x20784 and 0x20798 register device notifications.
   The 9.1.3 COREDLL exports identify RequestDeviceNotifications
   (1504) and ReadMsgQueue (1530). A successful read at either
   0x20810 or 0x20840 reaches 0x20850. These queues also contain
   other notifications. Their total is not the number of sticks.
2. At 0x20620 the code compares the name at record +0x1c with
   MD and MD2 using wcscmp (60). A match selects 0 or 1. At
   0x206c4 it calls PostMessageW (865) with the flag at +0x14
   and the selected index. The observer counts the pair before
   the call. Other names and unexpected flags have their own
   bounded categories.
3. At 0x22bec the recipient calls 0x20a24. The path at 0x20cf8
   tests the attach flag after filtering volume indices. For an
   attach it writes the index into a shared field at +0x38
   (0x20d34) **before** testing the boot flag at +0x10 and, on
   the already-started path, the attached flag at +0x34. A set
   attached flag at 0x20d90 skips the later start at 0x20e5c.
4. The path builder at 0x245dc reads +0x38. It chooses MD at
   0x24604 or MD2 at 0x24628. At 0x1383c the observer checks only
   the volume prefix of the FindFirstFileW search pattern, within
   the same translated stack page. An unavailable translation or
   frame mismatch yields `unknown`. FindNextFileW returns at
   0x13da4. The track and indexing-complete counters cover
   0x13c98 and 0x1f324. A search attempt alone proves neither.

## Results

Each fresh boot delivered **both** mount notifications to MgrUSB.
Port 1 had the MD volume. The table shows first-hit board ticks,
with the earlier MD2 event first in each pair. A and B were single
generated MP3s of 64783 and 32600 bytes respectively.

| Port 1 / 2 | Post MD2 / MD | Dispatch MD2 / MD | First start | First MD path | FindFirstFileW return | Index complete |
|---|---|---|---:|---:|---:|---:|
| A / B | 155660 / 155662 | 155781 / 155849 | 155811 | 156700 | 156716 | 168619 |
| B / A | 155623 / 155625 | 155738 / 155788 | 155767 | 156631 | 156663 | 167174 |
| Empty / B | 155709 / 155710 | 155806 / 155856 | 155836 | 156701 | 156715 | absent |

The first attach (MD2) found a zero boot flag and started work once.
The next (MD) stored index 0 over 1 while the first search was still
pending. The boot and attached flags were now set. Neither a second
start at 0x20e5c nor the MD2 path branch ran. By the time the worker
called 0x245dc from 0x1fde0, the selected volume was MD. The worker
passes the result to 0x13758 at 0x1fdfc. The scanner formats the
volume followed by `\*.*`. It can receive a bare name without a
leading backslash. The matched prefix at FindFirstFileW was MD
once per run, including the empty first volume. There was no
MD2 prefix at that call.

The two populated cases each reached 0x13c98 once. A separate
size-only observation at 0x19120 saw A then B when the disks were
swapped. With an empty first disk the initial search still ran
but neither a track nor index completion followed. Port sector
reads were 1152 / 1148, 1215 / 1021 and 1022 / 1148 respectively.

The data support one shared volume selection for this boot order.
They do not establish fixed port priority, loss of a CE notification
or a general rule for later insertions. Further work could compare
staggered peripheral attachment and manual selection. Leave the LG
CLI and authentication dialog unchanged.
