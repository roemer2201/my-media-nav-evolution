"""9.1.3 MgrUSB virtual resume. No IPC injection into a running CE image."""
import hashlib
import os
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

import unicorn as uc

sys.path.insert(0, str(Path(__file__).resolve().parent))
from guest import Guest, RW

DIGEST = "740e042fbf9a68dac87325da605e8bcb0d5775e47c209b5b3da3732a6544aad1"
GLOBAL, MANAGER, PLAYER, CONTROL = 0x400000, 0x401000, 0x404000, 0x406000
ROUTE = (0x22478, 0x224d4, 0x1d290, 0x1cf80, 0x11504, "Run", 0x1cf88)


class Resume(Guest):
    """Keep the original dispatchers, virtual resume, guards and graph call."""

    def __init__(self, data, *, paused=1, fast=0, inserted=1, graph=True, ready=1):
        if hashlib.sha256(data).hexdigest() != DIGEST:
            raise ValueError("unsupported MgrUSB.exe")
        super().__init__(data)
        self.inserted = inserted
        self.posted = []
        self.trace = []
        self.cpu.mem_map(GLOBAL, 0x8000, RW)
        self.put(GLOBAL + 0x4c, MANAGER)
        self.put(GLOBAL + 0x34, ready)
        self.put(MANAGER + 0x2320, fast)
        self.put(MANAGER + 0x18d0, paused)
        self.put(PLAYER + 4, CONTROL if graph else 0)
        self.put(CONTROL, CONTROL + 32)
        self.put(CONTROL + 32 + 28, self.trap("lab", "Run"))
        # Substitute singleton lookups, logging, timers, registry, IPC,
        # position updates and pause housekeeping only in this private copy.
        for pc in (0x245c0, 0x23d18, 0x2548c, 0x12610, 0x237ec, 0x1144c,
                   0x1111c, 0x1ee2c, 0x1dcfc):
            target = self.trap("lab", pc)
            self.cpu.mem_write(pc, struct.pack("<II", 0x08000000 | (target >> 2), 0))
        self.cpu.hook_add(uc.UC_HOOK_CODE, self.step, begin=0x10000, end=0x26000)

    def api(self, dll, key):
        if dll != "lab":
            return super().api(dll, key)
        if key == 0x237ec:
            self.posted.append(tuple(self.arg(i) for i in range(5)))
        if key == 0x245c0:
            return GLOBAL
        if key == 0x1144c:
            return PLAYER
        if key == 0x12610:
            if (self.arg(1), self.arg(2)) != (0x27f24, 0x27f68):
                raise ValueError("unexpected registry query")
            return self.inserted
        if key == "Run":
            if self.arg(0) != CONTROL:
                raise ValueError("unexpected IMediaControl")
            self.trace.append("Run")
        return 0

    def step(self, cpu, pc, width, user):
        if pc in ROUTE:
            self.trace.append(pc)
            if pc == 0x1cf88:  # stop at the return from the wrapper
                self.waiting = True
                cpu.emu_stop()

    def deliver(self, message):
        self.invoke(0x21010, GLOBAL, 0x15, message, 0, 0)
        for sender, dest, kind, size, ptr in self.posted.copy():
            if (sender, dest, size, ptr) != (5, 5, 0, 0):
                raise ValueError("unexpected IPC envelope")
            self.invoke(0x21a2c, GLOBAL, sender, kind, size, ptr)
        return tuple(self.trace)


class ResumeTests(unittest.TestCase):
    def test_isolated_dispatch_requires_guest_post_and_graph_return(self):
        with self.assertRaisesRegex(ValueError, "unsupported"):
            Resume(b"unknown")
        probe = Resume.__new__(Resume)
        probe.posted = []
        probe.trace = []
        calls = []
        probe.invoke = lambda *args: calls.append(args)
        self.assertEqual(probe.deliver(0x6f), ())
        self.assertEqual(calls, [(0x21010, GLOBAL, 21, 111, 0, 0)])
        probe.posted = [(5, 5, 110, 0, 0)]
        self.assertEqual(probe.deliver(0x6f), ())
        self.assertEqual(calls[-1], (0x21a2c, GLOBAL, 5, 110, 0, 0))
        for bad in ((4, 5, 110, 0, 0), (5, 4, 110, 0, 0), (5, 5, 110, 4, 0), (5, 5, 110, 0, 1)):
            probe.posted = [bad]
            with self.assertRaisesRegex(ValueError, "envelope"):
                probe.deliver(0x6f)
        probe.arg = lambda i: 0
        with self.assertRaisesRegex(ValueError, "registry"):
            probe.api("lab", 0x12610)
        with self.assertRaisesRegex(ValueError, "IMediaControl"):
            probe.api("lab", "Run")
        cpu = Mock()
        probe.step(cpu, 0x11504, 4, None)
        cpu.emu_stop.assert_not_called()
        probe.step(cpu, 0x1cf88, 4, None)
        cpu.emu_stop.assert_called_once()
        self.assertNotEqual(tuple(probe.trace), ROUTE)

    @unittest.skipUnless(os.environ.get("MEDIANAV_LAB_TEST_IMAGE"), "optional local firmware")
    def test_original_virtual_resume_and_guards(self):
        from main import firmware_files
        data, = firmware_files(Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"]), ("System/MgrUSB.exe",))
        p = Resume(data)
        self.assertEqual(p.deliver(0x6f), ROUTE)
        self.assertEqual(p.posted[0], (5, 5, 0x6e, 0, 0))
        p = Resume(data)
        self.assertEqual(p.deliver(0x6e), ())
        self.assertEqual(p.posted[0], (5, 5, 0x6d, 0, 0))
        for changes, expected in ((dict(ready=0), ()), (dict(fast=1), ROUTE[:1]),
                                  (dict(paused=0), ROUTE[:2]), (dict(inserted=0), ROUTE[:3]),
                                  (dict(graph=False), ROUTE[:4] + (0x1cf88,))):
            with self.subTest(changes=changes):
                self.assertEqual(Resume(data, **changes).deliver(0x6f), expected)
