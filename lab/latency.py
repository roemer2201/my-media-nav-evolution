"""9.1.3 Bluetooth lab. Dispatch UI messages, observe AVRCP, model a PCM peer.

Run only the pinned Blue.exe in private memory. Count guest instructions to
the CSR queue boundary. Use a separate deterministic sample clock for audio.
"""
import hashlib
import struct
from collections import deque

import unicorn as uc
from unicorn import mips_const as reg

from blue import LIST, STATE, Player, players
from guest import Guest, RETURN, RW, STACK

# Internal Blue dispatch messages, operation IDs and expected handler PCs.
COMMANDS = {
    "play": (0x1070502, 0x44, 0x2084c),
    "pause": (0x1070201, 0x46, 0x1efbc),
    "next": (0x1070301, 0x4b, 0x1f1bc),
    "previous": (0x1070401, 0x4c, 0x1f224),
}
SESSION, STREAM, REMOTE, MESSAGE, HEAP = (LIST + n for n in (0x300, 0x600, 0x900, 0xc00, 0xd00))
FRAMES = 5121  # 20484 bytes, stereo PCM16


class Control(Player):
    """Use a connected session. Intercept allocation and scheduler enqueue."""

    def __init__(self, data):
        super().__init__(data)
        self.put(SESSION + 0x26c, REMOTE)
        self.put(0x10fe90, SESSION)
        self.put(0x10ff38, SESSION)
        self.put(0x10fcdc, 1)  # timer window
        self.cpu.mem_write(STREAM + 0x21, b"\1")
        self.cpu.mem_write(REMOTE + 0x6d, b"\2")
        for pc, name in ((0x8555c, "alloc"), (0x8487c, "enqueue")):
            target = self.trap("lab", name)
            self.cpu.mem_write(pc, struct.pack("<II", 0x08000000 | (target >> 2), 0))
        self.steps = 0
        self.sites = {}
        self.sent = []
        self.timers = []
        self.cursor = HEAP

    def api(self, dll, key):
        if dll == "lab" and key == "alloc":
            size = self.arg(0)
            if size not in (1, 8, 12) or self.cursor >= LIST + 0x1000:
                raise ValueError("unexpected CSR allocation")
            self.cursor += 16
            return self.cursor - 16
        if dll == "lab" and key == "enqueue":
            p = self.arg(2)
            if self.arg(1) != 0x11b or not HEAP <= p < self.cursor or p % 16:
                raise ValueError("unexpected CSR queue")
            kind = self.word(p) & 0xffff
            if kind == 0x202:
                op, state = self.cpu.mem_read(p + 5, 2)
                if state != 2:
                    raise ValueError("unexpected pass-through state")
                self.sent.append((op, self.steps))
            elif kind != 0x209:
                raise ValueError("unexpected AVRCP primitive")
            return 0
        if dll == "coredll.dll":
            if key == 875:
                self.timers.append((self.arg(1), self.arg(2)))
                return self.arg(1)
            if key == 876:
                return 1
            if key == 390:
                if self.arg(0) != 1:
                    raise ValueError("unknown wave handle")
                self.events.append(("waveOutReset", len(self.queue)))
                return 0
        return super().api(dll, key)

    def dispatch(self, command):
        def step(cpu, pc, width, user):
            self.steps += 1
            if pc in (handler, 0x1ed00):
                self.sites.setdefault(pc, self.steps)

        message, _, handler = COMMANDS[command]
        self.put(MESSAGE + 8, message)
        self.steps = 0
        self.sites.clear()
        self.sent.clear()
        self.timers.clear()
        self.cursor = HEAP
        hook = self.cpu.hook_add(uc.UC_HOOK_CODE, step, begin=0x10000, end=0xeffff)
        try:
            self.invoke(0x2f2b0, SESSION, MESSAGE)
        finally:
            self.cpu.hook_del(hook)
        return self.sent.copy()

    def stop_output(self):
        count = len(self.queue)
        self.events.clear()
        ok = self.invoke(0x27028, LIST + 0x108)
        if ok != 1 or self.playing or list(self.events) != [
                ("waveOutReset", count), ("waveOutPause", count)]:
            raise ValueError("unexpected WinPlay stop sequence")
        while self.queue:
            self.complete()


