"""A high-speed USB mass storage device for the CE USBware driver."""

import struct

from hub import Hub
from media import SECTOR

EHCI = 0x14020000
DEVICE = bytes.fromhex("12 01 00 02 00 00 00 40 fe ca 13 09 00 01 01 02 03 01")
CONFIG = bytes.fromhex(
    "09 02 20 00 01 01 00 80 32"  # one bus-powered configuration
    "09 04 00 00 02 08 06 50 00"  # transparent SCSI, bulk-only transport
    "07 05 81 02 00 02 00"         # endpoint 1 IN
    "07 05 02 02 00 02 00")        # endpoint 2 OUT


class Stick:
    def __init__(self, disk, serial="09130001"):
        self.disk = disk
        self.serial = serial
        self.writable = getattr(disk, "writable", False) is True
        self.sectors_read = 0
        self.write_commands = self.writes_completed = self.sectors_written = 0
        self.reset()

    def report(self):
        info = {"configured": self.configured, "sectors_read": self.sectors_read,
                "sectors": self.disk.sectors, "read_only": not self.writable,
                "write_commands": self.write_commands, "writes_completed": self.writes_completed,
                "sectors_written": self.sectors_written}
        audit = getattr(self.disk, "write_audit", None)
        if audit is not None:
            info["write_regions"] = audit.report()
        return info

    def reset(self):
        self.configured = False
        self.sense = (0, 0)
        self.control = b""
        self.reset_bulk()

    def reset_bulk(self):
        self.data = self.status = b""
        self.write_start = None
        self.pending = bytearray()
        self.out_remaining = self.fill = 0

    def setup(self, packet):
        if len(packet) != 8:
            raise ValueError("invalid USB setup packet length")
        kind, request, value, index, length = struct.unpack("<BBHHH", packet)
        response = b""
        if kind == 0x80 and request == 6:
            strings = ("", "Media Nav Lab", "Virtual USB", self.serial)
            if value == 0x100:
                response = DEVICE
            elif value == 0x200:
                response = CONFIG
            elif value == 0x3ee:  # no Microsoft OS string descriptor
                response = b""
            elif value == 0x300:
                response = bytes.fromhex("04 03 09 04")
            elif 0x300 < value < 0x300 + len(strings):
                name = strings[value - 0x300].encode("utf-16le")
                response = bytes((len(name) + 2, 3)) + name
            else:
                raise ValueError(f"unsupported descriptor {value:#x}")
        elif kind == 0 and request == 9:
            self.configured = value == 1
        elif kind == 0xa1 and request == 0xfe:
            response = b"\0"  # max LUN
        elif kind == 0x21 and request == 0xff:
            self.reset_bulk()
        elif request == 0:
            response = bytes(2)
        elif request not in (1, 5):
            raise ValueError(f"unsupported USB request {kind:#x}/{request:#x}")
        self.control = response[:length]

    def command(self, packet):
        if len(packet) != 31:
            raise ValueError("invalid bulk-only command length")
        signature, tag, length, flags, lun, size, cdb = struct.unpack("<4sIIBBB16s", packet)
        if signature != b"USBC" or lun or not 1 <= size <= 16 or self.status:
            raise ValueError("invalid bulk-only command")
        op = cdb[0]
        result = b""
        error = None
        if op == 0x12:  # INQUIRY
            result = (bytes((0, 0x80, 4, 2, 31, 0, 0, 0)) +
                      b"MEDIANAVVirtual Disk    0913")[:cdb[4]]
        elif op == 0x25:
            result = struct.pack(">II", self.disk.sectors - 1, SECTOR)
        elif op == 0x23:
            result = struct.pack(">III", 8, self.disk.sectors, 0x02000000 | SECTOR)
        elif op == 0x03:
            key, asc = self.sense
            result = bytes((0x70, 0, key, 0, 0, 0, 0, 10, 0, 0, 0, 0, asc, 0, 0, 0, 0, 0))[:cdb[4]]
            self.sense = (0, 0)
        elif op in (0x1a, 0x5a):  # MODE SENSE
            wp = 0 if self.writable else 0x80
            result = bytes((3, 0, wp, 0)) if op == 0x1a else bytes((0, 6, 0, wp, 0, 0, 0, 0))
        elif op == 0x28:  # READ(10)
            start, count = struct.unpack_from(">IxH", cdb, 2)
            if start + count > self.disk.sectors or count * SECTOR != length or flags != 128:
                error = (5, 0x21)
            else:
                result = self.disk.read(start, count)
                self.sectors_read += count
        elif op in (0x0a, 0x2a, 0xaa, 0x8a):
            self.write_commands += 1
            start, count = struct.unpack_from(">IxH", cdb, 2)
            if not self.writable:
                error = (7, 0x27)  # data protect
            elif op != 0x2a:
                error = (5, 0x20)
            elif size != 10 or flags or length != count * SECTOR:
                error = (5, 0x24)
            elif start + count > self.disk.sectors:
                error = (5, 0x21)
            elif count:
                self.write_start = start
        elif op not in (0, 0x1b, 0x1e, 0x35):
            error = (5, 0x20)
        if error:
            self.sense = error
        self.out_remaining = 0 if flags & 128 else length
        # Pad the data stage of a failed read, so its CSW is not taken for data.
        self.fill = length if error and flags & 128 else 0
        self.data = result[:length]
        residue = 0 if self.write_start is not None else length - len(self.data)
        self.status = struct.pack("<4sIIB", b"USBS", tag, residue, bool(error))

    def transfer(self, endpoint, pid, data, size):
        if not endpoint:
            if pid == 2:
                self.setup(data)
            elif pid == 1:
                result, self.control = self.control[:size], self.control[size:]
                return result
        elif endpoint == 2 and pid == 0:
            if self.out_remaining:
                if size != len(data) or size > self.out_remaining:
                    raise ValueError("invalid bulk OUT data length")
                self.out_remaining -= size
                if self.write_start is not None:
                    self.pending.extend(data)
                    if not self.out_remaining:
                        self.disk.write(self.write_start, self.pending)
                        self.sectors_written += len(self.pending) // SECTOR
                        self.writes_completed += 1
                        self.pending.clear()
                        self.write_start = None
            else:
                self.command(data)
        elif endpoint == 1 and pid == 1:
            if self.out_remaining:
                raise ValueError("bulk OUT data incomplete")
            if self.data:
                result, self.data = self.data[:size], self.data[size:]
            elif self.fill:
                result = bytes(min(size, self.fill))
                self.fill -= len(result)
            else:
                result, self.status = self.status[:size], self.status[size:]
            return result
        else:
            raise ValueError(f"unhandled endpoint {endpoint}, pid {pid}")
        return b""


