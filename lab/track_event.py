"""Simulate AVRCP notifications separately from tagged PCM in Blue.exe 9.1.3."""
import struct

from blue import LIST, PCM, players
from guest import STACK
from latency import FRAMES, HEAP, MESSAGE, PARTIAL, REMOTE, SESSION, STREAM, Suspend, request

CONNECTION = LIST + 0x1200
PACKET = LIST + 0x1400
OLD = struct.pack("<hh", 12000, -12000)
NEW = struct.pack("<hh", -9000, 9000)
UID = bytes(range(1, 9))


class Notification(Suspend):
    """Model the scheduler, not a radio. Only synthetic identifiers enter this probe."""

    def __init__(self, data):
        super().__init__(data)
        self.indications = []
        self.queries = []
        self.put(CONNECTION + 0x11c, CONNECTION + 0x180)
        self.put(CONNECTION + 0x180, 7)

    def api(self, dll, key):
        if (dll, key) == ("lab", "alloc") and self.arg(0) in (4, 20):
            if self.cursor > LIST + 0xfe0:
                raise ValueError("notification heap exhausted")
            self.cursor += 32
            return self.cursor - 32
        if (dll, key) == ("lab", "enqueue") and self.arg(1) == 0x11b:
            ptr = self.arg(2)
            if not HEAP <= ptr < self.cursor or ptr % 16:
                raise ValueError("unexpected notification pointer")
            kind = self.word(ptr) & 0xffff
            if kind in (0x821e, 0x821f, 0x8220, 0x8221):
                if self.arg(0) != 7:
                    raise ValueError("unexpected notification destination")
                self.indications.append((kind, ptr))
                return 0
            if kind == 0x20c:
                self.queries.append((kind, bytes(self.cpu.mem_read(ptr + 6, 8))))
                return 0
        if dll == "coredll.dll" and key in (1043, 1044):
            dest, src, size = (self.arg(i) for i in range(3))
            if key == 1043 and size == 1 and HEAP <= dest < self.cursor and STACK <= src < STACK + 65536:
                return self.cpu.mem_read(dest, 1)[0] - self.cpu.mem_read(src, 1)[0]
            if key == 1044 and size == 8 and (
                    dest in (REMOTE + 0x235, REMOTE + 0x219) and HEAP <= src <= self.cursor - 8
                    or HEAP <= dest <= self.cursor - 8 and src == REMOTE + 0x235):
                self.cpu.mem_write(dest, bytes(self.cpu.mem_read(src, size)))
                return dest
        return super().api(dll, key)

    def signal(self, event, payload, response=13, label=5):
        """Use the outstanding-label path without automatic re-registration."""
        packet = bytearray(14)
        packet[0], packet[3], packet[13] = label << 4, response, event
        self.cpu.mem_write(PACKET, bytes(packet) + payload)
        self.cpu.mem_write(CONNECTION + 0xdf + event, b"\x05")
        self.indications.clear()
        self.queries.clear()
        self.posts.clear()
        self.invoke(0x705dc, CONNECTION, 0, len(packet) + len(payload), PACKET)
        for _, ptr in self.indications:
            self.invoke(0x20e24, SESSION, REMOTE, ptr)
        return ([kind for kind, _ in self.indications],
                [bytes(self.cpu.mem_read(REMOTE + off, 8)) for off in (0x235, 0x219)],
                self.queries.copy(), self.posts.copy(), list(self.events), self.word(PARTIAL),
                tuple(self.cpu.mem_read(STREAM + 0x11c, 2)), self.playing, len(self.queue))

    def stereo(self, marker, frames):
        self.cpu.mem_write(PCM, marker * frames)
        self.invoke(0x27110, 0, LIST, 0, PCM, frames * 4)
        self._check()


def check_signal(observed, primitive, saved, query, count):
    expected = ([primitive] if primitive else [], [saved, saved],
                [(0x20c, saved)] if query else [], [], [], 4096, (1, 1), True, count)
    if observed != expected:
        raise ValueError("unexpected AVRCP notification or audio change")
    return {"primitive": hex(primitive) if primitive else None, "metadata_query": query}


def check_stereo(data, size, cleared):
    expected = (b"" if cleared else OLD * 1024) + NEW * FRAMES
    if data != expected or size != len(expected):
        raise ValueError("unexpected stereo transition in submitted WAVEHDR")
    return {"old_frames": 0 if cleared else 1024, "new_frames": FRAMES}


def notification_trials(data, threshold):
    def prepared():
        p = players(data, factory=Notification, thresholds=(threshold,))[threshold]
        request(p, "play")
        p.activate()
        for _ in range(threshold):
            p.stereo(OLD, FRAMES)
        p.stereo(OLD, 1024)
        p.events.clear()
        return p

    result = {}
    p = prepared()
    for name, event, payload, response, label, kind in (
            ("wrong_label", 2, UID, 13, 4, None), ("wrong_length", 2, UID[:-1], 13, 5, None),
            ("interim_without_request", 2, UID, 15, 5, None),
            ("end", 3, b"", 13, 5, 0x821f), ("start", 4, b"", 13, 5, 0x8220)):
        result[name] = check_signal(p.signal(event, payload, response, label), kind, bytes(8), False, threshold)
    result["changed"] = check_signal(p.signal(2, UID), 0x821e, UID[::-1], False, threshold)
    # A successful notification registration confirmation enables the follow-up query.
    p.cpu.mem_write(MESSAGE, struct.pack("<H10xHH", 0x8201, 0x8000, 0x11))
    p.invoke(0x20e24, SESSION, REMOTE, MESSAGE)
    for name, token in (("repeat", UID), ("zero", bytes(8)), ("low_zero", UID[:-1] + b"\0")):
        result[name] = check_signal(p.signal(2, token), 0x821e, UID[::-1], True, threshold)

    for name in ("next", "previous", "pause", "notification", "reset", "explicit_clear"):
        p = prepared()
        if name == "notification":
            check_signal(p.signal(2, UID), 0x821e, UID[::-1], False, threshold)
        elif name in ("reset", "explicit_clear"):
            p.stop_output()
            if name == "explicit_clear":
                p.put(PARTIAL, 0)
        else:
            request(p, name)
        before = len(p.queue)
        p.stereo(NEW, FRAMES)
        if len(p.queue) != before + 1 or p.word(PARTIAL):
            raise ValueError("missing stereo buffer")
        header = p.queue[-1]
        size = p.word(header + 4)
        block = bytes(p.cpu.mem_read(p.word(header), min(size, 0x6400)))
        result["stereo_" + name] = check_stereo(block, size, name == "explicit_clear")
    return result
