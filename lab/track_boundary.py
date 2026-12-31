"""9.1.3 Blue.exe stream boundary and callback experiments, not a patch."""
import struct

import unicorn as uc
from unicorn import mips_const as reg

from blue import LIST, STATE, players
from guest import RETURN, STACK
from track_event import notification_trials
from latency import FRAMES, MESSAGE, PARTIAL, REMOTE, SESSION, STREAM, Suspend, request

START = 0x1aca0
START_PASS = 0x1afc8  # accepted response and notifications; before further helpers
START_STOP = 0x1adf0  # immediately after operation 5; before close/open/start
START_SITES = (0x1ad98, 0x1ada8, 0x1adc0, 0x27028, START_STOP,
               0x1aecc, 0x1af88, START_PASS, 0x1aff4, 0x1b02c)


class BoundaryProbe(Suspend):
    def start_indication(self, restart):
        """One synthetic AVDTP Start, bounded at the first unmodeled helper."""
        self.cpu.mem_write(STREAM + 0x11c, bytes([restart]))
        self.cpu.mem_write(MESSAGE, struct.pack("<HBBIB", 0, self.LABEL, 1, MESSAGE + 8, self.HANDLE))
        self.events.clear()
        self.responses.clear()
        self.posts.clear()
        sites = []

        def step(cpu, pc, width, user):
            if pc in START_SITES:
                sites.append(pc)
            if pc in (START_STOP, START_PASS):
                cpu.emu_stop()

        cpu = self.cpu
        hook = cpu.hook_add(uc.UC_HOOK_CODE, step, begin=0x10000, end=0xeffff)
        try:
            cpu.reg_write(reg.UC_MIPS_REG_SP, STACK + 0xff00)
            cpu.reg_write(reg.UC_MIPS_REG_RA, RETURN)
            for i, value in enumerate((SESSION, STREAM, MESSAGE)):
                cpu.reg_write(reg.UC_MIPS_REG_A0 + i, value)
            cpu.emu_start(START, RETURN, timeout=1_000_000, count=200000)
        finally:
            cpu.hook_del(hook)
        return (cpu.reg_read(reg.UC_MIPS_REG_PC), tuple(sites), list(self.events),
                self.responses.copy(), self.posts.copy(), self.cpu.mem_read(STREAM + 0x21, 1)[0],
                self.playing, len(self.queue), self.word(PARTIAL))

    def status_indication(self, status):
        """Playback status is not a track ID. Observe the actual notification."""
        self.cpu.mem_write(MESSAGE + 3, bytes([status]))
        self.events.clear()
        self.posts.clear()
        self.invoke(0x1dc98, SESSION, REMOTE, MESSAGE)
        return (self.cpu.mem_read(REMOTE + 0x218, 1)[0], self.posts.copy(),
                list(self.events), self.playing, len(self.queue), self.word(PARTIAL))

    def late_callback(self, header):
        """Deliver a duplicate independently of the simulated driver's queue."""
        self.messages.append(header)
        self.invoke(0x266cc)
        return self.cpu.mem_read(STATE + 5, 1)[0]


def check_start(observation, suspended, restart, count):
    """Require the actual branch, output events, response and endpoint together."""
    if not suspended:
        expected = (RETURN, (0x1ad98, 0x1aff4, 0x1b02c), [],
                    [(0x1a, Suspend.LABEL, Suspend.HANDLE, 1, MESSAGE + 8, 0x31)],
                    [], 3, True, count, 4)
    elif restart:
        expected = (START_STOP, (0x1ad98, 0x1ada8, 0x1adc0, 0x27028, START_STOP),
                    [("waveOutReset", count), ("waveOutPause", count)], [], [],
                    2, False, count, 4)
    else:
        expected = (START_PASS, (0x1ad98, 0x1ada8, 0x1aecc, 0x1af88, START_PASS), [],
                    [(0x1a, Suspend.LABEL, 0, 1, MESSAGE + 8, 0)],
                    [(2, 0x8066, 0x3070801, 0), (2, 0x8066, 0x3071101, 1)],
                    3, True, count, 4)
    if observation != expected:
        raise ValueError("unexpected Start indication trace")
    return {"start_state": observation[5], "reset_requested": bool(observation[2]),
            "pending_headers": observation[7], "partial_bytes": observation[8],
            "response_observed": bool(observation[3]), "stopped_before_teardown": suspended and restart}


