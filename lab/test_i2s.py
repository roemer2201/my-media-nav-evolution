"""Firmware-free TX ring, interrupt arbitration, host routing and CLI checks."""
import io
import os
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import pefile
import unicorn as uc

os.environ["SDL_VIDEODRIVER"] = os.environ["SDL_AUDIODRIVER"] = "dummy"
sys.path.insert(0, str(Path(__file__).resolve().parent))
import main
from desktop import DesktopBoard, GPIC
from i2s import FIFO, FLAG, Output, PSC, TX
from mmc import INTEN, INTSTAT
from usb import read32, write32
from window import MonitorRate, Window, pg


class AudioTests(unittest.TestCase):
    def setUp(self):
        self.cpu = cpu = uc.Uc(uc.UC_ARCH_MIPS, uc.UC_MODE_MIPS32)
        cpu.mem_map(0, 0x10000)
        cpu.mem_map(PSC, 4096)
        cpu.mem_map(TX & ~4095, 8192)
        cpu.mem_map(GPIC, 4096)
        for reg, value in ((TX, 9), (TX + 4, 0x1000), (INTEN, 0x304), (INTSTAT, 0x100),
                           (PSC, 3), (PSC + 8, 0xf41d34f0)):
            write32(cpu, reg, value)
        self.sink = Mock()
        self.audio = Output(self.sink)
        self.block(0x1000, 0x2000, 4096, 0x1040)
        self.block(0x1040, 0x3000, 2944, 0x1000)
        cpu.mem_write(0x2000, b"A" * 4096)
        cpu.mem_write(0x3000, b"B" * 2944)

    def block(self, ptr, src, size, link):
        self.cpu.mem_write(ptr, struct.pack("<8I", 0xbf251904, size, src, 0, FIFO, 0, 0, link >> 5))

    def advance(self, ticks):
        for _ in range(ticks):
            self.audio.tick(self.cpu)

    def test_fifo_short_tail_ack_and_shared_irq(self):
        cpu = self.cpu
        self.advance(21)
        self.sink.assert_called_once_with(48000, b"A" * 4096)
        self.assertEqual(read32(cpu, INTSTAT), 0x100)
        self.advance(1)
        self.assertEqual(read32(cpu, 0x1000), 0x3f251904)
        self.assertEqual(read32(cpu, 0x1018), 1)
        self.assertEqual(read32(cpu, INTSTAT), 0x104)
        self.assertTrue(self.audio.ready(cpu, 1 << 11))
        self.assertFalse(self.audio.ready(cpu, 0))
        self.sink.assert_called_with(48000, b"B" * 2944)
        self.advance(50)
        self.assertEqual(read32(cpu, 0x1058), 0)
        self.audio.access(cpu, TX + 16, True, 0)
        self.assertEqual(read32(cpu, INTSTAT), 0x100)
        self.assertFalse(self.audio.ready(cpu, 1 << 11))
        self.advance(15)
        self.assertEqual(read32(cpu, 0x1058), 1)
        self.assertEqual(self.sink.call_count, 2)
        self.assertEqual(self.audio.report(), {"pcm_frames": 1760, "buffers": 2,
                         "nonzero_buffers": 2, "rates_hz": [48000], "format": "stereo S16LE"})

    def test_stop_after_first_irq_preserves_queued_tail(self):
        self.advance(22)
        self.audio.access(self.cpu, TX + 16, True, 0)
        self.audio.access(self.cpu, TX, True, 8)
        write32(self.cpu, TX, 8)
        self.advance(100)
        self.assertEqual(self.sink.call_count, 2)
        self.assertEqual(read32(self.cpu, 0x1058), 0)
        self.assertEqual(read32(self.cpu, INTSTAT), 0x100)

    def test_disabled_channel_mask_and_invalid_descriptors(self):
        cpu = self.cpu
        for reg, value in ((TX, 8), (INTEN, 0x300), (0x1000, 0x3f251904)):
            old = read32(cpu, reg)
            write32(cpu, reg, value)
            self.advance(100)
            write32(cpu, reg, old)
        self.sink.assert_not_called()
        for reg, value in ((TX + 4, 0x1010), (0x1004, 0), (0x1004, 4097), (0x1004, 6),
                           (0x1008, 0xffffffc0), (0x1010, 0), (0x101c, 0), (PSC, 8)):
            old = read32(cpu, reg)
            write32(cpu, reg, value)
            with self.assertRaises(ValueError):
                self.advance(1)
            write32(cpu, reg, old)
        self.sink.assert_not_called()
        self.assertEqual(read32(cpu, INTSTAT), 0x100)

    def test_44100_and_silence(self):
        write32(self.cpu, PSC, 0x13)
        write32(self.cpu, PSC + 8, 0xf41f34f0)
        self.cpu.mem_write(0x2000, bytes(4096))
        self.advance(23)
        self.sink.assert_called_once_with(44100, bytes(4096))
        self.assertFalse(self.audio.pending)
        self.assertEqual(self.audio.nonzero, 0)
        self.advance(1)
        self.assertTrue(self.audio.pending)

    def test_clock_switch_waits_for_both_ready_flags(self):
        board = DesktopBoard(Mock(), [], None, None)
        board.audio = self.audio
        cpu = self.cpu
        for control, config, status in ((3, 0xf41d34f0, 3), (3, 0xf01d34f0, 1),
                                       (0, 0xf01d34f0, 0), (3, 0xf01f34f0, 1),
                                       (3, 0xf41f34f0, 3)):
            write32(cpu, PSC + 4, control)
            write32(cpu, PSC + 8, config)
            board.devices(cpu, uc.UC_MEM_READ, PSC + 20, 4, 0, None)
            self.assertEqual(read32(cpu, PSC + 20), 0x1200 | status)

    def test_board_can_signal_without_mmc_and_keeps_rtc(self):
        cpu = Mock(mem_read=self.cpu.mem_read, mem_write=self.cpu.mem_write)
        board = DesktopBoard(Mock(), [], None, None)
        self.assertNotIn("guest_audio", board.report())
        board.audio = self.audio
        board.enabled_irqs = (1 << 20) | (1 << 11)
        self.advance(22)
        for tick, wanted in enumerate((75, 84, 75), 1):
            cpu.reg_read.return_value = tick
            board.interrupt(cpu, uc.UC_MEM_READ, GPIC + 0x30, 0)
            self.assertEqual(board.irq, wanted)
            board.interrupt(cpu, uc.UC_MEM_WRITE, GPIC + 0x28, 1 << (wanted - 64))
        board.devices(cpu, uc.UC_MEM_WRITE, TX + 16, 4, 0, None)
        self.assertFalse(self.audio.pending)
        self.assertEqual(board.report()["guest_audio"]["buffers"], 2)

    def test_host_volume_standby_and_backpressure(self):
        with patch.object(pg, "mixer") as mixer:
            mixer.get_init.return_value = (48000, -16, 2)
            window = Window(Mock())
            try:
                window.enable_audio()
                speaker = mixer.Channel.return_value
                speaker.get_queue.return_value = None
                window.pcm(48000, bytes(16))
                mixer.Sound.assert_called_once_with(buffer=bytes(16))
                speaker.queue.assert_called_once_with(mixer.Sound.return_value)
                window.control("next")
                mixer.music.play.assert_not_called()
                window.control("mute")
                speaker.set_volume.assert_called_with(0)
                speaker.get_queue.side_effect = [Mock(), None]
                window.pcm(48000, bytes(16))
                self.assertEqual(window.audio_drops, 0)
                speaker.get_queue.side_effect = None
                speaker.get_queue.return_value = Mock()
                with patch("window.time.monotonic", side_effect=[0, 1]):
                    window.pcm(48000, bytes(16))
                window.control("power")
                speaker.stop.assert_called_once()
                speaker.get_queue.return_value = None
                window.pcm(44100, bytes(16))
                self.assertEqual(window.audio_drops, 2)
                self.assertEqual(speaker.queue.call_count, 2)
            finally:
                window.close()

    def test_resampling_is_independent_of_dma_boundaries(self):
        raw = b"".join(struct.pack("<hh", i - 22050, 22050 - i) for i in range(44100))
        whole = MonitorRate().convert(44100, raw)
        self.assertEqual(len(whole), 48000 * 4)
        self.assertEqual(whole[:4], raw[:4])
        self.assertEqual(whole[-4:], raw[-4:])
        for size in (4, 2944, 4096):
            converter = MonitorRate()
            parts = [converter.convert(44100, raw[i:i+size]) for i in range(0, len(raw), size)]
            self.assertEqual(b"".join(parts), whole)
        # 147 input frames align exactly with 160 output frames.
        self.assertEqual(whole[159*4:160*4], raw[146*4:147*4])
        self.assertEqual(struct.unpack_from("<hh", whole, 4), (-22049, 22049))

    def test_conversion_interpolates_stereo_and_resets_on_rate_change(self):
        converter = MonitorRate()
        first = struct.pack("<hh", -8000, 8000)
        second = struct.pack("<hh", 8000, -8000)
        self.assertEqual(converter.convert(44100, first), first)
        self.assertEqual(converter.convert(44100, second), struct.pack("<hh", 5400, -5400))
        self.assertIs(converter.convert(48000, first), first)
        self.assertEqual(converter.convert(44100, second), second)
        with self.assertRaises(ValueError):
            converter.convert(32000, first)
        with self.assertRaises(ValueError):
            converter.convert(48000, first[:-1])

    def test_real_sdl_dummy_sink(self):
        w = Window(None)
        try:
            w.enable_audio()
            for rate in (48000, 44100):
                w.pcm(rate, b"\x00\x01\x00\x02" * rate)
                sound = w.speaker.get_sound()
                self.assertAlmostEqual(sound.get_length(), 1, places=3)
                self.assertEqual(sound.get_raw()[:2], b"\x00\x01")
                w.speaker.stop()
        finally:
            w.close()

    def test_ce_examples_compile_with_their_audio_imports(self):
        # Only the optional firmware tests run them. Catch build errors earlier.
        from build import compile_app
        apps = Path(__file__).resolve().parent / "apps"
        for name, wanted in (("speaker.c", {399, 385, 387, 384}), ("mp3test.c", {528, 530, 529})):
            with self.subTest(name=name):
                image = pefile.PE(data=compile_app(apps / name))
                self.assertEqual(image.FILE_HEADER.Machine, 0x166)
                imports = {item.ordinal for dll in image.DIRECTORY_ENTRY_IMPORT for item in dll.imports}
                self.assertLessEqual(wanted, imports)

    def test_cli_is_opt_in_and_requires_window(self):
        base = ["main.py", "desktop", "--input", __file__, "-s"]
        with patch.dict(os.environ, {"MEDIANAV_LAB_GUEST_AUDIO": "1"}), \
                patch("main.Window") as window, patch("main.boot") as boot, \
                patch("sys.stderr", io.StringIO()):
            boot.return_value = {"stop": main.DESKTOP, "guest_audio": {}}
            for args in (["--output", "unused.png"], ["--no-guest-audio"], []):
                with patch.object(sys, "argv", base + args):
                    if "--output" in args:
                        with self.assertRaises(SystemExit):
                            main.main()
                        window.assert_not_called()
                    else:
                        main.main()
                        expected = None if args else window.return_value.pcm
                        self.assertIs(boot.call_args.kwargs["audio"], expected)
            window.return_value.enable_audio.assert_called_once()
