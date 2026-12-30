"""Synthetic, firmware-free tests of the internal MMC image, transfers and bounds."""

import struct
import sys
import tempfile
import unittest
from pathlib import Path

import unicorn as uc
from unicorn.mips_const import UC_MIPS_REG_S1, UC_MIPS_REG_S2

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mmc import COMMAND_READY, DATA_DONE, INTEN, INTSTAT, MMC, RX, SD, TX, TIMEOUT
from storage import CAPACITY, SECTOR, build_storage, open_storage, partitions
from usb import read32, write32


def check_unreserved(test, path):
    """The kernel must not account the full size of a private file mapping."""
    try:
        if Path("/proc/sys/vm/overcommit_memory").read_text().strip() == "2":
            test.skipTest("the kernel ignores the flag with strict overcommit")
        areas = Path("/proc/self/smaps").read_text().split("VmFlags:")
    except OSError as exc:
        test.skipTest(f"cannot inspect memory mappings: {exc}")
    flags = next((after.splitlines()[0] for before, after in zip(areas, areas[1:])
                  if str(path.resolve()) in before), None)
    test.assertIsNotNone(flags, "private mapping absent from smaps")
    test.assertIn("nr", flags.split())
    test.assertNotIn("ac", flags.split())


class StorageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.output = cls.root / "disk.img"
        tree = cls.root / "upgrade"
        (tree / "Storage Card4" / "NNG").mkdir(parents=True)
        (tree / "Storage Card4" / "NNG" / "Long Name.dat").write_bytes(b"fixture")
        (tree / "Storage Card" / "System").mkdir(parents=True)
        (tree / "Storage Card" / "System" / "app.dat").write_bytes(b"app")
        cls.result = build_storage(tree, cls.output)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        manager = open_storage(self.output)
        self.image = manager.__enter__()
        self.addCleanup(manager.__exit__, None, None, None)
        self.card = MMC(self.image)
        self.cpu = uc.Uc(uc.UC_ARCH_MIPS, uc.UC_MODE_MIPS32)
        for start, size in ((0, 0x8000), (SD, 4096), (0x14002000, 8192)):
            self.cpu.mem_map(start, size)
        write32(self.cpu, INTEN, 0x300)

    def test_partition_contents(self):
        from pyfatfs.PyFatFS import PyFatFS
        self.assertEqual(self.result["bytes"], CAPACITY)
        self.assertEqual(list(self.result["files"].values()), [1, 0, 0, 1])
        for number, (start, end) in enumerate(partitions(self.image), 1):
            with PyFatFS(str(self.output), offset=start * SECTOR, read_only=True) as fat:
                if number == 4:
                    self.assertEqual(fat.readbytes("/NNG/Long Name.dat"), b"fixture")
                elif number == 1:
                    self.assertEqual(fat.readbytes("/System/app.dat"), b"app")
                else:
                    self.assertEqual(fat.listdir("/"), [])

    def test_invalid_images_and_output_protection(self):
        with self.assertRaises(ValueError):
            build_storage(self.root / "upgrade", self.output)
        with self.assertRaises(ValueError):
            build_storage(self.root / "upgrade", self.root / "upgrade" / "Storage Card" / "test.img")
        self.image[470:474] = self.image[454:458]  # overlapping first and second partitions
        with self.assertRaisesRegex(ValueError, "partition 2"):
            partitions(self.image)
        path = self.root / "short.img"
        path.write_bytes(b"bad")
        with self.assertRaises(ValueError), open_storage(path):
            pass

    def test_no_follow_or_partial_output(self):
        tree = self.root / "linked"
        folder = tree / "Storage Card"
        folder.mkdir(parents=True)
        (folder / "link").symlink_to(self.output)
        output = self.root / "partial.img"
        with self.assertRaisesRegex(ValueError, "unsupported storage entry"):
            build_storage(tree, output)
        self.assertFalse(output.exists())

    def test_file_one_sector_beyond_volume_is_rejected(self):
        # The FAT has space for more entries than the partition has clusters.
        start, end = self.card.bounds[1]
        boot = self.image[start * SECTOR:(start + 1) * SECTOR]
        cluster, reserved, fats = struct.unpack_from("<BHB", boot, 13)
        length, = struct.unpack_from("<I", boot, 36)
        available = ((end - start - reserved - fats * length) // cluster - 1) * cluster
        folder = self.root / "overflow" / "Storage Card2"
        folder.mkdir(parents=True)
        with (folder / "test.bin").open("wb") as stream:
            stream.truncate((available + 1) * SECTOR)
        output = self.root / "overflow.img"
        with self.assertRaisesRegex(ValueError, "Storage Card2"):
            build_storage(folder.parent, output)
        self.assertFalse(output.exists())

    def issue(self, op, start=0, count=1):
        write32(self.cpu, SD + 0x24, start)
        write32(self.cpu, SD + 0x14, (count - 1) << 16 | 511)
        self.card.access(self.cpu, SD + 0x20, True, (op << 8) | 0x21)

    def descriptor(self, channel, address, memory, size, link=0):
        src, dst = (SD + 4, memory) if channel == RX else (memory, SD)
        self.cpu.mem_write(address, struct.pack("<8I", 0x80000000, size, src, 0, dst, 0, 0, link >> 5))
        write32(self.cpu, channel, 9)
        write32(self.cpu, channel + 4, address)

    def test_commands_and_dma_chaining(self):
        self.issue(5)
        self.assertEqual(self.card.status, TIMEOUT)
        self.issue(1)
        self.assertEqual(read32(self.cpu, SD + 0x34), 0xc0ff8000)
        write32(self.cpu, SD + 8, 0x10000)
        self.assertEqual(self.card.interrupt(self.cpu, 1 << 25), 89)
        self.issue(18, 0, 2)
        self.descriptor(RX, 0x1040, 0x4000, 16384)
        self.descriptor(RX, 0x1000, 0x2000, 512, 0x1040)
        self.cpu.mem_write(0x4200, b"preserve")
        self.assertEqual(self.card.interrupt(self.cpu, 1 << 11), 75)
        self.assertEqual(self.cpu.mem_read(0x2000, 512), self.image[:512])
        self.assertEqual(read32(self.cpu, INTSTAT), 512)
        self.card.transfer(self.cpu)
        self.assertEqual(self.card.sectors_read, 1)
        self.card.access(self.cpu, RX + 0x10, True, 0)
        self.card.transfer(self.cpu)
        self.assertEqual(self.card.sectors_read, 2)
        self.assertIsNone(self.card.pending)
        self.assertEqual(self.cpu.mem_read(0x4200, 8), b"preserve")
        self.assertEqual(read32(self.cpu, 0x1040), 0)

    def test_dma_does_not_acknowledge_command_ready(self):
        for clear_first in (True, False):
            with self.subTest(clear_first=clear_first):
                self.issue(17)
                self.descriptor(RX, 0x1000, 0x2000, SECTOR)
                if clear_first:
                    self.card.access(self.cpu, SD + 0x18, True, COMMAND_READY)
                self.card.transfer(self.cpu)
                expected = DATA_DONE if clear_first else COMMAND_READY | DATA_DONE
                self.assertEqual(self.card.status, expected)
                self.card.access(self.cpu, SD + 0x18, True, DATA_DONE)
                self.assertEqual(self.card.status, expected & COMMAND_READY)
                self.card.access(self.cpu, SD + 0x18, True, COMMAND_READY)
                self.assertEqual(self.card.status, 0)
                self.card.access(self.cpu, RX + 0x10, True, 0)
                self.card.access(self.cpu, RX, True, 0)

    def test_write_is_session_only(self):
        start = self.card.bounds[1][0] + 123
        old = self.image[start * SECTOR:(start + 1) * SECTOR]
        replacement = bytes([0x56]) * SECTOR
        self.assertNotEqual(old, replacement)
        self.cpu.mem_write(0x2000, replacement)
        self.descriptor(TX, 0x1000, 0x2000, SECTOR)
        self.issue(24, start)
        self.card.transfer(self.cpu)
        self.card.access(self.cpu, TX, True, 8)
        self.card.access(self.cpu, TX + 0x10, True, 0)
        self.descriptor(RX, 0x1000, 0x4000, SECTOR)
        self.issue(17, start)
        self.card.transfer(self.cpu)
        self.assertEqual(self.cpu.mem_read(0x4000, SECTOR), replacement)
        self.assertEqual(self.card.report(), {"sectors_read": 1, "sectors_written": 1,
                                             "partitions_read": [2], "persistent": False})
        with open_storage(self.output) as fresh:
            self.assertEqual(fresh[start * SECTOR:(start + 1) * SECTOR], old)

    def test_channels_keep_separate_lists(self):
        ring = ((0x1000, 0x2000, 0x1040), (0x1040, 0x3000, 0x1000))
        for address, memory, link in ring:
            self.descriptor(RX, address, memory, SECTOR, link)
        write32(self.cpu, RX + 4, 0x1000)
        self.issue(17)
        self.card.transfer(self.cpu)
        self.card.access(self.cpu, RX + 0x10, True, 0)
        # A write must not follow the read list, although RX is still enabled.
        self.cpu.mem_write(0x4000, b"W" * SECTOR)
        self.descriptor(TX, 0x1100, 0x4000, SECTOR)
        self.issue(24, 3000)
        self.card.transfer(self.cpu)
        self.assertEqual(self.image[3000 * SECTOR:3001 * SECTOR], b"W" * SECTOR)
        self.card.access(self.cpu, TX, True, 8)
        self.issue(17)
        self.card.transfer(self.cpu)
        self.assertEqual(self.cpu.mem_read(0x3000, SECTOR), self.image[:SECTOR])

    def test_new_list_after_stop_command(self):
        self.descriptor(RX, 0x1040, 0x3000, SECTOR)
        self.descriptor(RX, 0x1000, 0x2000, SECTOR, 0x1040)
        self.issue(18, 0, 2)
        self.card.transfer(self.cpu)
        self.card.access(self.cpu, RX + 0x10, True, 0)
        self.issue(12)
        self.card.access(self.cpu, RX + 4, True, 0x1200)
        self.descriptor(RX, 0x1200, 0x5000, SECTOR)
        self.issue(17)
        self.card.transfer(self.cpu)
        self.assertEqual(self.cpu.mem_read(0x5000, SECTOR), self.image[:SECTOR])
        self.assertEqual(self.cpu.mem_read(0x3000, SECTOR), bytes(SECTOR))

    def test_dma_replaces_translated_code(self):
        def returns(value):
            return struct.pack("<3I", 0x24020000 | value, 0x03e00008, 0)  # li v0, value / jr ra

        self.image[SECTOR:2 * SECTOR] = returns(2).ljust(SECTOR, b"\0")
        self.cpu.mem_write(0x4000, returns(1))
        self.descriptor(RX, 0x1000, 0x4000, SECTOR)
        self.issue(17, 1)
        self.cpu.hook_add(uc.UC_HOOK_MEM_WRITE, lambda cpu, *_: self.card.transfer(cpu),
                          begin=SD + 0x3c, end=SD + 0x3f)
        # Call the routine, load its replacement by DMA and call it again.
        code = struct.pack("<11I", 0x3c108000, 0x36104000, 0x0200f809, 0, 0x00408821,
                           0x3c08b060, 0xad00003c, 0x0200f809, 0, 0x00409021, 0)
        self.cpu.mem_write(0x6000, code)
        self.cpu.emu_start(0x80006000, 0x80006000 + len(code), count=100)
        self.assertEqual(self.card.sectors_read, 1)
        self.assertEqual([self.cpu.reg_read(r) for r in (UC_MIPS_REG_S1, UC_MIPS_REG_S2)], [1, 2])

    def test_free_cluster_count(self):
        for (start, _), used in zip(self.card.bounds, (3, 1, 1, 3)):
            boot, info, spare = (self.image[(start + n) * SECTOR:(start + n + 1) * SECTOR] for n in (0, 1, 7))
            cluster, reserved, fats = struct.unpack_from("<BHB", boot, 13)
            total, length = struct.unpack_from("<II", boot, 32)
            free, = struct.unpack_from("<I", info, 488)
            self.assertEqual(free, (total - reserved - fats * length) // cluster - used)
            self.assertEqual(info, spare)

    def test_partition_boot_records(self):
        for start, _ in self.card.bounds:
            boot = self.image[start * SECTOR:(start + 1) * SECTOR]
            info, backup = struct.unpack_from("<HH", boot, 48)
            self.assertEqual(struct.unpack_from("<I", boot, 28)[0], start)
            self.assertEqual(boot, self.image[(start + backup) * SECTOR:(start + backup + 1) * SECTOR])
            hint, = struct.unpack_from("<I", self.image, (start + info) * SECTOR + 492)
            reserved, = struct.unpack_from("<H", boot, 14)
            self.assertGreaterEqual(hint, 2)
            self.assertEqual(struct.unpack_from("<I", self.image, (start + reserved) * SECTOR + hint * 4)[0], 0)

    def test_mapping_without_memory_reservation(self):
        check_unreserved(self, self.output)

    def test_transfer_bounds(self):
        with self.assertRaisesRegex(ValueError, "block range"):
            self.issue(18, CAPACITY // SECTOR - 1, 2)
        self.issue(17)
        self.descriptor(RX, 0x1000, SD, SECTOR)
        with self.assertRaisesRegex(ValueError, "DMA transfer"):
            self.card.transfer(self.cpu)
        write32(self.cpu, RX + 4, 0x1008)
        with self.assertRaisesRegex(ValueError, "DMA descriptor"):
            self.card.transfer(self.cpu)
