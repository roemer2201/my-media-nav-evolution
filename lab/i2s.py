"""9.1.3 wavedev2_i2s output only. Follow TX descriptors, deliver PCM, raise DMA.

The board supplies a synthetic clock. Only the CE driver owns the descriptors.
A host sink receives stereo little-endian PCM16 and never touches guest memory.
"""
import struct

from mmc import INTEN, INTSTAT
from usb import read32, write32

TX = 0x14002200
FLAG = 1 << 2
PSC = 0x10a02000
FIFO = PSC + 0x1c
RAM = 0x10000000
# PSC_SEL and the divider bits from wavedev2_i2s.dll at 0xc090864c..879c.
RATES = {(3, 0x1d2000): 48000, (0x13, 0x1f2000): 44100}


class Output:
    """One synthetic millisecond per delivered RTC interrupt, no RX or codec."""

    def __init__(self, sink):
        self.sink = sink
        self.descriptor = 0
        self.active = None
        self.frames = self.buffers = self.nonzero = 0
        self.credit = 0
        self.rates = set()
        self.pending = False

    def access(self, cpu, addr, write, value):
        if write:
            if addr in (TX, TX + 4):
                self.descriptor = 0
                self.active = None
                self.credit = 0
            elif addr == TX + 0x10:
                write32(cpu, INTSTAT, read32(cpu, INTSTAT) & ~FLAG)
                self.pending = False
        elif addr == TX + 0x14:
            write32(cpu, addr, 0 if read32(cpu, TX) & 1 else 1)

    def ready(self, cpu, enabled):
        return bool(self.pending and enabled & (1 << 11) and read32(cpu, INTEN) & FLAG)

    def tick(self, cpu):
        """Retire at most one descriptor. Wait for driver ownership and ACK."""
        if self.pending or not read32(cpu, TX) & 1 or not read32(cpu, INTEN) & FLAG:
            return
        if self.active is None:
            self.fetch(cpu)
            if self.active is None:
                return
        ptr, cmd, following, rate, frames = self.active
        self.credit += rate
        if self.credit < frames * 1000:
            return
        self.credit -= frames * 1000
        self.descriptor = following
        write32(cpu, ptr, cmd & 0x7fffffff)
        write32(cpu, ptr + 24, 1)
        # The next valid page enters the FIFO before CE services the IRQ.
        # A channel stop cancels its future completion, not the queued PCM.
        self.active = None
        self.fetch(cpu)
        write32(cpu, TX + 0x10, 1)
        write32(cpu, INTSTAT, read32(cpu, INTSTAT) | FLAG)
        self.pending = True

    def fetch(self, cpu):
        """Queue a valid page once. Leave ownership with DMA until retirement."""
        ptr = self.descriptor or read32(cpu, TX + 4)
        if not 0 < ptr <= RAM - 32 or ptr & 31:
            raise ValueError("invalid I2S descriptor pointer")
        cmd, size, source, _, dest, _, _, link = struct.unpack("<8I", cpu.mem_read(ptr, 32))
        if not cmd & 0x80000000:
            return
        following = (link & 0x7ffffff) << 5
        if (dest != FIFO or not 0 < size <= 4096 or size % 4 or source % 4
                or not 0 < source <= RAM - size or not 0 < following <= RAM - 32):
            raise ValueError("invalid I2S TX descriptor")
        config = (read32(cpu, PSC), read32(cpu, PSC + 8) & 0xff6000)
        if config not in RATES:
            raise ValueError(f"unsupported PSC2 clock {config}")
        rate = RATES[config]
        frames = size // 4
        data = bytes(cpu.mem_read(source, size))
        self.sink(rate, data)
        self.rates.add(rate)
        self.buffers += 1
        self.frames += frames
        self.nonzero += int(any(data))
        self.active = ptr, cmd, following, rate, frames

    def report(self):
        return {"pcm_frames": self.frames, "buffers": self.buffers, "nonzero_buffers": self.nonzero,
                "rates_hz": sorted(self.rates), "format": "stereo S16LE"}