def read32(cpu, addr):
    return int.from_bytes(cpu.mem_read(addr, 4), "little")


def write32(cpu, addr, value):
    cpu.mem_write(addr, struct.pack("<I", value))


def dma_write(cpu, addr, data):
    """Store device data in guest RAM and drop code translated from it before."""
    cpu.mem_write(addr, data)
    cpu.ctl_remove_cache(0x80000000 + addr, 0x80000000 + addr + len(data))


def pages(td, length):
    """Split an EHCI qTD into up to five non-contiguous RAM spans."""
    # C_Page selects the first pointer. Only pointer 0 carries an offset.
    # The low bits of the others are reserved and may hold anything.
    page, offset = td[2] >> 12 & 7, td[3] & 4095
    while length:
        if page >= len(td) - 3:
            raise ValueError("incomplete USB DMA page list")
        pointer = (td[3 + page] & ~4095) + offset
        size = min(length, 4096 - offset)
        if not 0 < pointer <= 0x10000000 - size:
            raise ValueError("invalid USB DMA address")
        yield pointer, size
        length -= size
        page, offset = page + 1, 0


class Host:
    def __init__(self, cpu, disk):
        self.hub = None
        self.periodic = self.frame = 0
        if isinstance(disk, tuple):
            self.hub = Hub([Stick(item, f"0913000{i}") for i, item in enumerate(disk, 1)])
            self.stick = self.hub.children[0]
        else:
            self.stick = Stick(disk) if disk else None
        self.port = 0x1003 if disk else 0
        self.pending = 0
        self.cmd = 0
        self.enabled = 0
        self.head = 0
        cpu.mem_write(EHCI, struct.pack("<III", 0x01000020, 2, 0))
        for ohci in (EHCI + 0x400, EHCI + 0x800):
            write32(cpu, ohci, 0x10)
            write32(cpu, ohci + 0x48, 0x201)
            write32(cpu, ohci + 0x34, 0x2edf)

    def attach(self, disk):
        """Signal a connection and port status change on the empty root port."""
        if self.stick is not None:
            raise ValueError("USB port already occupied")
        self.stick = Stick(disk)
        self.port = 0x1003  # power, connect status change, connected
        self.pending |= 4  # USBSTS port change detect

    def access(self, cpu, addr, write, value):
        reg = addr - EHCI
        if write:
            if reg == 0x20:
                self.cmd = 0 if value & 2 else value & ~0x40
                if value & 0x40:  # async advance doorbell
                    self.pending |= 0x20
            elif reg == 0x24:
                self.pending &= ~value
            elif reg == 0x28:
                self.enabled = value
            elif reg == 0x2c:
                self.frame = value & 0x3fff
            elif reg == 0x34:
                self.periodic = value & ~4095
            elif reg == 0x38:
                self.head = value & ~31
            elif reg == 0x64 and self.stick:
                self.port &= ~(value & 2)
                if value & 0x100:
                    (self.hub or self.stick).reset()
                    self.port = 0x1101
                elif self.port & 0x100:
                    self.port = 0x1005
        elif reg == 0x64:
            write32(cpu, addr, self.port)
        elif reg == 0x20:
            write32(cpu, addr, self.cmd)
        elif reg == 0x24:
            status = (self.cmd & 0x30) << 10 if self.cmd & 1 else 0x1000
            write32(cpu, addr, status | self.pending)
        elif reg == 0x2c:
            write32(cpu, addr, self.frame)
        elif reg == 0x34:
            write32(cpu, addr, self.periodic)
        elif reg == 0x10c4:
            write32(cpu, addr, 4 if self.pending & self.enabled else 0)
        elif reg in (0x408, 0x808):
            write32(cpu, addr, 0)

    def poll(self, cpu):
        if not self.stick or not self.cmd & 1 or not self.port & 4:
            return
        if self.hub:
            # One frame per poll. Only high-speed interrupt QHs are modeled.
            self.frame = (self.frame + 8) & 0x3fff
            if self.cmd & 0x10 and self.periodic:
                size = 1024  # HCCPARAMS does not advertise programmable lists
                if self.periodic > 0x10000000 - 4096:
                    raise ValueError("invalid EHCI frame list")
                entry = self.periodic + 4 * ((self.frame >> 3) % size)
                link = read32(cpu, entry)
                if not link & 1:
                    self.schedule(cpu, link, True)
        if self.cmd & 0x20:
            self.schedule(cpu, self.head, False)

    def schedule(self, cpu, link, periodic):
        addr = link & ~31
        seen = set()
        while addr and addr not in seen:
            if len(seen) >= 64 or addr > 0x10000000 - 48:
                raise ValueError("invalid EHCI queue")
            seen.add(addr)
            if periodic and (link & 6) != 2:
                raise ValueError(f"unsupported periodic EHCI entry {link:#x}")
            link, info, _, _, next_td, _, token = struct.unpack("<7I", cpu.mem_read(addr, 28))
            if not token & 0x40:
                self.queue(cpu, addr, (info >> 8) & 15, next_td, info & 127)
            if link & 1:
                return
            addr = link & ~31

    def queue(self, cpu, addr, endpoint, pointer, address=0):
        for _ in range(32):
            if pointer & 1:
                return
            if not pointer or pointer & 31 or pointer > 0x10000000 - 32:
                raise ValueError("invalid EHCI transfer descriptor")
            td = struct.unpack("<8I", cpu.mem_read(pointer, 32))
            token = td[2]
            if not token & 128:
                return
            size = (token >> 16) & 0x7fff
            pid = (token >> 8) & 3
            buffers = list(pages(td, size))
            data = b"" if pid == 1 else b"".join(cpu.mem_read(p, n) for p, n in buffers)
            if self.hub:
                result = self.hub.route(address, endpoint, pid, data, size)
                if result is None:
                    return
            else:
                result = self.stick.transfer(endpoint, pid, data, size)
            residue = size - len(result) if pid == 1 else 0
            for p, n in buffers:
                if not result:
                    break
                dma_write(cpu, p, result[:n])
                result = result[n:]
            token = (token & 0x8000ff00) | residue << 16
            write32(cpu, pointer + 8, token)
            # A short packet takes the alternate pointer only if that is valid.
            next_td = td[1] if residue and not td[1] & 1 else td[0]
            cpu.mem_write(addr + 12, struct.pack("<IIII", pointer, next_td, td[1], token))
            if token & 0x8000 or residue:  # IOC or short packet
                self.pending |= 1
            pointer = next_td
