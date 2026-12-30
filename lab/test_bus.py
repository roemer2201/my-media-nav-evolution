"""Synthetic high-speed hub, address routing and periodic schedule tests."""

import os
import struct
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

import unicorn as uc

sys.path.insert(0, str(Path(__file__).resolve().parent))
from usb import EHCI, Host, read32, write32


class BusTests(unittest.TestCase):
    def setUp(self):
        self.cpu = uc.Uc(uc.UC_ARCH_MIPS, uc.UC_MODE_MIPS32)
        self.cpu.mem_map(0, 0x8000)
        self.cpu.mem_map(EHCI, 0x1000)
        first, second = Mock(sectors=16), Mock(sectors=32)
        first.read.return_value = b"A" * 512
        second.read.return_value = b"B" * 512
        self.host = Host(self.cpu, (first, second))
        self.hub = self.host.hub
        self.control(0, 0, 5, 2)
        self.control(2, 0, 9, 1)

    def packet(self, address, kind, req, value=0, index=0, length=0):
        setup = struct.pack("<BBHHH", kind, req, value, index, length)
        return self.hub.route(address, 0, 2, setup, 8)

    def control(self, address, kind, req, value=0, index=0, length=0):
        self.packet(address, kind, req, value, index, length)
        data = self.hub.route(address, 0, 1, b"", length)
        if length:
            self.hub.route(address, 0, 0, b"", 0)
        return data

    def enable(self, port, address):
        self.control(2, 0x23, 3, 8, port)
        self.control(2, 0x23, 3, 4, port)
        self.control(0, 0, 5, address)
        self.control(address, 0, 9, 1)

    def test_descriptors_and_single_stick(self):
        for disks in ((), (Mock(),) * 3):
            with self.assertRaises(ValueError):
                Host(self.cpu, disks)
        self.hub = Host(self.cpu, (Mock(),)).hub
        self.assertEqual(self.control(0, 128, 6, 0x100, length=8)[4:], bytes((9, 0, 1, 64)))
        config = self.control(0, 128, 6, 0x200, length=255)
        self.assertEqual(len(config), 25)
        self.assertEqual(config[-5:], bytes((0x81, 3, 1, 0, 12)))
        self.control(0, 0, 5, 2)
        with self.assertRaises(ValueError):
            self.packet(2, 0xa0, 6, 0x2900, 0, 9)
        self.control(2, 0, 9, 1)
        self.assertEqual(self.control(2, 0xa0, 6, 0x2900, length=9),
                         bytes.fromhex("09 29 02 09 00 01 00 00 ff"))
        self.assertEqual(self.control(2, 0xa0, 0, length=4), bytes(4))
        self.control(2, 0x23, 3, 8, 2)
        self.assertEqual(self.control(2, 0xa3, 0, 0, 2, 4), b"\0\1\0\0")
        for port in (0, 2, 3):
            with self.assertRaises(ValueError):
                self.packet(2, 0x23, 3, 4, port)

    def test_default_address_and_status(self):
        for i in (1, 2):
            self.control(2, 0x23, 3, 8, i)
        self.assertEqual(self.hub.route(2, 1, 1, b"", 1), b"\x06")
        self.control(2, 0x23, 1, 16, 1)
        self.control(2, 0x23, 3, 4, 1)
        self.assertEqual(self.control(2, 0xa3, 0, 0, 1, 4), bytes.fromhex("03 05 10 00"))
        with self.assertRaisesRegex(ValueError, "busy"):
            self.packet(2, 0x23, 3, 4, 2)
        self.control(2, 0x23, 1, 20, 1)
        self.assertEqual(self.hub.route(2, 1, 1, b"", 1), b"\x04")
        for address in (0, 2, 128):
            with self.assertRaisesRegex(ValueError, "assignment"):
                self.packet(0, 0, 5, address)
        self.packet(0, 0, 5, 7)
        self.assertNotIn(7, self.hub.addresses)
        self.control(2, 0xa3, 0, 0, 2, 4)
        self.hub.route(0, 0, 1, b"", 0)
        self.assertIs(self.hub.addresses[7], self.host.stick)
        self.assertNotIn(0, self.hub.addresses)
        self.control(2, 0x23, 1, 8, 1)
        self.assertNotIn(7, self.hub.addresses)

    def test_independent_bulk_data_and_reset(self):
        self.enable(2, 6)
        self.enable(1, 9)
        for addr in (9, 6):
            read = struct.pack(">BBIxHB", 0x28, 0, 1, 1, 0)
            cbw = struct.pack("<4sIIBBB16s", b"USBC", addr, 512, 128, 0, len(read), read)
            self.hub.route(addr, 2, 0, cbw, 31)
        for addr, payload in ((6, b"B"), (9, b"A")):
            self.assertEqual(self.hub.route(addr, 1, 1, b"", 512), payload * 512)
            self.assertEqual(self.hub.route(addr, 1, 1, b"", 13), struct.pack("<4sIIB", b"USBS", addr, 0, 0))
        report = self.hub.report()
        self.assertEqual([(p["address"], p["sectors"], p["sectors_read"]) for p in report["ports"]],
                         [(9, 16, 1), (6, 32, 1)])
        for addr, ep, pid in ((5, 1, 1), (2, 2, 0), (2, 1, 0), (6, 2, 1)):
            with self.assertRaises(ValueError):
                self.hub.route(addr, ep, pid, b"", 1)
        self.control(2, 0x23, 3, 4, 1)
        self.assertNotIn(9, self.hub.addresses)
        self.assertIs(self.hub.addresses[6], self.hub.children[1])
        self.assertFalse(self.host.stick.configured)

    def test_root_port_reset_abandons_an_open_command(self):
        # The guest stops after sending a read and resets the port to recover.
        read = struct.pack(">BBIxHB", 0x28, 0, 1, 1, 0)
        cbw = struct.pack("<4sIIBBB16s", b"USBC", 1, 512, 128, 0, len(read), read)
        for disk in (Mock(sectors=16), (Mock(sectors=16),)):
            with self.subTest(hub=isinstance(disk, tuple)):
                host = Host(self.cpu, disk)
                stick = host.stick
                stick.disk.read.return_value = b"A" * 512
                stick.setup(struct.pack("<BBHHH", 0, 9, 1, 0, 0))
                stick.transfer(2, 0, cbw, 31)
                with self.assertRaisesRegex(ValueError, "bulk-only"):
                    stick.transfer(2, 0, cbw, 31)
                host.access(self.cpu, EHCI + 0x64, True, 0x1101)
                self.assertFalse(stick.configured)
                stick.transfer(2, 0, cbw, 31)
                self.assertEqual(stick.transfer(1, 1, b"", 512), b"A" * 512)
                self.assertEqual(stick.sectors_read, 2)

    def test_periodic_interrupt_nak_and_async_progress(self):
        cpu, host = self.cpu, self.host
        for offset, value in ((0x64, 0x1101), (0x64, 0x1001), (0x20, 0x31),
                              (0x34, 0x1fff), (0x38, 0x5002), (0x2c, 0x3ff8)):
            host.access(cpu, EHCI + offset, True, value)
        self.control(0, 0, 5, 2)
        self.control(2, 0, 9, 1)
        for offset in (0, 4):
            write32(cpu, 0x1000 + offset, 0x2002)
        cpu.mem_write(0x2000, struct.pack("<7I", 1, 0x102, 1, 1, 0x3000, 1, 0))
        cpu.mem_write(0x3000, struct.pack("<8I", 1, 1, 0x18180, 0x4000, 0, 0, 0, 0))
        cpu.mem_write(0x5000, struct.pack("<7I", 0x5002, 2, 0, 1, 0x6000, 1, 0))
        cpu.mem_write(0x6000, struct.pack("<8I", 1, 1, 0x80280, 0x7000, 0, 0, 0, 0))
        cpu.mem_write(0x7000, bytes.fromhex("a006002900000900"))
        host.poll(cpu)
        self.assertEqual(host.frame, 0)
        self.assertEqual(read32(cpu, 0x3008), 0x18180)
        self.assertEqual(host.pending, 0)
        self.assertEqual(self.hub.descriptors, 1)
        self.control(2, 0x23, 3, 8, 1)
        host.poll(cpu)
        self.assertEqual(read32(cpu, 0x4000), 2)
        self.assertFalse(read32(cpu, 0x3008) & 128)
        self.assertEqual(host.pending, 1)
        self.assertEqual(self.hub.notifications, 1)
        write32(cpu, 0x1008, 0x2000)
        with self.assertRaisesRegex(ValueError, "periodic"):
            host.poll(cpu)
        host.access(cpu, EHCI + 0x34, True, 0x10000000)
        with self.assertRaisesRegex(ValueError, "frame list"):
            host.poll(cpu)

    def test_hub_kernel_excludes_services(self):
        import hashlib
        from kernel import Kernel
        from test_lab import printer

        blob = printer(b"unexpected boot")
        with patch("kernel.NK_SHA256", hashlib.sha256(blob).hexdigest()):
            with self.assertRaisesRegex(ValueError, "USB hub requires desktop"):
                Kernel(blob).trace(5000, target="services", micom="boot", disk=(Mock(),), storage=Mock())

    def test_hub_cli_only_allows_desktop_with_primary(self):
        import main
        for args in (["desktop", "--usb-hub"], ["desktop", "--usb-second", "b.img"],
                     ["services", "--micom", "boot", "--usb", "a.img", "--usb-hub"]):
            with patch.object(sys, "argv", ["main.py", "--input", __file__] + args), \
                    patch("sys.stderr"), patch("main.open_disk") as opened, self.assertRaises(SystemExit):
                main.main()
            opened.assert_not_called()
        for flags, env, disks in ((["--usb-hub"], {}, ("primary",)),
                                  ([], {"MEDIANAV_LAB_USB_HUB": "1"}, ("primary",)),
                                  (["--usb-second", "b.iso"], {}, ("primary", "extra")),
                                  ([], {"MEDIANAV_LAB_USB_SECOND": "b.iso"}, ("primary", "extra"))):
            args = ["main.py", "desktop", "-s", "--input", __file__, "--usb", "a.img"] + flags
            with patch.object(sys, "argv", args), patch.dict(os.environ, env), patch("main.Window") as view, \
                    patch("main.open_disk", side_effect=[nullcontext(x) for x in disks]) as opened, \
                    patch("main.boot", return_value={"stop": main.DESKTOP}) as boot:
                main.main()
            self.assertEqual(boot.call_args.kwargs["disk"], disks)
            self.assertEqual([c.args[0] for c in opened.call_args_list], [Path("a.img"), Path("b.iso")][:len(disks)])
            view.assert_called_once_with("primary")
