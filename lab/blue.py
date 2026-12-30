"""Exercise the actual 9.1.3 WinPlay process and callback with synthetic PCM."""

import hashlib
import struct
from collections import deque

from guest import Guest, RW
from patch_blue import OFFSET, ORIG_SHA256, PREIMAGE

BT3_SHA256 = "d88ce46cf5b890e153d57c61e00955fac9e967d33bfae84d1513afe87e3c8a6d"
BT5_SHA256 = "2f294959ce4b7360fcf5828b646c81b4d9d6642da3381c14b07936cce68f1ac2"
WAVE_API = {4: "EnterCriticalSection", 5: "LeaveCriticalSection", 545: "NKDbgPrintfW",
            861: "GetMessageW", 1044: "memcpy", 387: "waveOutWrite",
            388: "waveOutPause", 389: "waveOutRestart"}
STATE, LIST, POOL, PCM = 0x400000, 0x401000, 0x410000, 0x4b0000
STRIDE = 0x6400


class Player(Guest):
    """Single-threaded filter chain, open handle and 25 prepared header slots."""

    def __init__(self, data):
        if hashlib.sha256(data).hexdigest() not in (ORIG_SHA256, BT5_SHA256, BT3_SHA256):
            raise ValueError("unsupported Blue.exe SHA-256")
        super().__init__(data)
        self.queue = deque()
        self.messages = deque()
        self.events = deque(maxlen=256)
        self.cpu.mem_map(STATE, 0xc0000, RW)
        self.put(LIST, LIST + 0x100)
        self.put(LIST + 0x108, STATE)
        self.put(LIST + 4, LIST + 0x200)
        self.put(LIST + 0x224, self.trap("lab", "next"))
        self.put(STATE + 8, 1)
        self.put(0x10ff54, STATE)
        # Existing session, both input gates enabled, no owned source buffer.
        self.put(0x10fe8c, LIST + 0x300)
        self.put(0x20d3c0, LIST + 0x300)
        self.put(LIST + 0x568, LIST + 0x600)
        self.cpu.mem_write(LIST + 0x71c, b"\x01\x01")
        for i in range(25):
            self.put(STATE + 0x10 + 32 * i, POOL + STRIDE * i)
        # Substitute the internal log sink in the guest copy only.
        self.cpu.mem_write(0x345bc, struct.pack("<II", 0x03e00008, 0))

    def api(self, dll, key):
        if (dll, key) == ("lab", "next"):
            return 1
        if dll != "coredll.dll" or key not in WAVE_API:
            return super().api(dll, key)
        if key == 1044:
            dest, src, count = (self.arg(i) for i in range(3))
            if src != PCM or count > STRIDE or not POOL <= dest <= POOL + 25 * STRIDE - count:
                raise ValueError("unexpected PCM copy")
            self.cpu.mem_write(dest, bytes(self.cpu.mem_read(src, count)))
            return dest
        if key == 861:
            if not self.messages:
                return 0
            self.cpu.mem_write(self.arg(0), struct.pack("<7I", 0, 0x3bd, 1,
                                                       self.messages.popleft(), 0, 0, 0))
            return 1
        if key == 387:
            header = self.arg(1)
            if (self.arg(2) != 32 or header in self.queue or not STATE + 16 <= header < STATE + 816
                    or (header - STATE - 16) % 32):
                raise ValueError("unexpected WAVEHDR")
            self.queue.append(header)
        if key in (387, 388, 389):
            self.events.append((WAVE_API[key], len(self.queue)))
        return 0  # Successful wave call, no actual sound, locks and logging are no-ops.

    def submit(self, count):
        if not 0 < count <= STRIDE or len(self.queue) >= 25:
            raise ValueError("invalid PCM block or queue full")
        self.cpu.mem_write(PCM, b"\x5a" * count)
        self.invoke(0x27110, 0, LIST, 0, PCM, count)
        self._check()

    def complete(self):
        if not self.queue:
            raise ValueError("no WAVEHDR to complete")
        self.messages.append(self.queue.popleft())
        self.invoke(0x266cc)
        self._check()

    @property
    def playing(self):
        return bool(self.cpu.mem_read(STATE + 0x338, 1)[0])

    def _check(self):
        if self.cpu.mem_read(STATE + 5, 1)[0] != len(self.queue) or self.messages:
            raise ValueError("guest and simulated wave queue disagree")


def players(data, *, factory=Player, thresholds=(11, 5)):
    """Prepare pinned variants of the verified original in independent guest address spaces."""
    original = bytearray(data)
    if len(original) <= OFFSET or original[OFFSET] not in (5, 11):
        raise ValueError("expected original 9.1.3 or BT5 Blue.exe")
    original[OFFSET] = PREIMAGE[0]
    if hashlib.sha256(original).hexdigest() != ORIG_SHA256:
        raise ValueError("unknown Blue.exe SHA-256")
    pair = {}
    for threshold in thresholds:
        original[OFFSET] = threshold
        pair[threshold] = factory(bytes(original))
    return pair


def compare(data):
    """Check submission boundary, two starts, empty-queue pause and ring wrap."""
    results = {}
    for threshold, player in players(data).items():
        for _ in range(2):
            player.submit(20480)
            if player.queue:
                raise ValueError("submitted at 20480 bytes")
            player.submit(4)
            if len(player.queue) != 1 or player.word(player.queue[0] + 4) != 20484:
                raise ValueError("missing first complete buffer")
            for _ in range(13):
                player.submit(20484)
                if player.playing != (len(player.queue) >= threshold):
                    raise ValueError("unexpected WinPlay restart flag")
            while player.queue:
                player.complete()
                if player.playing != bool(player.queue):
                    raise ValueError("unexpected WinPlay pause flag")
        events = [event for event in player.events if event[0] != "waveOutWrite"]
        if events != [("waveOutRestart", threshold), ("waveOutPause", 0)] * 2:
            raise ValueError(f"unexpected wave events: {events}")
        results[f"BT{threshold}"] = {"writes": len(player.events) - len(events), "events": events}
    return results
