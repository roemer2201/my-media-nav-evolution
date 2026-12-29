"""SD0 high-capacity MMC and descriptor DMA subset used by the 9.1.3 CE drivers."""

import struct

from storage import SECTOR, partitions
from usb import dma_write, read32, write32

SD = 0x10600000
TX, RX = 0x14002800, 0x14002900
INTSTAT, INTEN = 0x14003004, 0x1400300c
COMMAND_READY, TIMEOUT, DATA_DONE = 0x10000, 0x20000, 0x40000
# Synthetic identity and high-capacity CSD. The sector count is in EXT_CSD.
CID = bytes.fromhex("034c424c414230311001234567018900")
CSD = bytes.fromhex("d00e00325b590003ffff7f800a400000")


class MMC:
    """Serve a private disk through the guest's MMC and FAT drivers."""

    def __init__(self, image):
        self.bounds = partitions(image)
        self.image = image
        self.ext = bytearray(SECTOR)
        self.ext[192] = 6  # EXT_CSD_REV
        self.ext[196] = 3  # CARD_TYPE
        struct.pack_into("<I", self.ext, 212, len(image) // SECTOR)
        self.status = self.command = 0
        self.descriptors = {}  # next list entry of each running channel
        self.sectors_read = self.sectors_written = 0
        self.volumes_read = set()
        self.pending = None

    def request(self, cpu, command):
        self.command = command & ~1  # GO has been consumed
        op = command >> 8 & 63
        arg = read32(cpu, SD + 0x24)
        self.status = COMMAND_READY
        response = 0x900  # ready, transfer state
        if op == 0:
            self.pending = None
        elif op == 1:  # MMC operating conditions, sector addressing
            response = 0xc0ff8000
        elif op in (2, 9):
            # RESP3..0 contain the 120 significant bits without the wire CRC.
            raw = b"\x3f" + (CID if op == 2 else CSD)[:-1]
            for i, word in enumerate(struct.unpack(">4I", raw)):
                write32(cpu, SD + 0x28 + i * 4, word)
            return
        elif op == 6 and arg >> 24 == 3 and arg >> 16 & 255 in (34, 183, 185):
            self.ext[arg >> 16 & 255] = arg >> 8 & 255
        elif op == 8 and command & 0x20 and not arg:
            self.pending = (RX, self.ext, 0, SECTOR)
        elif op in (17, 18, 24, 25):
            size = read32(cpu, SD + 0x14)
            count = ((size >> 16) & 511) + 1
            if (size & 2047 != SECTOR - 1 or (op in (17, 24) and count != 1)
                    or arg + count > len(self.image) // SECTOR):
                raise ValueError("invalid MMC block range")
            channel = RX if op in (17, 18) else TX
            self.pending = (channel, self.image, arg * SECTOR, count * SECTOR)
        elif op == 12:
            self.pending = None
        elif op not in (3, 7, 13, 16, 23):
            # SDIO and SD interface probes time out on an MMC device.
            self.status = TIMEOUT
        write32(cpu, SD + 0x30, op)
        write32(cpu, SD + 0x34, response)

    def access(self, cpu, addr, write, value):
        if write:
            if addr == SD + 0x20 and value & 1:
                self.request(cpu, value)
            elif addr == SD + 0x18:
                self.status &= ~value
            elif addr in (RX + 4, TX + 4) or addr in (RX, TX) and not value & 1:
                # Loading the pointer or stopping the channel starts a new list.
                self.descriptors.pop(addr & ~4, None)
            elif addr in (RX + 0x10, TX + 0x10):
                flag = 512 if addr == RX + 0x10 else 256
                write32(cpu, INTSTAT, read32(cpu, INTSTAT) & ~flag)
        elif addr == SD + 0x18:
            write32(cpu, addr, self.status)
        elif addr == SD + 0x20:
            write32(cpu, addr, self.command)
        elif addr in (TX + 0x14, RX + 0x14):
            write32(cpu, addr, 0 if read32(cpu, addr - 0x14) & 1 else 1)

    def transfer(self, cpu):
        """Complete one DMA buffer. The last buffer can be partly filled."""
        channel, source, offset, left = self.pending
        flag = 512 if channel == RX else 256
        if (not read32(cpu, channel) & 1 or not read32(cpu, INTEN) & flag
                or read32(cpu, INTSTAT) & flag):
            return
        desc = self.descriptors.get(channel) or read32(cpu, channel + 4)
        if not desc or desc & 31 or desc > 0x10000000 - 32:
            raise ValueError("invalid MMC DMA descriptor")
        cmd, size, src, _, dst, _, _, link = struct.unpack("<8I", cpu.mem_read(desc, 32))
        if not cmd & 0x80000000:
            return
        port, memory = (src, dst) if channel == RX else (dst, src)
        length = min(left, size & 0x3fffff)
        if (port != (SD + 4 if channel == RX else SD) or size >> 24
                or not length or length % SECTOR or not 0 < memory <= 0x10000000 - length):
            raise ValueError("invalid MMC DMA transfer")
        if channel == RX:
            dma_write(cpu, memory, bytes(source[offset:offset + length]))
            if source is self.image:
                self.sectors_read += length // SECTOR
                for index, (start, end) in enumerate(self.bounds, 1):
                    if start * SECTOR < offset + length and offset < end * SECTOR:
                        self.volumes_read.add(index)
        else:
            source[offset:offset + length] = cpu.mem_read(memory, length)
            self.sectors_written += length // SECTOR
        write32(cpu, desc, cmd & 0x7fffffff)
        write32(cpu, desc + 24, 1)
        write32(cpu, channel + 0x10, 1)
        write32(cpu, INTSTAT, read32(cpu, INTSTAT) | flag)
        self.descriptors[channel] = (link & 0x7ffffff) << 5
        if left > length:
            self.pending = (channel, source, offset + length, left - length)
        else:
            self.status |= DATA_DONE
            self.pending = None

    def interrupt(self, cpu, enabled):
        if self.pending:
            self.transfer(cpu)
        if enabled & (1 << 11) and read32(cpu, INTSTAT) & read32(cpu, INTEN) & 0x300:
            return 75
        if enabled & (1 << 25) and self.status & read32(cpu, SD + 8):
            return 89
        return 84  # RTC

    def report(self):
        return {"sectors_read": self.sectors_read, "sectors_written": self.sectors_written,
                "partitions_read": sorted(self.volumes_read), "persistent": False}
