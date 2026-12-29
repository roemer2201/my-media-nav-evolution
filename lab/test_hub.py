"""Test-only high-speed hub probe. No hub or downstream devices are emulated."""

import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from usb import DEVICE, Stick

HUB_DEVICE = DEVICE[:4] + bytes((9, 0, 1)) + DEVICE[7:]
HUB_CONFIG = bytes.fromhex(
    "09 02 19 00 01 01 00 c0 00"  # self-powered
    "09 04 00 00 01 09 00 00 00"  # hub interface
    "07 05 81 03 01 00 0c")       # interrupt IN, one byte


class HubProbe(Stick):
    """Reuse endpoint zero until CE requests a hub descriptor."""

    def __init__(self, disk, stop):
        super().__init__(disk)
        self.stop = stop
        self.requested = False

    def setup(self, packet):
        if len(packet) != 8:
            raise ValueError("invalid USB setup packet length")
        kind, request, value, index, length = struct.unpack("<BBHHH", packet)
        if (kind, request, value) == (0x80, 6, 0x100):
            self.control = HUB_DEVICE[:length]
        elif (kind, request, value) == (0x80, 6, 0x200):
            self.control = HUB_CONFIG[:length]
        elif (kind, request, value, index, length) == (0xa0, 6, 0x2900, 0, 9) and self.configured:
            self.control = b""
            self.requested = True
            self.stop()
        else:
            super().setup(packet)


class HubTests(unittest.TestCase):
    def test_partial_and_full_descriptors(self):
        stop = Mock()
        probe = HubProbe(None, stop)
        for value, size, total in ((0x100, 8, 18), (0x200, 9, 25)):
            probe.setup(struct.pack("<BBHHH", 128, 6, value, 0, size))
            partial = probe.control
            self.assertEqual(len(partial), size)
            probe.setup(struct.pack("<BBHHH", 128, 6, value, 0, 255))
            self.assertEqual(len(probe.control), total)
            self.assertEqual(probe.control[:size], partial)
            if value == 0x100:
                self.assertEqual(probe.control[4:7], bytes((9, 0, 1)))
            else:
                self.assertEqual(probe.control[2:4], bytes((25, 0)))
                self.assertEqual(probe.control[13:15], bytes((1, 9)))
                self.assertEqual(probe.control[20:22], bytes((0x81, 3)))
        stop.assert_not_called()

    def test_only_exact_configured_hub_request_stops(self):
        stop = Mock()
        probe = HubProbe(None, stop)
        packet = struct.pack("<BBHHH", 0xa0, 6, 0x2900, 0, 9)
        with self.assertRaises(ValueError):
            probe.setup(packet)
        probe.setup(struct.pack("<BBHHH", 0, 9, 1, 0, 0))
        for offset in range(8):
            bad = bytearray(packet)
            bad[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                probe.setup(bad)
        self.assertFalse(probe.requested)
        stop.assert_not_called()
        probe.setup(packet)
        self.assertTrue(probe.requested)
        stop.assert_called_once_with()
