"""One accepted AVDTP Suspend through WinPlay reopen. Private simulation only."""
import struct

import unicorn as uc

from blue import LIST, POOL, STATE, STRIDE, players
from latency import FRAMES, MESSAGE, PARTIAL, SESSION, STREAM, request
from track_boundary import START, BoundaryProbe
from track_event import NEW, OLD, Notification

LOCK = 0x10ff3c
HEADERS = tuple(STATE + 16 + 32 * n for n in range(25))
# Record calls and writes separately: the critical section is not a PCM fence.
SITES = (0x266a8, 0x266ac, 0x26788, 0x27050, 0x271fc, 0x27250,
         0x272b4, 0x27360, 0x2736c, 0x26eac, 0x26eb8)


class RepeatedSuccess(Exception):
    """Stop the negative control after observing a third identical call."""


class PauseProbe(BoundaryProbe, Notification):
    """Single-thread replay. The driver models two unprepare return policies."""

    def __init__(self, data):
        super().__init__(data)
        self.put(0x10fe88, STREAM)
        self.put(0x10ff50, 3)  # synthetic semaphore
        self.put(STATE + 12, 2)  # old callback thread
        self.depth = 0
        self.coverage = set()
        self.prepared = []
        self.unprepared = []
        self.repeated_success = False
        for pc in SITES:
            self.cpu.hook_add(uc.UC_HOOK_CODE, self.observe, begin=pc, end=pc)

    def observe(self, cpu, pc, width, user):
        self.coverage.add((pc, self.depth))

    def api(self, dll, key):
        if dll != "coredll.dll":
            return super().api(dll, key)
        if key in (4, 5) and self.arg(0) == LOCK:
            self.depth += 1 if key == 4 else -1
        if key == 386:  # waveOutUnprepareHeader
            h = self.arg(1)
            self.unprepared.append(h)
            if self.repeated_success:
                if len(self.unprepared) == 3:
                    raise RepeatedSuccess
                return 0
            return 0 if self.unprepared.count(h) == 1 else 34  # modeled already-unprepared response
        if key == 385:
            self.prepared.append(self.arg(1))
            return 0
        if key == 384:  # waveOutClose
            self.events.append(("close", len(self.queue)))
            return 0
        if key == 399:  # waveOutOpen with new synthetic handle
            self.events.append(("open", self.arg(3)))
            self.put(self.arg(0), 7)
            return 0
        if key == 492:  # CreateThread, no concurrent scheduling
            self.events.append(("thread", self.arg(2)))
            self.put(self.arg(5), 11)
            return 4
        if key == 1047 and (self.arg(0), self.arg(1), self.arg(2)) == (POOL, 0, STRIDE * 25):
            self.cpu.mem_write(POOL, bytes(STRIDE * 25))
            return POOL
        if key == 518:  # GetExitCodeThread: old simulated thread still active
            self.put(self.arg(1), 259)
            return 1
        if key == 491:  # guest TerminateThread request, no host thread
            self.events.append(("terminate", self.arg(0)))
            return 1
        if key in (496, 497):  # Sleep and signaled wait
            return 0
        if key in (621, 1239, 553):
            return 1
        return super().api(dll, key)

    def restart(self):
        self.cpu.mem_write(MESSAGE, struct.pack("<HBBIB", 0, self.LABEL, 1, MESSAGE + 8, self.HANDLE))
        self.responses.clear()
        self.posts.clear()
        self.events.clear()
        self.invoke(START, SESSION, STREAM, MESSAGE)
        self._check()
        return (self.responses, self.posts, self.cpu.mem_read(STREAM + 0x21, 1)[0],
                bytes(self.cpu.mem_read(STREAM + 0x11c, 2)), self.word(STATE + 8),
                self.unprepared, self.prepared, list(self.events), self.word(PARTIAL),
                self.playing, len(self.queue))

    def state(self):
        return (len(self.queue), self.cpu.mem_read(STATE + 5, 1)[0], self.playing, self.word(PARTIAL))


def accepted(response):
    """Only the complete success tuple authorizes the simulated discard."""
    return response == (2, [(0x1c, 9, 0, 1, MESSAGE + 8, 0)], [(2, 0x8066, 0x3070901, 0)])


def require(stage, actual, expected):
    if actual != expected:
        raise ValueError(f"unexpected pause cycle evidence at {stage}")


def check_restart(observed):
    events = [("waveOutReset", 0), ("waveOutPause", 0), ("waveOutPause", 0),
              ("waveOutReset", 0), ("close", 0), ("terminate", 2), ("thread", 0x266cc),
              ("open", 11), ("waveOutPause", 0)]
    require("Start", observed, (
        [(0x1a, 9, 0, 1, MESSAGE + 8, 0)],
        [(2, 0x8066, 0x3070801, 0), (2, 0x8066, 0x3071101, 1)], 3, bytes([1, 1]), 7,
        [h for h in HEADERS for _ in range(2)], list(HEADERS), events, 0, False, 0))