def check_status(observation, status, count):
    expected = (status, [(2, 0x8066, 0x3070801 if status == 1 else 0x3070901, 0)],
                [], True, count, 4)
    if observation != expected:
        raise ValueError("unexpected playback status trace")
    return {"synthetic_status": status, "notified": hex(expected[1][0][2]), "retained_headers": count}


def check_early_callback(count, observation):
    expected = (False, 4, count, True, count + 1, count, count, 255)
    if observation != expected:
        raise ValueError("unexpected early refill or callback evidence")
    return {"old_pending_at_reset": count, "restart_before_old_callbacks": True,
            "guest_pending_after_valid_callback": count, "guest_pending_after_empty_duplicate": 255}


def check_callbacks(drained, before_refill, driver_count, guest_count, reused):
    """The negative control must actually reach the original callback and corrupt the count."""
    if drained != 0 or before_refill != 4 or not reused or driver_count != 25 or guest_count != 24:
        raise ValueError("unexpected late callback evidence")
    return {"drained_headers": drained, "partial_bytes_after_reset": before_refill,
            "old_header_reused": reused, "driver_pending": driver_count,
            "guest_pending_after_duplicate": guest_count}



def check_suspend_pair(accepted, rejected, playing, count, partial, events, threshold):
    ok = (2, [(0x1c, Suspend.LABEL, 0, 1, MESSAGE + 8, 0)], [(2, 0x8066, 0x3070901, 0)])
    error = (2, [(0x1c, Suspend.LABEL, Suspend.HANDLE, 1, MESSAGE + 8, 0x31)], [])
    if (accepted, rejected, playing, count, partial, events) != (ok, error, True, threshold, 4, []):
        raise ValueError("unexpected accepted/rejected Suspend or changed output")


def boundary_trials(data):
    """No radio or real driver. Never equate transport start with track change."""
    results = {}
    for threshold in (11, 5, 3):
        def prepared():
            p = players(data, factory=BoundaryProbe, thresholds=(threshold,))[threshold]
            request(p, "play")
            p.activate()
            for _ in range(threshold):
                p.submit(FRAMES * 4)
            p.submit(4)
            p.events.clear()
            return p

        result = {"notifications": notification_trials(data, threshold)}
        for suspended in (False, True):
            for restart in (0, 1):
                p = prepared()
                if suspended:
                    request(p, "pause")
                    accepted, rejected = p.indicate(), p.indicate()
                    check_suspend_pair(accepted, rejected, p.playing, len(p.queue),
                                       p.word(PARTIAL), list(p.events), threshold)
                result[f"suspended_{int(suspended)}_restart_{restart}"] = check_start(
                    p.start_indication(restart), suspended, restart, threshold)

        result["playback_status"] = [check_status(prepared().status_indication(status), status, threshold)
                                     for status in (0, 1, 2)]
        p = prepared()
        old_header = p.queue[0]
        p.invoke(0x27028, LIST + 0x108)
        at_reset = p.playing, p.word(PARTIAL), len(p.queue)
        p.put(PARTIAL, 0)
        p.submit(FRAMES * 4)
        after_refill = p.playing, len(p.queue)
        p.complete()  # valid old callback, after a new block was submitted
        after_late = len(p.queue), p.cpu.mem_read(STATE + 5, 1)[0]
        while p.queue:
            p.complete()
        result["early_refill"] = check_early_callback(
            threshold, (*at_reset, *after_refill, *after_late, p.late_callback(old_header)))

        p = prepared()
        old_header = p.queue[0]
        p.stop_output()
        drained, partial = len(p.queue), p.word(PARTIAL)
        p.put(PARTIAL, 0)  # counterfactual, local only; discard leftover samples
        for _ in range(25):
            p.submit(FRAMES * 4)
        reused = old_header in p.queue
        count = p.late_callback(old_header)
        result["late_duplicate"] = check_callbacks(drained, partial, len(p.queue), count, reused)
        results[f"BT{threshold}"] = result
    return {"simulated": True, "safe_track_boundary_proven": False, "variants": results}
