"""Offline checks for the optional, synthetic 9.1.3 COM2 peer."""

import hashlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import unicorn as uc

sys.path.insert(0, str(Path(__file__).resolve().parent))
import main
from desktop import APPLICATIONS, HOME, STARTUP_TICKS, DesktopBoard, has_home
from micom import Micom, SITES, frame
from uart import IER, IIR, LSR, RX, TX, Transmitter


class MicomTests(unittest.TestCase):
    def send(self, peer, data):
        return b"".join(peer.send(value) for value in data)

    def test_io_status_read_is_passive_and_exact(self):
        for mode in ("ack", "boot", "boot-poll"):
            peer = Micom(mode)
            self.send(peer, frame(1, 1, 0, b""))
            peer.status_seen = True
            packet = frame(9, 5, 1, b"\x90\0\0\0")
            for wrong in (packet[:-1] + bytes((packet[-1] ^ 1,)), frame(9, 5, 1, bytes(4)),
                          frame(9, 5, 1, bytes((0, 0, 0, 144))), frame(9, 5, 2, packet[4:8]),
                          frame(1, 5, 1, packet[4:8]), frame(9, 6, 1, packet[4:8])):
                self.assertEqual(self.send(peer, wrong), b"")
            self.assertEqual(self.send(peer, packet[:-1]), b"")
            self.assertEqual(peer.io_status_reads, 0)
            self.assertEqual(self.send(peer, packet[-1:] + packet * 2), b"")
            self.assertEqual(peer.io_status_reads, 3)
            self.assertEqual((peer.periodic_polls, peer.polls, peer.replies), (0, 1, 1))

    def test_wire_layout_and_first_boot_only(self):
        peer = Micom("boot")
        poll = frame(1, 1, 0, b"")
        self.assertEqual(poll, bytes.fromhex("aa 11 00 00 bb"))
        self.assertEqual(self.send(peer, poll[:-1]), b"")
        reply = peer.send(poll[-1])
        self.assertEqual(reply, bytes.fromhex("a6 aa 12 00 02 00 00 ba"))
        self.assertEqual(self.send(peer, poll), b"")
        self.assertEqual((peer.polls, peer.replies), (2, 1))

    def test_unrelated_or_invalid_traffic_is_ignored(self):
        for mode in ("boot", "ack"):
            peer = Micom(mode)
            for data in (b"\x00\xa6", bytes.fromhex("aa 11 00 00 00"),
                         frame(1, 5, 2, bytes(4)), frame(1, 1, 15, b""),
                         frame(2, 1, 0, b""), frame(1, 1, 0, frame(1, 1, 0, b""))):
                self.assertEqual(self.send(peer, data), b"")
            self.assertEqual((peer.polls, peer.replies), (0, 0))
        self.assertEqual(self.send(peer, frame(1, 1, 0, b"") * 3), b"\xa6" * 3)

    def test_periodic_ack_requires_boot_handler_and_opt_in(self):
        periodic = frame(1, 1, 255, b"")
        for mode in ("boot", "boot-poll", "ack"):
            with self.subTest(mode=mode):
                peer = Micom(mode)
                self.assertEqual(self.send(peer, periodic), b"")
                self.assertTrue(self.send(peer, frame(1, 1, 0, b"")))
                self.assertEqual(self.send(peer, periodic), b"")
                peer.status_seen = True
                invalid = (periodic[:-1] + bytes((periodic[-1] ^ 1,)),
                           frame(0, 1, 255, b""), frame(1, 2, 255, b""),
                           frame(1, 1, 255, b"x"), frame(1, 1, 12, b""),
                           frame(1, 5, 1, bytes(4)), frame(3, 6, 1, bytes(5)))
                for packet in invalid:
                    self.assertEqual(self.send(peer, packet), b"")
                self.assertEqual(peer.periodic_polls, 0)
                count = 2 if mode == "boot-poll" else 0
                self.assertEqual(self.send(peer, periodic * 2), bytes((0xa6,)) * count)
                self.assertEqual((peer.periodic_polls, peer.periodic_acks), (2, count))
                self.assertEqual(peer.replies, 1 + count)
                if mode != "ack":
                    self.assertEqual(self.send(peer, frame(1, 1, 0, b"")), b"")

    def test_switches_require_services(self):
        for args in (["--micom", "ack"], ["--capture-com2", "file.com2"]):
            with patch.object(sys, "argv", ["main.py", "boot", "--input", "missing"] + args):
                with self.assertRaises(SystemExit) as result, patch("sys.stderr", io.StringIO()):
                    main.main()
                self.assertEqual(result.exception.code, 2)

    def test_capture_is_opt_in_private_and_exclusive(self):
        def fake_boot(nk, cmd, verbose, **options):
            stream = options["capture_com2"]
            if stream is not None:
                stream.write(b"test")
            return {"stop": main.SERVICES}

        with tempfile.TemporaryDirectory() as work, patch("main.open_storage"), \
                patch("main.boot", side_effect=fake_boot) as boot:
            output = Path(work) / "trace.com2"
            command = ["main.py", "services", "--input", __file__, "--storage", "dummy", "-s"]
            with patch.object(sys, "argv", command):
                main.main()
            self.assertIsNone(boot.call_args.kwargs["capture_com2"])
            self.assertIsNone(boot.call_args.kwargs["micom"])
            with patch.object(sys, "argv", command + ["--capture-com2", str(output)]):
                main.main()
                self.assertEqual(output.read_bytes(), b"test")
                self.assertEqual(os.stat(output).st_mode & 0o077, 0)
                with self.assertRaises(SystemExit) as result, patch("sys.stderr", io.StringIO()):
                    main.main()
                self.assertEqual(result.exception.code, 1)
                self.assertEqual(boot.call_count, 2)

    def test_receive_mask_fifo_and_transmit_capture(self):
        cpu = Mock()
        port = Transmitter(cpu)
        port.peer = Micom("ack")
        port.capture = io.BytesIO()

        def read(addr):
            port.access(cpu, uc.UC_MEM_READ, addr, 4, 0, None)
            target, data = cpu.mem_write.call_args.args
            self.assertEqual(target, addr)
            return int.from_bytes(data, "little")

        for byte in frame(1, 1, 0, b""):
            port.access(cpu, uc.UC_MEM_WRITE, TX, 4, byte, None)
        self.assertEqual(port.capture.getvalue(), frame(1, 1, 0, b""))
        self.assertFalse(port.pending)
        self.assertEqual(read(IIR), 1)
        self.assertEqual(read(LSR), 0x61)
        port.access(cpu, uc.UC_MEM_WRITE, IER, 4, 3, None)
        self.assertTrue(port.pending)
        self.assertEqual(read(IIR), 4)
        self.assertEqual(read(IIR), 4)
        self.assertEqual(read(RX), 0xa6)
        self.assertEqual(read(LSR), 0x60)
        self.assertEqual(read(IIR), 2)
        self.assertFalse(port.pending)
        self.assertEqual(read(RX), 0)
        self.assertEqual(port.report()["rx_bytes"], 1)

    def test_transmit_while_reply_is_unread(self):
        cpu = Mock()
        port = Transmitter(cpu)
        port.peer = Micom("ack")
        for value in frame(1, 1, 0, b"") * 2:
            port.access(cpu, uc.UC_MEM_WRITE, TX, 4, value, None)
        for _ in range(2):
            port.access(cpu, uc.UC_MEM_READ, RX, 4, 0, None)
            cpu.mem_write.assert_called_with(RX, bytes((0xa6, 0, 0, 0)))
        self.assertEqual(port.received, 2)

    def test_com4_uses_its_own_registers_and_interrupt(self):
        from desktop import DesktopBoard, GPIC
        from uart import UART3
        cpu = Mock()
        cpu.reg_read.return_value = 1
        board = DesktopBoard(cpu, [], None, None, profile="services")
        self.assertIsNone(board.com4)
        port = board.com4 = Transmitter(cpu, UART3)
        port.access(cpu, uc.UC_MEM_WRITE, 0x10103008, 4, 2, None)
        port.access(cpu, uc.UC_MEM_WRITE, 0x10103004, 4, 42, None)
        board.interrupt(cpu, uc.UC_MEM_READ, GPIC + 0x30, 0)
        self.assertEqual(board.irq, 84)
        board.interrupt(cpu, uc.UC_MEM_WRITE, GPIC + 0x40, 1 << 27)
        board.interrupt(cpu, uc.UC_MEM_READ, GPIC + 0x30, 0)
        self.assertEqual(board.irq, 27)
        cpu.reg_read.return_value = 2
        board.interrupt(cpu, uc.UC_MEM_READ, GPIC + 0x30, 0)
        self.assertEqual(board.irq, 84)
        self.assertTrue(port.pending)
        port.access(cpu, uc.UC_MEM_READ, 0x1010300c, 4, 0, None)
        cpu.mem_write.assert_called_with(0x1010300c, bytes((2, 0, 0, 0)))
        self.assertFalse(port.pending)
        self.assertEqual((port.sent, board.com2.sent), (1, 0))