def request(player, command):
    """Check what was actually queued, including the stateful pause toggle."""
    before = (list(player.queue), player.playing, list(player.events))
    sent = player.dispatch(command)
    _, expected, handler = COMMANDS[command]
    if len(sent) != 1 or sent[0][0] != expected:
        raise ValueError(f"unexpected {command} pass-through: {sent}")
    operation, steps = sent[0]
    entry, builder = player.sites.get(handler, 0), player.sites.get(0x1ed00, 0)
    if not 0 < entry < builder < steps:
        raise ValueError("incomplete command trace")
    if before != (list(player.queue), player.playing, list(player.events)):
        raise ValueError("control dispatch changed wave output synchronously")
    return {"operation": hex(operation), "handler_step": entry, "packet_step": builder,
            "enqueue_step": steps, "timer_requests_ms": list(player.timers)}


class Suspend(Control):
    """One active stream and a synthetic AVDTP Suspend indication.

    Ignore the primitive ID at +0, which is consumed upstream of the handler.
    The handle, label and target window are local test IDs.
    """
    HANDLE = 17
    LABEL = 9

    def __init__(self, data):
        super().__init__(data)
        self.responses = []
        self.posts = []
        self.put(0x10fce0, 2)  # second synthetic UI window
        self.put(0x10fce8, 1)  # message mapping in 0x336e4

    def activate(self):
        self.cpu.mem_write(STREAM + 0x21, bytes([3]))
        self.cpu.mem_write(STREAM + 0x27, bytes([self.HANDLE]))
        # One active filter. WinPlay table at 0x10f328, stop slot at +0x20.
        self.put(STREAM + 0x48, 0x10f328)
        self.put(STREAM + 0x70, STATE)
        self.cpu.mem_write(STREAM + 0x98, bytes([1]))
        self.cpu.mem_write(0x10f32f, bytes([3]))

    def api(self, dll, key):
        if (dll, key) == ("lab", "alloc") and self.arg(0) == 16:
            if self.cursor > LIST + 0xff0:
                raise ValueError("suspend response allocation outside lab heap")
            self.cursor += 16
            return self.cursor - 16
        if (dll, key) == ("lab", "enqueue") and self.arg(1) == 0x11a:
            ptr = self.arg(2)
            if not HEAP <= ptr <= self.cursor - 16 or ptr % 16:
                raise ValueError("invalid suspend response pointer")
            self.responses.append(struct.unpack("<HBBB3xIB", self.cpu.mem_read(ptr, 13)))
            return 0
        if (dll, key) == ("coredll.dll", 865):  # PostMessageW
            self.posts.append(tuple(self.arg(i) for i in range(4)))
            return 1
        return super().api(dll, key)

    def indicate(self):
        self.responses.clear()
        self.posts.clear()
        self.cpu.mem_write(MESSAGE, struct.pack("<HBBIB", 0, self.LABEL, 1, MESSAGE + 8, self.HANDLE))
        self.invoke(0x1b4a8, SESSION, STREAM, MESSAGE)
        state = self.cpu.mem_read(STREAM + 0x21, 1)[0]
        return state, self.responses.copy(), self.posts.copy()


APP_SHA256 = "8f869e476eca5a1eaf188cb822ef305f8df2ea67a52a649ada889619d7757d20"


class Receiver(Guest):
    """Run only the HOMER window procedure with a minimal AppMain object graph."""

    def __init__(self, data, flag):
        if hashlib.sha256(data).hexdigest() != APP_SHA256:
            raise ValueError("unsupported AppMain.exe SHA-256")
        super().__init__(data)
        self.cpu.mem_map(0x400000, 0x3000, RW)
        self.put(0x18c100, 0x400000)
        self.put(0x40009c, 0x401000)
        self.put(0x4000a0, 0x402000)
        self.put(0x4026d0, flag)
        self.debug = []
        self.sites = []

    def api(self, dll, key):
        if (dll, key) == ("cmndll.dll", "DbgDebugPrint"):
            self.debug.append(self.arg(4))
            return 0
        return super().api(dll, key)

    def deliver(self, post):
        def step(cpu, pc, width, user):
            if pc in (0x10bcc4, 0x112988, 0x1129d4, 0x113c28, 0x113cd4, 0x115760, 0x10c1b0):
                self.sites.append(pc)

        def snapshot():
            return [(start, bytes(self.cpu.mem_read(start, end - start + 1)))
                    for start, end, prot in self.cpu.mem_regions()
                    if prot & uc.UC_PROT_WRITE and start != STACK]

        self.cpu.hook_add(uc.UC_HOOK_CODE, step, begin=0x10000, end=0x18ffff)
        before = snapshot()
        result = self.invoke(0x10bb2c, *post)
        return result, self.sites, self.debug, snapshot() == before


