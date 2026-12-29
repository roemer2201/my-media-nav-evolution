"""Offline desktop and USB tests. No proprietary files, external audio or display."""

import hashlib
import io
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pycdlib
import unicorn as uc

os.environ["SDL_VIDEODRIVER"] = os.environ["SDL_AUDIODRIVER"] = "dummy"
sys.path.insert(0, str(Path(__file__).resolve().parent))

from desktop import APPLICATIONS, LAUNCHER, LCD, VIDEO, DesktopBoard, desktop_pixels, has_logo
from media import open_disk
from usb import EHCI, Host, Stick, pages, read32, write32
from window import Window, pg, surface


class LauncherTests(unittest.TestCase):
    def test_shared_virtual_addresses_are_not_proof_of_startup(self):
        cpu = Mock()
        board = DesktopBoard(cpu, [], None, None, profile="launcher")
        cpu.mem_write.assert_any_call(0xffc94, bytes(2))
        # udevice.exe also executes this PC during the same boot.
        cpu.reg_read.return_value = 0x405d84
        board.entry(cpu, 0x12d84, 4, None)
        self.assertFalse(board.entries)
        for pc, (address, _) in board.rom.items():
            cpu.reg_read.return_value = address
            board.entry(cpu, pc, 4, None)
        self.assertTrue(board.report()["os_booted"])
        self.assertFalse(board.stop)

        for invalid in (0xffffffff, 0x20000ff0, 0x1ff0):
            cpu.reg_read.return_value = invalid
            board.application(cpu, 0x2be20, 4, None)
        cpu.mem_read.assert_not_called()
        cpu.reg_read.return_value = 0x1234e20
        cpu.mem_read.return_value = bytes(128)
        board.application(cpu, 0x2be20, 4, None)
        self.assertFalse(board.applications)
        cpu.emu_stop.assert_not_called()
        fixture = ("UpgradeManager.exe", hashlib.sha256(bytes(128)).hexdigest())
        with patch.dict(APPLICATIONS, {0x2be20: fixture}):
            board.application(cpu, 0x2be20, 4, None)
        self.assertEqual(board.stop, [LAUNCHER])
        cpu.emu_stop.assert_called_once()

    def test_explorer_records_first_matching_entry_and_keeps_running(self):
        cpu = Mock()
        board = DesktopBoard(cpu, [], None, None)
        cpu.mem_write.assert_any_call(0xffc94, b"\x01\x00")
        cpu.reg_read.return_value = 0x1234dc0
        cpu.mem_read.return_value = bytes(128)
        fixture = ("MgrUSB.exe", hashlib.sha256(bytes(128)).hexdigest())
        with patch.dict(APPLICATIONS, {0x25dc0: fixture}):
            for ticks in (11, 12):
                board.ticks = ticks
                board.application(cpu, 0x25dc0, 4, None)
        self.assertEqual(board.report()["applications"]["MgrUSB.exe"], {"entry": "0x25dc0", "rtc_ticks": 11})
        self.assertFalse(board.report()["os_booted"])
        cpu.emu_stop.assert_not_called()


class MediaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.raw = self.root / "volume.img"
        self.iso = self.root / "input.iso"

    def test_joliet_to_fat_and_cleanup(self):
        from pyfatfs.PyFatFS import PyFatFS
        source = pycdlib.PyCdlib()
        source.new(joliet=3)
        source.add_directory(iso_path="/MUSIC", joliet_path="/Musik")
        data = bytes(range(256)) * 52
        source.add_fp(io.BytesIO(data), len(data), iso_path="/MUSIC/FILE.WAV;1",
                      joliet_path="/Musik/Test 1.wav")
        source.write(str(self.iso))
        source.close()
        original = self.iso.read_bytes()
        messages = []
        with patch("media.time") as clock:
            clock.monotonic.side_effect = (0, 1, 1)
            with open_disk(self.iso, progress=messages.append) as disk:
                self.assertFalse(disk.stream.writable())
                self.assertEqual(disk.partition, 0)
                image = Path(disk.stream.name)
                with PyFatFS(str(image), read_only=True) as fat:
                    self.assertEqual(fat.readbytes("/Musik/Test 1.wav"), data)
                self.assertRaises(ValueError, disk.read, disk.sectors, 1)
        self.assertEqual(messages, [
            "Scanning ISO directory tree",
            "Converting ISO to FAT32 (0/2 entries)",
            "Converting ISO to FAT32 (1/2 entries)",
            "Converted ISO to FAT32 (2/2 entries)",
        ])
        self.assertFalse(image.exists())
        self.assertEqual(self.iso.read_bytes(), original)

    def test_joliet_version_suffix(self):
        from pyfatfs.PyFatFS import PyFatFS
        source = pycdlib.PyCdlib()
        source.new(joliet=3)
        for number, name in enumerate(("Song.mp3;1", "noext.;1", "a;b.txt")):
            source.add_fp(io.BytesIO(b"x"), 1, iso_path=f"/F{number}.BIN;1", joliet_path="/" + name)
        source.write(str(self.iso))
        source.close()
        with open_disk(self.iso) as disk, PyFatFS(disk.stream.name, read_only=True) as fat:
            self.assertEqual(sorted(fat.listdir("/")), ["Song.mp3", "a;b.txt", "noext"])

    def test_joliet_invalid_fat_name(self):
        source = pycdlib.PyCdlib()
        source.new(joliet=3)
        source.add_fp(io.BytesIO(b"x"), 1, iso_path="/F.BIN;1", joliet_path="/track:1.mp3;1")
        source.write(str(self.iso))
        source.close()
        messages = []
        with self.assertRaisesRegex(ValueError, "invalid or ambiguous FAT name"), \
                open_disk(self.iso, progress=messages.append):
            pass
        self.assertEqual(messages, ["Scanning ISO directory tree"])

    def test_mbr_and_truncated_partition(self):
        from pyfatfs.PyFat import PyFat
        self.raw.touch()
        fs = PyFat()
        fs.mkfs(str(self.raw), 32, size=64 << 20)
        fs.close()
        with open_disk(self.raw) as disk:
            boot = disk.read(0, 1)
            count = disk.sectors
        mbr = bytearray(512)
        mbr[510:] = b"\x55\xaa"
        struct.pack_into("<B3xII", mbr, 450, 12, 2048, count)
        with self.raw.open("wb") as stream:
            stream.write(mbr)
            stream.seek(2048 * 512)
            stream.write(boot)
            stream.truncate((2048 + count) * 512)
        with open_disk(self.raw) as disk:
            self.assertEqual(disk.partition, 2048)
            self.assertEqual(disk.read(2048, 1), boot)
        with self.raw.open("r+b") as stream:
            stream.truncate(count * 512)
        with self.assertRaises(ValueError), open_disk(self.raw):
            pass

    def test_invalid_images(self):
        for path in (self.iso, self.raw):
            path.write_bytes(b"bad")
            with self.assertRaises(ValueError), open_disk(path):
                pass


class FakeDisk:
    sectors = 1234

    def read(self, start, count):
        return bytes([start]) * (count * 512)