class SettingsTests(unittest.TestCase):
    def setUp(self):
        from nor import SettingsFlash
        self.cpu = Mock()
        self.flash = SettingsFlash(self.cpu)

    def store(self, address, value, width=2):
        self.flash.access(self.cpu, uc.UC_MEM_WRITE, address, width, value, None)

    def read(self, address):
        self.flash.access(self.cpu, uc.UC_MEM_READ, address, 2, 0, None)
        return int.from_bytes(self.cpu.mem_write.call_args.args[1], "little")

    def unlock(self):
        self.store(0x1fc00aaa, 0xaa)
        self.store(0x1fc00554, 0x55)

    def program(self, address, word):
        self.unlock()
        self.store(0x1fc00aaa, 0xa0)
        self.store(address, word)

    def test_reset_program_and_erase_are_session_local(self):
        first, second = 0x1fff0000, 0x1fff8000
        self.assertEqual(self.read(first), 0xffff)
        self.program(first, 0x0030)
        self.program(first, 0xff10)
        self.program(second, 0x1234)
        self.store(0x1fc00000, 0xf0)
        self.assertEqual(self.read(first), 0x10)
        self.unlock()
        self.store(0x1fc00aaa, 0x80)
        self.unlock()
        self.store(first, 0x30)
        self.assertEqual(self.read(first), 0xffff)
        self.assertEqual(self.read(second), 0x1234)
        self.assertEqual(self.flash.report(), {"erases": 1, "programmed_words": 3, "persistent": False})
        self.setUp()
        self.assertEqual(self.read(second), 0xffff)

    def test_wrong_width_missing_sequence_and_invalid_read(self):
        with self.assertRaisesRegex(ValueError, "halfword"):
            self.store(0x1fc00000, 0xf0, 4)
        with self.assertRaisesRegex(ValueError, "unsupported"):
            self.store(0x1fff0000, 0x30)
        with self.assertRaisesRegex(ValueError, "unexpected"):
            self.read(0x1fc00000)
        self.unlock()
        self.store(0x1fc00000, 0xf0)
        with self.assertRaisesRegex(ValueError, "unsupported"):
            self.store(0x1fc00aaa, 0xa0)