def receive_suspend(data, post):
    """Deliver the captured post under both values of the dispatch flag."""
    routes = ([0x1129d4], [0x113c28, 0x113cd4, 0x115760])
    for flag, route in enumerate(routes):
        sites = [0x10bcc4, 0x112988, *route, 0x10c1b0]
        expected = (0, sites, [0x3070901] if flag else [], True)
        if Receiver(data, flag).deliver(post) != expected:
            raise ValueError("unexpected AppMain suspend dispatch")
    return {"window": "HOMER", "flags_checked": [0, 1], "non_stack_data_unchanged": True}


def suspend_trial(player, threshold, appmain=None):
    """Check the real handler, including rejection of a repeated indication."""
    request(player, "play")
    player.activate()
    for _ in range(threshold):
        player.submit(FRAMES * 4)
    command = request(player, "pause")
    before = list(player.queue)
    if not player.playing or len(before) != threshold:
        raise ValueError("suspend needs a running stream")
    player.events.clear()
    response = (0x1c, Suspend.LABEL, 0, 1, MESSAGE + 8, 0)
    post = (2, 0x8066, 0x3070901, 0)
    accepted = player.indicate()
    if accepted != (2, [response], [post]):
        raise ValueError("unexpected stream suspend response or notification")
    if player.events or not player.playing or list(player.queue) != before:
        raise ValueError("suspend handler changed wave output synchronously")
    receiver = {}
    if appmain is not None:
        receiver["appmain"] = receive_suspend(appmain, accepted[2][0])
    rejected = (0x1c, Suspend.LABEL, Suspend.HANDLE, 1, MESSAGE + 8, 0x31)
    if player.indicate() != (2, [rejected], []):
        raise ValueError("expected repeated suspend rejection")
    if player.events or not player.playing or list(player.queue) != before:
        raise ValueError("repeated suspend changed wave output")
    for _ in before:
        player.complete()
    if player.playing or player.queue or list(player.events) != [("waveOutPause", 0)]:
        raise ValueError("unexpected wave events after suspend")
    return {**receiver, "synthetic_indication": True, "pause_enqueue_step": command["enqueue_step"],
            "stream_state": [3, 2], "posted_wparam": hex(post[2]), "repeat_error": hex(rejected[-1]),
            "pending_after_indication": len(before), "on_manual_drain": list(player.events)}


class Peer:
    """Synthetic remote at the pass-through boundary, with a PCM sample clock.

    A source block arrives after one block time. At equal timestamps accept
    input before WOM_DONE. A gap delays subsequent input, without catch-up.
    """
    def __init__(self, player, rate, delay_ms):
        self.player = player
        self.rate = rate
        self.delay = round(rate * delay_ms / 1000)
        self.now = 0
        self.due = None
        self.starts = []
        self.empty = []
        self.track = 0
        self.tags = deque()
        self.output = []
        self.arrival = 0
        self.streaming = False

    def ms(self, frames):
        return round(frames * 1000 / self.rate, 3)

    def advance(self, target, *, arrival=False):
        while self.due is not None and (self.due < target or self.due == target and not arrival):
            self.now = self.due
            self.player.complete()
            self.tags.popleft()
            if self.player.playing:
                self.mark_output()
                self.due += FRAMES
            else:
                self.empty.append(self.now)
                self.due = None
        self.now = target

    def mark_output(self):
        if not self.output or self.output[-1][0] != self.tags[0]:
            self.output.append((self.tags[0], self.now))

    def accept(self, operation):
        # Commands are issued on block boundaries. The bounded peer delay is
        # shorter than one block, so no complete block can arrive meanwhile.
        self.advance(self.now + self.delay)
        if operation in (0x4b, 0x4c):
            self.track += 1 if operation == 0x4b else -1
        elif operation in (0x44, 0x46):
            self.streaming = operation == 0x44
            if self.streaming:
                self.arrival = self.now
        else:
            raise ValueError("unknown remote operation")

    def feed(self, blocks, gap_ms=0):
        if not self.streaming:
            raise ValueError("peer is paused")
        self.arrival += round(gap_ms * self.rate / 1000)
        for _ in range(blocks):
            self.arrival += FRAMES
            self.advance(self.arrival, arrival=True)
            self.tags.append(self.track)
            self.player.submit(FRAMES * 4)
            if self.due is None and self.player.playing:
                self.mark_output()
                self.starts.append(self.now)
                self.due = self.now + FRAMES
            self.advance(self.now)