class UsbTests(unittest.TestCase):
    def test_bad_packet_lengths(self):
        stick = Stick(FakeDisk())
        with self.assertRaisesRegex(ValueError, "setup packet length"):
            stick.transfer(0, 2, bytes(7), 7)
        with self.assertRaisesRegex(ValueError, "command length"):
            stick.transfer(2, 0, bytes(30), 30)

    def command(self, stick, op, start=1):
        block = struct.pack(">BBIxHB", op, 0, start, 1, 0)
        cbw = struct.pack("<4sIIBBB16s", b"USBC", 123, 512, 0x80 if op == 40 else 0,
                          0, len(block), block)
        stick.transfer(2, 0, cbw, 31)

    def test_scsi_read_and_write_protection(self):
        stick = Stick(FakeDisk())
        self.command(stick, 40)
        self.assertEqual(stick.transfer(1, 1, b"", 512), bytes([1]) * 512)
        self.assertEqual(stick.transfer(1, 1, b"", 13), struct.pack("<4sIIB", b"USBS", 123, 0, 0))
        self.command(stick, 42)
        stick.transfer(2, 0, bytes(512), 512)
        self.assertEqual(stick.transfer(1, 1, b"", 13)[12], 1)
        self.assertEqual(stick.sense, (7, 0x27))
        self.command(stick, 40, 1234)
        self.assertEqual(stick.sense, (5, 0x21))
        self.assertEqual(stick.sectors_read, 1)
        # The status must not arrive in place of the missing sector.
        self.assertEqual(stick.transfer(1, 1, b"", 512), bytes(512))
        self.assertEqual(stick.transfer(1, 1, b"", 13), struct.pack("<4sIIB", b"USBS", 123, 512, 1))
        self.command(stick, 40)
        self.assertEqual(stick.transfer(1, 1, b"", 512), bytes([1]) * 512)

    def test_ehci_short_packet(self):
        cpu = uc.Uc(uc.UC_ARCH_MIPS, uc.UC_MODE_MIPS32)
        cpu.mem_map(0, 0x8000)
        cpu.mem_map(EHCI, 0x1000)
        for following, alternate, retired in ((0x2080, 1, True), (1, 0x2080, True), (1, 1, False)):
            host = Host(cpu, FakeDisk())
            for offset, value in [(0x20, 0x21), (0x38, 0x1002), (0x64, 0x1101), (0x64, 0x1001)]:
                host.access(cpu, EHCI + offset, True, value)
            cpu.mem_write(0x1000, struct.pack("<7I", 0x1002, 0, 0, 1, 0x2000, 1, 0))
            cpu.mem_write(0x2000, struct.pack("<8I", 0x2040, 1, 0x80280, 0x3000, 0, 0, 0, 0))
            cpu.mem_write(0x3000, bytes.fromhex("8006000100004000"))  # 64 bytes, 18 available
            cpu.mem_write(0x2040, struct.pack("<8I", following, alternate, 0x400180, 0x4000, 0, 0, 0, 0))
            cpu.mem_write(0x2080, struct.pack("<8I", 1, 1, 0x80, 0, 0, 0, 0, 0))  # status OUT
            host.poll(cpu)
            with self.subTest(following=following, alternate=alternate):
                self.assertEqual(read32(cpu, 0x2048) >> 16, 64 - 18)
                self.assertEqual(not read32(cpu, 0x2088) & 128, retired)
                self.assertEqual(host.pending, 1)  # short packet, no IOC anywhere

    def test_ehci_control_in_across_pages(self):
        cpu = uc.Uc(uc.UC_ARCH_MIPS, uc.UC_MODE_MIPS32)
        cpu.mem_map(0, 0x8000)
        cpu.mem_map(EHCI, 0x1000)
        host = Host(cpu, FakeDisk())
        for offset, value in [(0x20, 0x21), (0x38, 0x1002), (0x64, 0x1101), (0x64, 0x1001)]:
            host.access(cpu, EHCI + offset, True, value)
        cpu.mem_write(0x1000, struct.pack("<7I", 0x1002, 0, 0, 1, 0x2000, 1, 0))
        cpu.mem_write(0x2000, struct.pack("<8I", 0x2040, 1, 0x80280, 0x3000, 0, 0, 0, 0))
        cpu.mem_write(0x3000, bytes.fromhex("8006000100001200"))
        cpu.mem_write(0x2040, struct.pack("<8I", 1, 1, 0x128180, 0x4ffc, 0x6000, 0, 0, 0))
        host.poll(cpu)
        self.assertEqual(cpu.mem_read(0x4ffc, 4), b"\x12\x01\x00\x02")
        self.assertEqual(cpu.mem_read(0x6003, 1), b"\x40")
        self.assertFalse(read32(cpu, 0x2048) & 128)
        self.assertEqual(host.pending, 1)
        host.access(cpu, EHCI + 0x24, True, 1)
        self.assertEqual(host.pending, 0)
        with self.assertRaises(ValueError):
            list(pages([0, 0, 0, EHCI], 8))

    def test_resumed_dma_preserves_neighboring_memory(self):
        # C_Page selects pointer 1. Its low bits and those of pointer 2
        # must not shift either side of the transfer.
        cpu = uc.Uc(uc.UC_ARCH_MIPS, uc.UC_MODE_MIPS32)
        cpu.mem_map(0, 0x9000)
        cpu.mem_map(EHCI, 0x1000)
        host = Host(cpu, FakeDisk())
        payload = b"abcdefgh"
        for pid in (1, 0):
            with self.subTest(pid=pid):
                cpu.mem_write(0x3000, b"!" * 0x6000)
                token = (len(payload) << 16) | (1 << 12) | (pid << 8) | 0x80
                cpu.mem_write(0x2000, struct.pack("<8I", 1, 1, token, 0x3ffc, 0x6123, 0x4756, 0, 0))
                host.stick.transfer = Mock(return_value=payload if pid else b"")
                if not pid:
                    cpu.mem_write(0x6ffc, payload[:4])
                    cpu.mem_write(0x4000, payload[4:])
                host.queue(cpu, 0x1000, 1 if pid else 2, 0x2000)
                host.stick.transfer.assert_called_once_with(1 if pid else 2, pid, b"" if pid else payload, 8)
                expected = bytearray(b"!" * 0x6000)
                expected[0x3ffc:0x4000] = payload[:4]
                expected[0x1000:0x1004] = payload[4:]
                self.assertEqual(bytes(cpu.mem_read(0x3000, 0x6000)), bytes(expected))
                self.assertFalse(read32(cpu, 0x2008) & 128)

    def test_dma_page_list(self):
        pointers = [0x20234, 0x41234, 0x32fff, 0x50001, 0x60abc]
        spans = [(0x20234, 0xdcc), (0x41000, 4096), (0x32000, 4096), (0x50000, 4096), (0x60000, 4096)]
        # Reserved bits in the later pointers are no offset.
        self.assertEqual(list(pages([0, 0, 0, *pointers], 0xdcc + 4 * 4096)), spans)
        self.assertEqual(list(pages([0, 0, 0, *pointers], 0xdcc + 5)), [spans[0], (0x41000, 5)])
        self.assertEqual(list(pages([0, 0, 0, *pointers], 0)), [])
        # C_Page 2 starts at the third pointer with the offset of the first.
        self.assertEqual(list(pages([0, 0, 2 << 12, *pointers], 4096)), [(0x32234, 0xdcc), (0x50000, 0x234)])
        for token, length in ((0, 0xdcd + 4 * 4096), (4 << 12, 4096), (5 << 12, 1)):
            with self.subTest(token=token), self.assertRaisesRegex(ValueError, "incomplete"):
                list(pages([0, 0, token, *pointers], length))