class HomeTests(unittest.TestCase):
    def setUp(self):
        self.cpu = Mock()
        self.pixels = bytes(800 * 480 * 2)
        self.board = DesktopBoard(self.cpu, [], None, None, profile="services")
        self.board.enable_micom(self.cpu, "boot")
        self.board.ticks = STARTUP_TICKS - 1
        self.board.applications = {"UpgradeManager.exe": {"rtc_ticks": 1},
                                   "MicomManager.exe": {"rtc_ticks": 2},
                                   "AppMain.exe": {"rtc_ticks": 3}}
        self.board.com2.sent = self.board.com2.acknowledged = self.board.com2.received = 1
        self.enter_patch("desktop.desktop_pixels", return_value=self.pixels)
        self.enter_patch("desktop.HOME_DIGEST", hashlib.sha256(self.pixels[116 * 1600:398 * 1600]).hexdigest())

    def enter_patch(self, *args, **kwargs):
        change = patch(*args, **kwargs)
        self.addCleanup(change.stop)
        return change.start()

    def test_synthetic_mode_and_sites_require_verified_manager(self):
        board = self.board
        self.cpu.mem_write.assert_any_call(0x1010000c, bytes((1, 0, 0, 0)))
        self.assertIsNone(board.com2.peer)
        board.applications.clear()
        self.cpu.reg_read.return_value = 0x1344
        self.cpu.mem_read.return_value = bytes(128)
        pc, ret = 0x53f44, 0x24c28
        digest = hashlib.sha256(bytes(128)).hexdigest()
        board.application(self.cpu, pc, 4, None)
        self.assertIsNone(board.com2.peer)
        with patch.dict(SITES, {ret: ("appmain_return", digest)}):
            board.manager_site(self.cpu, ret, 4, None)
            self.assertFalse(board.checkpoints)
            with patch.dict(APPLICATIONS, {pc: ("MicomManager.exe", digest)}):
                board.application(self.cpu, pc, 4, None)
            self.assertIs(board.com2.peer, board.micom)
            self.cpu.mem_read.return_value = bytes(127) + b"x"
            board.manager_site(self.cpu, ret, 4, None)
            self.assertFalse(board.checkpoints)
            self.cpu.mem_read.return_value = bytes(128)
            self.cpu.reg_read.side_effect = [0x1c28, 1]
            board.manager_site(self.cpu, ret, 4, None)
            board.manager_site(self.cpu, ret, 4, None)
            self.assertEqual(board.report()["micom"]["checkpoints"]["appmain_return"],
                             {"pc": "0x24c28", "rtc_ticks": STARTUP_TICKS - 1, "result": 1})

    def test_matching_tiles_require_ordered_entries_and_both_uart_directions(self):
        board = self.board
        board.checkpoints["appmain_return"] = {"result": 1}
        for name in list(board.applications):
            with self.subTest(missing=name):
                event = board.applications.pop(name)
                board.refresh(self.cpu)
                self.assertFalse(board.stop)
                board.applications[name] = event
        for name in ("MicomManager.exe", "AppMain.exe"):
            event = board.applications[name]
            with patch.dict(event, {"rtc_ticks": event["rtc_ticks"] - 1}):
                board.refresh(self.cpu)
                self.assertFalse(board.stop)
        for counter in ("sent", "acknowledged", "received"):
            with patch.object(board.com2, counter, 0):
                board.refresh(self.cpu)
                self.assertFalse(board.stop)
        self.cpu.emu_stop.assert_not_called()
        board.refresh(self.cpu)
        self.assertEqual(board.stop, [HOME])
        self.assertEqual(board.report()["micom"]["home_ticks"], board.ticks)
        self.cpu.emu_stop.assert_called_once()

    def test_wrong_tile_missing_display_and_deadline(self):
        wrong = bytearray(self.pixels)
        wrong[0] = 1
        self.assertTrue(has_home(wrong))
        wrong[300 * 1600] = 1
        self.assertFalse(has_home(wrong))
        with patch("desktop.desktop_pixels", side_effect=[None, wrong, wrong]):
            for _ in range(2):
                self.board.refresh(self.cpu)
                self.assertFalse(self.board.stop)
                self.cpu.emu_stop.assert_not_called()
            self.board.ticks = STARTUP_TICKS
            self.board.refresh(self.cpu)
        self.assertEqual(self.board.stop, ["LG home screen startup limit"])
        self.assertIsNone(self.board.frame)
        self.cpu.emu_stop.assert_called_once()

    def test_window_keeps_running_after_home_until_close(self):
        self.board.view = Mock(side_effect=[True, False])
        self.board.refresh(self.cpu)
        self.assertFalse(self.board.stop)
        self.cpu.emu_stop.assert_not_called()
        self.board.ticks += 100
        self.board.refresh(self.cpu)
        self.assertEqual(self.board.stop, [HOME])
        self.cpu.emu_stop.assert_called_once()

    def test_status_read_counter_in_report(self):
        board = self.board
        board.enable_micom(self.cpu, "boot")
        for value in frame(9, 5, 1, bytes((144, 0, 0, 0))) * 3:
            self.assertEqual(board.micom.send(value), b"")
        self.assertEqual(board.report()["micom"]["io_status_reads"], 3)
        self.assertEqual(board.report()["micom"]["replies"], 0)

    def test_periodic_profile_requires_verified_handler_and_lg_screen(self):
        board = self.board
        board.enable_micom(self.cpu, "boot-poll")
        self.assertIsNotNone(board.com4)
        self.assertIsNotNone(board.nor)
        board.com2.peer = board.micom
        pc = 0x22eb8
        self.cpu.reg_read.return_value = 0x1eb8
        digest = hashlib.sha256(bytes(128)).hexdigest()
        with patch.dict(SITES, {pc: ("boot_status", digest)}):
            self.cpu.mem_read.return_value = bytes(127) + b"x"
            board.manager_site(self.cpu, pc, 4, None)
            self.assertFalse(board.micom.status_seen)
            self.cpu.mem_read.return_value = bytes(128)
            board.manager_site(self.cpu, pc, 4, None)
        self.assertTrue(board.micom.status_seen)
        self.assertEqual(board.report()["micom"]["periodic_acks"], 0)
        app = board.applications.pop("AppMain.exe")
        board.refresh(self.cpu)
        self.assertFalse(board.stop)
        board.applications["AppMain.exe"] = app
        board.refresh(self.cpu)
        self.assertEqual(board.stop, [HOME])

    def test_periodic_profile_cli_still_requires_home(self):
        command = ["main.py", "services", "--input", __file__, "--storage", "dummy",
                   "--micom", "boot-poll", "--window", "-s"]
        with patch("main.open_storage"), patch("main.boot") as boot, patch("main.Window"), \
                patch.object(sys, "argv", command), patch("sys.stderr", io.StringIO()):
            boot.return_value = {"stop": main.SERVICES}
            with self.assertRaises(SystemExit) as result:
                main.main()
            self.assertEqual(result.exception.code, 1)
            boot.return_value = {"stop": HOME}
            main.main()
            self.assertEqual(boot.call_args.kwargs["micom"], "boot-poll")
            self.assertIsNone(boot.call_args.kwargs["capture_com2"])

    def test_early_close_is_failure(self):
        self.board.view = Mock(return_value=False)
        self.board.applications.clear()
        self.board.refresh(self.cpu)
        self.assertEqual(self.board.stop, ["closed before LG home screen"])
        self.cpu.emu_stop.assert_called_once()

    def test_cli_services_alone_cannot_pass_as_home(self):
        command = ["main.py", "services", "--input", __file__, "--storage", "dummy", "-s"]
        with patch("main.open_storage"), patch("main.boot") as boot, patch("sys.stderr", io.StringIO()):
            with patch.object(sys, "argv", command + ["--micom", "boot"]):
                boot.return_value = {"stop": main.SERVICES}
                with self.assertRaises(SystemExit) as result:
                    main.main()
                self.assertEqual(result.exception.code, 1)
                boot.return_value = {"stop": HOME}
                main.main()
            for options in (["--window"], ["--micom", "ack", "--window"],
                            ["--micom", "boot", "--output", "file", "--window"]):
                with patch.object(sys, "argv", command + options), self.assertRaises(SystemExit) as result:
                    main.main()
                self.assertEqual(result.exception.code, 2)

    def test_usb_attach_requires_verified_status_and_preserves_pending_irqs(self):
        from types import SimpleNamespace
        disk = SimpleNamespace(sectors=11)
        board = DesktopBoard(self.cpu, [], disk, None, profile="services")
        board.enable_micom(self.cpu, "boot")
        self.cpu.reg_read.return_value = 0x1eb8
        pc = 0x22eb8
        digest = hashlib.sha256(bytes(128)).hexdigest()
        with patch.dict(SITES, {pc: ("boot_status", digest)}):
            self.cpu.mem_read.return_value = bytes(128)
            board.manager_site(self.cpu, pc, 4, None)
            self.assertIsNone(board.usb.stick)
            board.com2.peer = board.micom
            self.cpu.mem_read.return_value = bytes(127) + b"x"
            board.manager_site(self.cpu, pc, 4, None)
            self.assertIsNone(board.usb.stick)
            self.assertEqual(board.usb.port, 0)
            self.cpu.mem_read.return_value = bytes(128)
            board.usb.pending = 1
            board.manager_site(self.cpu, pc, 4, None)
            self.assertEqual(board.usb.pending, 5)
            self.assertEqual(board.usb.port, 0x1003)
            self.assertIs(board.usb.stick.disk, disk)
            self.assertTrue(board.report()["usb"]["read_only"])
            board.usb.pending = 0
            board.manager_site(self.cpu, pc, 4, None)
            self.assertEqual(board.usb.pending, 0)
            with self.assertRaisesRegex(ValueError, "occupied"):
                board.usb.attach(disk)
        desktop = DesktopBoard(self.cpu, [], disk, None)
        self.assertIs(desktop.usb.stick.disk, disk)

    def test_environment_selects_the_profile_for_make(self):
        command = ["main.py", "services", "--input", __file__, "--storage", "dummy", "-s"]
        with patch("main.open_storage"), patch("main.boot", return_value={"stop": HOME}) as boot, \
                patch("main.Window") as window, patch("sys.stderr", io.StringIO()) as errors, \
                patch.object(sys, "argv", command):
            with patch.dict(os.environ, {"MEDIANAV_LAB_MICOM": "boot", "MEDIANAV_LAB_WINDOW": "1",
                                         "MEDIANAV_LAB_CAPTURE_COM2": "unused.com2"}):
                main.main()
            self.assertEqual(boot.call_args.kwargs["micom"], "boot")
            self.assertIs(boot.call_args.kwargs["view"], window.return_value)
            self.assertIsNone(boot.call_args.kwargs["capture_com2"])
            for values in ({"MEDIANAV_LAB_WINDOW": "1"}, {"MEDIANAV_LAB_MICOM": "ack", "MEDIANAV_LAB_WINDOW": "1"}):
                with patch.dict(os.environ, values), self.assertRaises(SystemExit) as result:
                    main.main()
                self.assertEqual(result.exception.code, 2)
            self.assertIn("--window requires services --micom boot", errors.getvalue())
            boot.return_value = {"stop": main.SERVICES}
            with patch.dict(os.environ, {"MEDIANAV_LAB_MICOM": "", "MEDIANAV_LAB_WINDOW": "0"}):
                main.main()
            self.assertIsNone(boot.call_args.kwargs["micom"])
            self.assertIsNone(boot.call_args.kwargs["view"])

    def test_bad_profile_cannot_create_a_capture_or_start_the_guest(self):
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "trace.com2"
            command = ["main.py", "services", "--input", __file__, "--storage", "dummy",
                       "--capture-com2", str(output), "-s"]
            with patch.dict(os.environ, {"MEDIANAV_LAB_MICOM": "booot"}), \
                    patch.object(sys, "argv", command), patch("main.open_storage"), \
                    patch("main.boot", return_value={"stop": main.SERVICES}) as boot, \
                    patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit) as result:
                main.main()
            self.assertEqual(result.exception.code, 2)
            boot.assert_not_called()
            self.assertFalse(output.exists())

    def test_explicit_options_can_disable_environment_defaults(self):
        command = ["main.py", "services", "--input", __file__, "--storage", "dummy", "-s",
                   "--no-window", "--micom", "off"]
        with patch.dict(os.environ, {"MEDIANAV_LAB_MICOM": "boot", "MEDIANAV_LAB_WINDOW": "1"}), \
                patch.object(sys, "argv", command), patch("main.open_storage"), \
                patch("main.boot", return_value={"stop": main.SERVICES}) as boot:
            main.main()
        self.assertIsNone(boot.call_args.kwargs["micom"])
        self.assertIsNone(boot.call_args.kwargs["view"])

    def test_cli_window_forwards_the_view_and_closes_it(self):
        command = ["main.py", "services", "--input", __file__, "--storage", "dummy",
                   "--micom", "boot", "--window", "-s"]
        with patch("main.open_storage"), patch("main.boot", return_value={"stop": HOME}) as boot, \
                patch("main.Window") as window, patch.object(sys, "argv", command):
            main.main()
            window.assert_called_once_with(None)
            self.assertIs(boot.call_args.kwargs["view"], window.return_value)
            self.assertEqual(boot.call_args.kwargs["micom"], "boot")
            self.assertIsNone(boot.call_args.kwargs["capture_com2"])
            window.return_value.close.assert_called_once_with()