def trial(player, threshold, rate, delay_ms, gap_ms):
    peer = Peer(player, rate, delay_ms)
    trace = {}

    def send(command):
        event = trace[command] = request(player, command)
        event["model_input_ms"] = peer.ms(peer.now)
        peer.accept(int(event["operation"], 16))
        event["model_peer_ms"] = peer.ms(peer.now)
        if command in ("next", "previous"):
            event["model_track"] = peer.track

    send("play")
    peer.feed(16)
    if peer.starts != [peer.delay + threshold * FRAMES] or peer.empty:
        raise ValueError("unexpected startup or early underrun")
    peer.feed(16, gap_ms)
    if not player.playing or len(peer.starts) != len(peer.empty) + 1:
        raise ValueError("stream did not recover")
    for command in ("next", "previous"):
        send(command)
        peer.feed(14)
        if peer.output[-1][0] != peer.track:
            raise ValueError("track change did not reach the simulated DAC")
        trace[command]["model_first_block_ms"] = peer.ms(peer.output[-1][1])
    send("pause")
    pending = len(player.queue)
    if not pending or not player.playing or peer.due is None:
        raise ValueError("pause experiment requires active output")
    peer.advance(peer.due + (pending - 1) * FRAMES)
    if player.queue or player.playing or not peer.empty:
        raise ValueError("missing final drain")
    stop = peer.empty[-1]
    resume = request(player, "play")
    resume["model_input_ms"] = peer.ms(peer.now)
    peer.accept(int(resume["operation"], 16))
    resume["model_peer_ms"] = peer.ms(peer.now)
    peer.feed(threshold)
    if not player.playing or peer.starts[-1] != stop + peer.delay + threshold * FRAMES:
        raise ValueError("unexpected restart after pause")
    resume["model_first_block_ms"] = peer.ms(peer.starts[-1])
    trace["resume"] = resume
    return {"commands": trace, "model_start_ms": peer.ms(peer.starts[0]),
            "model_underruns_ms": [peer.ms(t) for t in peer.empty[:-1]],
            "model_restarts_ms": [peer.ms(t) for t in peer.starts[1:-1]],
            "pending_after_pause": pending, "model_drain_end_ms": peer.ms(stop),
            "model_pause_to_empty_ms": round(peer.ms(stop) - trace["pause"]["model_input_ms"], 3)}


def check_toggle(player):
    """The same internal command can request play on its second dispatch."""
    request(player, "play")
    request(player, "pause")
    toggle = player.dispatch("pause")
    if len(toggle) != 1 or toggle[0][0] != 0x44:
        raise ValueError("second pause did not toggle to play")


def measure(data, rate=48000, delay_ms=0, gap_ms=350, *, appmain=None):
    """One regular and one interrupted stream per build, plus a direct stop."""
    if rate not in (44100, 48000) or not 0 <= delay_ms <= 100 or not 0 <= gap_ms <= 5000:
        raise ValueError("expected 44100/48000 Hz, peer delay 0..100 ms and gap 0..5000 ms")
    from pause_cycle import pause_trials
    from track_boundary import boundary_trials
    builds = {}
    for gap in dict.fromkeys((0, gap_ms)):
        for threshold, player in players(data, factory=Control, thresholds=(11, 5, 3)).items():
            result = trial(player, threshold, rate, delay_ms, gap)
            builds.setdefault(f"BT{threshold}", {})[f"gap_{gap}_ms"] = result
    for threshold, player in players(data, factory=Control, thresholds=(11, 5, 3)).items():
        for _ in range(14):
            player.submit(4 * FRAMES)
        check_toggle(player)
        player.stop_output()
        builds[f"BT{threshold}"]["independent_stop"] = list(player.events)[:2]
    for threshold, player in players(data, factory=Suspend, thresholds=(11, 5, 3)).items():
        builds[f"BT{threshold}"]["remote_suspend"] = suspend_trial(player, threshold, appmain)
    return {"synthetic_peer": True, "clock": "PCM frames, no radio, UI or speaker timing",
            "rate_hz": rate, "peer_delay_ms": delay_ms, "frames_per_block": FRAMES,
            "variants": builds, "stop_trials": stop_trials(data), "boundary_trials": boundary_trials(data),
            "pause_trials": pause_trials(data, rate)}