class WindowTests(unittest.TestCase):
    @patch.object(pg, "mixer")
    def test_player_buttons_and_shortcuts(self, mixer):
        from pyfatfs.PyFat import PyFat
        from pyfatfs.PyFatFS import PyFatFS
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "music.img"
            path.touch()
            fs = PyFat()
            fs.mkfs(str(path), 32, size=64 << 20)
            fs.close()
            with PyFatFS(str(path)) as fat:
                fat.writebytes("/a.mp3", b"first")
                fat.writebytes("/b.MP3", b"second")
            with open_disk(path) as disk:
                window = Window(disk)
                self.addCleanup(window.close)
                buttons = []

                def press(x):
                    pg.event.post(pg.event.Event(pg.MOUSEBUTTONDOWN, pos=(x, 519), button=1))
                    pg.event.post(pg.event.Event(pg.MOUSEBUTTONUP, pos=(x, 519), button=1))
                    self.assertTrue(window(None, buttons))

                press(660)
                self.assertEqual(mixer.music.load.call_args.args[0].read(), b"first")
                press(660)
                self.assertEqual(mixer.music.load.call_args.args[0].read(), b"second")
                press(585)
                self.assertEqual(window.index, 0)
                press(40)
                mixer.music.pause.assert_called_once()
                press(660)
                self.assertEqual(mixer.music.play.call_count, 3)
                press(40)
                mixer.music.unpause.assert_called_once()
                press(750)
                self.assertEqual(window.index, -1)
                for key in (pg.K_F5, pg.K_m, pg.K_F6):
                    pg.event.post(pg.event.Event(pg.KEYDOWN, key=key))
                window(None, buttons)
                self.assertEqual(mixer.music.play.call_count, 4)
                mixer.music.set_volume.assert_called_with(0)
                self.assertEqual(mixer.music.stop.call_count, 2)
                self.assertEqual(disk.stream.tell(), 512)
                self.assertFalse(buttons)

    @patch.object(pg, "mixer")
    def test_broken_track_does_not_block_next(self, mixer):
        window = Window(None)
        self.addCleanup(window.close)
        window.disk = SimpleNamespace(stream=SimpleNamespace(name="unused"), partition=0)
        window.tracks = ["/a.mp3", "/b.mp3", "/c.mp3"]
        with patch("pyfatfs.PyFatFS.PyFatFS") as volume:
            fat = volume.return_value.__enter__.return_value
            fat.getsize.return_value = 1
            fat.openbin.return_value.__enter__.return_value.read.return_value = b"x"
            mixer.music.load.side_effect = (None, pg.error("broken"), None)
            for index, message in enumerate(("/a.mp3", "broken", "/c.mp3")):
                window.control("next")
                self.assertEqual((window.index, window.message), (index, message))

    @patch.object(pg, "mixer")
    def test_large_track_stops_previous_audio(self, mixer):
        window = Window(None)
        self.addCleanup(window.close)
        window.disk = SimpleNamespace(stream=SimpleNamespace(name="unused"), partition=0)
        window.tracks = ["/a.mp3", "/large.mp3", "/b.mp3"]
        with patch("pyfatfs.PyFatFS.PyFatFS") as volume:
            fat = volume.return_value.__enter__.return_value
            fat.getsize.side_effect = (1, 129 << 20, 1)
            fat.openbin.return_value.__enter__.return_value.read.return_value = b"x"
            window.control("next")
            mixer.music.stop.reset_mock()
            window.control("next")
            self.assertEqual(window.message, "MP3 exceeds 128 MiB")
            mixer.music.stop.assert_called_once()
            window.control("next")
            self.assertEqual(window.message, "/b.mp3")
            self.assertEqual(mixer.music.play.call_count, 2)

    def test_standby_before_first_frame(self):
        window = Window(None)
        self.addCleanup(window.close)
        start = window.screen.subsurface((0, 0, 800, 480)).copy().get_buffer().raw
        for expected in (False, True):
            window.control("power")
            self.assertTrue(window(None, []))
            shown = window.screen.subsurface((0, 0, 800, 480)).copy().get_buffer().raw
            self.assertEqual(shown == start, expected)

    def test_only_guest_pixels_in_capture(self):
        cpu = uc.Uc(uc.UC_ARCH_MIPS, uc.UC_MODE_MIPS32)
        cpu.mem_map(LCD, 4096)
        cpu.mem_map(VIDEO, 0x100000)
        self.assertIsNone(desktop_pixels(cpu))
        for offset, value in ((4, 0x98f9df80), (0x24, 1), (0x104, 0x2c58f9df),
                              (0x108, 0x864000), (0x10c, VIDEO)):
            write32(cpu, LCD + offset, value)
        cpu.mem_write(VIDEO, bytes.fromhex("00f8e0071f00"))
        pixels = desktop_pixels(cpu)
        self.assertFalse(has_logo(pixels))
        image = surface(pixels)
        self.assertEqual(image.get_size(), (800, 480))
        for i, channel in enumerate((0, 1, 2)):
            self.assertEqual(image.get_at((i, 0))[channel], 255)
        out = io.BytesIO()
        pg.image.save(image, out, "image.png")
        self.assertTrue(out.getvalue().startswith(b"\x89PNG"))

    def test_panel_and_screen_are_separate(self):
        window = Window(None)
        self.addCleanup(window.close)
        buttons = []
        frame = bytes(800 * 480 * 2)

        def click(x, y):
            for event in (pg.MOUSEBUTTONDOWN, pg.MOUSEBUTTONUP):
                pg.event.post(pg.event.Event(event, pos=(x, y), button=1))
            self.assertTrue(window(frame, buttons))

        click(40, 519)
        click(35, 22)
        self.assertTrue(window.standby)
        click(40, 519)
        click(150, 519)
        self.assertEqual(window.volume, 55)
        click(227, 519)
        self.assertTrue(window.muted)
        click(108, 519)
        self.assertEqual(window.volume, 50)
        self.assertFalse(window.muted)
        self.assertFalse(buttons)
        click(35, 22)
        self.assertEqual(buttons, [(7, 35, 22), (13, 35, 22)])
        pg.event.post(pg.event.Event(pg.QUIT))
        self.assertFalse(window(frame, buttons))
