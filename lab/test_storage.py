"""Synthetic, firmware-free tests of the internal MMC image, transfers and bounds."""

import struct
import sys
import tempfile
import unittest
from pathlib import Path

import unicorn as uc

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mmc import INTEN, INTSTAT, MMC, RX, SD, TX, TIMEOUT
from storage import CAPACITY, SECTOR, build_storage, open_storage, partitions
from usb import read32, write32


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