# Stop after the filter call and before the subsequent close. The remaining
# session teardown is outside the single-filter fixture.
STOP_ROUTES = {
    "stop": (0x1070503, (0x2f378, 0x1f174, 0x1f1a0, 0x1ee64, 0x1eef4), 0x1eefc),
    "navigation_stop": (0x1070505, (0x2f3d8, 0x1cd04, 0x1cdcc), 0x1cdd4),
}
STOP_CHAIN = (0x25d28, 0x26100, 0x27028, 0x2705c, 0x270ac)
PARTIAL = STATE + 0x334


def stop_control(player, command):
    """Run a positive control to the instruction after the stop call."""
    message, prefix, end = STOP_ROUTES[command]
    route = prefix + STOP_CHAIN
    seen = []

    def step(cpu, pc, width, user):
        if pc in route and (pc != 0x25d28 or player.arg(2) == 5):
            seen.append(pc)

    player.put(MESSAGE + 8, message)
    player.events.clear()
    pending = len(player.queue)
    cpu = player.cpu
    hook = cpu.hook_add(uc.UC_HOOK_CODE, step, begin=0x10000, end=0xeffff)
    try:
        cpu.reg_write(reg.UC_MIPS_REG_SP, STACK + 0xff00)
        cpu.reg_write(reg.UC_MIPS_REG_RA, RETURN)
        cpu.reg_write(reg.UC_MIPS_REG_A0, SESSION)
        cpu.reg_write(reg.UC_MIPS_REG_A1, MESSAGE)
        cpu.emu_start(0x2f2b0, end, timeout=1_000_000, count=50000)
    finally:
        cpu.hook_del(hook)
    if (cpu.reg_read(reg.UC_MIPS_REG_PC) != end or tuple(seen) != route
            or not pending or player.playing or list(player.events) != [
                ("waveOutReset", pending), ("waveOutPause", pending)]):
        raise ValueError(f"incomplete {command} filter stop")
    return [hex(pc) for pc in seen]


def discard_trial(player, command, threshold):
    """Try a local discard only after accepted suspend or a modeled boundary."""
    before = list(player.queue)
    player.submit(4)
    player.events.clear()
    stop_calls = []
    hook = player.cpu.hook_add(uc.UC_HOOK_CODE, lambda *args: stop_calls.append(1),
                               begin=0x27028, end=0x27028)
    try:
        request(player, command)
        if command == "pause":
            ok = (0x1c, Suspend.LABEL, 0, 1, MESSAGE + 8, 0)
            if player.indicate() != (2, [ok], [(2, 0x8066, 0x3070901, 0)]):
                raise ValueError("discard requires accepted suspend")
    finally:
        player.cpu.hook_del(hook)
    if (stop_calls or player.events or not player.playing or len(before) != threshold
            or list(player.queue) != before or player.word(PARTIAL) != 4):
        raise ValueError("unexpected output before synthetic discard")

    # Counterfactual only. No bytes in the file or executable code are edited.
    player.stop_output()
    if player.queue or player.playing or player.word(PARTIAL) != 4:
        raise ValueError("unexpected partial block after WinPlay stop")
    player.put(PARTIAL, 0)
    player.submit(FRAMES * 4 - 4)
    if player.queue or player.playing:
        raise ValueError("stale PCM after discard")
    for n in range(1, threshold + 1):
        player.submit(4 if n == 1 else FRAMES * 4)
        if (len(player.queue) != n or player.playing != (n == threshold)
                or player.word(player.queue[-1] + 4) != FRAMES * 4):
            raise ValueError("unexpected refill after discard")
    return {"boundary": "accepted_suspend" if command == "pause" else "assumed_track_change",
            "natural_stop_calls": len(stop_calls), "synthetic_discard": True,
            "headers_discarded": len(before), "partial_bytes_after_stop": 4,
            "restart_headers": len(player.queue)}


def stop_trials(data):
    results = {}
    for command in (*STOP_ROUTES, "pause", "next", "previous"):
        for n, player in players(data, factory=Suspend, thresholds=(11, 5, 3)).items():
            request(player, "play")
            player.activate()
            for _ in range(n):
                player.submit(FRAMES * 4)
            result = (stop_control(player, command) if command in STOP_ROUTES
                      else discard_trial(player, command, n))
            results.setdefault(f"BT{n}", {})[command] = result
    return results