def check_lock_sites(coverage, depth):
    protected = {0x266a8, 0x266ac, 0x26788, 0x272b4}
    require("critical section", (coverage, depth), ({(pc, int(pc in protected)) for pc in SITES}, 0))


def paused(p, n, rate, gate=True):
    request(p, "play")
    p.activate()
    p.invoke(0x19374, 2, 16, rate)
    for _ in range(n):
        p.stereo(OLD, FRAMES)
    p.stereo(OLD, 1024)
    request(p, "pause")
    p.events.clear()
    response = p.indicate()
    require("Suspend", (accepted(response), p.state(), list(p.events)),
            (True, (n, n, True, 4096), []))
    if gate:
        p.invoke(0x18354)  # hypothesis: disable PCM admission at stream +0x11d
    p.invoke(0x27028, LIST + 0x108)  # hypothesis: call Stop on accepted Suspend
    rejected = p.indicate()
    require("repeat", (accepted(rejected), rejected, p.state(), list(p.events)),
            (False, (2, [(0x1c, 9, 17, 1, MESSAGE + 8, 0x31)], []),
             (n, n, False, 4096), [("waveOutReset", n), ("waveOutPause", n)]))
    old = p.queue[0]
    for _ in range(n - 1):
        p.complete()
    p.events.clear()
    return old


def drain(p, n, rate):
    old = paused(p, n, rate)
    p.stereo(NEW, FRAMES)
    require("gated input", (p.state(), list(p.events)), ((1, 1, False, 4096), []))
    p.complete()
    require("delayed completion", (p.state(), list(p.events)), ((0, 0, False, 4096), [("waveOutPause", 0)]))
    p.put(PARTIAL, 0)  # simulated discard while quiescent, never edit the executable
    require("partial clear", p.state(), (0, 0, False, 0))
    return old


def payload(p):
    header = p.queue[-1]
    length = p.word(header + 4)
    if not 0 < length <= STRIDE:
        raise ValueError("invalid pause cycle buffer length")
    return bytes(p.cpu.mem_read(p.word(header), length))


def refill(p, n, old):
    p.events.clear()
    for i in range(1, n + 1):
        p.stereo(NEW, FRAMES)
        require("refill", (p.state(), payload(p)), ((i, i, i == n, 0), NEW * FRAMES))
    require("restart threshold", list(p.events),
            [("waveOutWrite", i) for i in range(1, n + 1)] + [("waveOutRestart", n)])
    require("header reuse", old in p.queue, True)
    p.late_callback(old)  # duplicate from the old handle, after address reuse
    require("duplicate after reuse", p.state(), (n, n - 1, True, 0))


def cycle(factory, n, rate):
    p = factory()
    old = drain(p, n, rate)
    check_restart(p.restart())
    refill(p, n, old)
    check_lock_sites(p.coverage, p.depth)

    # Controls: a late duplicate can fake an empty queue. Ungated PCM
    # reaches an old fragment even after an accepted Suspend and Reset.
    p = factory()
    old = paused(p, n, rate)
    p.late_callback(old)
    require("false drain", p.state(), (1, 0, False, 4096))
    p = factory()
    paused(p, n, rate, gate=False)
    p.stereo(NEW, FRAMES)
    require("ungated input", (p.state(), payload(p)), ((2, 2, False, 0), OLD * 1024 + NEW * FRAMES))

    p = factory()
    drain(p, n, rate)
    p.repeated_success = True
    try:
        p.restart()
    except RepeatedSuccess:
        require("unprepare retry", (p.unprepared, p.responses, p.prepared),
                ([HEADERS[0]] * 3, [], []))
    else:
        raise ValueError("expected repeated unprepare before Start response")

    duration = round(n * FRAMES * 1000 / rate, 3)
    return {"queued_at_suspend": n, "modeled_tail_ms": duration, "modeled_refill_ms": duration,
            "early_frames_dropped": FRAMES, "old_partial_frames_discarded": 1024,
            "old_frames_without_gate": 1024, "fresh_headers_before_restart": n,
            "duplicate_before_drain": {"driver": 1, "guest": 0},
            "duplicate_after_reuse": {"driver": n, "guest": n - 1},
            "unprepare_success_same_header_calls_before_stop": 3}


def pause_trials(data, rate):
    def make(n):
        return players(data, factory=PauseProbe, thresholds=(n,))[n]

    return {"simulated": True, "rate_hz": rate, "concurrent_driver_tested": False,
            "variants": {f"BT{n}": cycle(lambda: make(n), n, rate) for n in (11, 5, 3)}}
