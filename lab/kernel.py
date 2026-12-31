"""Load a CE BIN stream and exercise the 9.1.3 kernel's early OEM startup."""

import hashlib
import struct
from collections import deque

import unicorn as uc
from unicorn.mips_const import UC_CPU_MIPS32_74KF, UC_MIPS_REG_K0, UC_MIPS_REG_PC, UC_MIPS_REG_S3

from board import PSC_MILESTONE, StartupBoard
from desktop import DesktopBoard
from i2s import Output
from micom import BOOT_MODES

NK_SHA256 = "f313bd6763f63a59ed7e7ba536e6bd940b220b94018833c76fe616121ebf1f5f"
KSEG0 = 0x80000000
RAM = 0x10000000
UART, GPIC, SYS = 0x10102000, 0x10200000, 0x10900000


class Kernel:
    """Parse the single-region B000FF layout used on this unit."""

    def __init__(self, data):
        if not data.startswith(b"B000FF\n") or len(data) < 27:
            raise ValueError("expected Windows CE B000FF NK.bin (not an LGU or raw image)")
        self.digest = hashlib.sha256(data).hexdigest()
        self.base, length = struct.unpack_from("<II", data, 7)
        if not (0 < length <= 64 << 20 and KSEG0 <= self.base <= KSEG0 + RAM - length):
            raise ValueError("bad NK address range")
        self.image = bytearray(length)
        ranges = []
        cursor = 15
        while cursor + 12 <= len(data):
            addr, size, checksum = struct.unpack_from("<III", data, cursor)
            cursor += 12
            if addr == 0:
                if checksum or cursor != len(data) or size % 4 or not any(
                        a <= size and size + 4 <= b for a, b in ranges):
                    raise ValueError("invalid NK terminator or entry point")
                self.entry = size
                break
            offset = addr - self.base
            if not (size and 0 <= offset <= length - size and cursor + size <= len(data)):
                raise ValueError(f"invalid NK record at {addr:#x}")
            chunk = memoryview(data)[cursor:cursor + size]
            if sum(chunk) & 0xffffffff != checksum:
                raise ValueError(f"NK checksum mismatch at {addr:#x}")
            ranges.append((addr, addr + size))
            self.image[offset:offset + size] = chunk
            cursor += size
        else:
            raise ValueError("missing NK terminator")
        ranges.sort()
        if any(end > start for (_, end), (start, _) in zip(ranges, ranges[1:])):
            raise ValueError("overlapping NK records")
        self.records = len(ranges)

    def number(self, addr, size=4):
        offset = addr - self.base
        if not 0 <= offset <= len(self.image) - size:
            raise ValueError(f"address outside ROM: {addr:#x}")
        return int.from_bytes(self.image[offset:offset + size], "little")

    def coredll(self):
        """Read named exports from the uncompressed first XIP section of COREDLL."""
        if self.image[64:68] != b"ECEC":
            raise ValueError("missing CE ROM signature")
        toc = self.number(self.base + 68)
        if self.number(toc + 68, 2) != 0x166 or self.number(toc + 8) != self.base:
            raise ValueError("expected a MIPS R4000 ROMHDR")
        for index in range(min(self.number(toc + 16), 2048)):
            module = toc + 84 + 32 * index
            name = self.number(module + 16) - self.base
            if name >= 0 and self.image[name:name + 12].lower() == b"coredll.dll\0":
                break
        else:
            raise ValueError("missing coredll.dll in ROM")
        e32, o32 = self.number(module + 20), self.number(module + 24)
        rva, size, start = (self.number(o32 + i) for i in (4, 8, 12))
        if self.number(o32 + 20) & 0x2000:
            raise ValueError("compressed COREDLL exports are unsupported")

        def address(relative, count):
            if not rva <= relative <= rva + size - count:
                raise ValueError("export outside the first COREDLL section")
            return start + relative - rva

        table = address(self.number(e32 + 36), 40)
        base, functions, count = (self.number(table + i) for i in (16, 20, 24))
        if not 0 < count <= functions <= 65536:
            raise ValueError("invalid COREDLL export counts")
        names = address(self.number(table + 32), 4 * count)
        indices = address(self.number(table + 36), 2 * count)
        exports = {}
        for i in range(count):
            key = self.number(indices + i * 2, 2)
            offset = address(self.number(names + i * 4), 1) - self.base
            end = self.image.find(b"\0", offset, min(offset + 512, start + size - self.base))
            if key >= functions or offset < 0 or end <= offset:
                raise ValueError("invalid COREDLL export")
            exports[base + key] = self.image[offset:end].decode("ascii")
        return exports

    def trace(self, budget=None, *, target="boot", verbose=False, disk=None, view=None, capture=None,
              storage=None, micom=None, capture_com2=None, audio=None, resume_trace=None):
        """Stop at an observed startup milestone or trace to a fault or limit."""
        if self.digest != NK_SHA256:
            raise ValueError("unknown NK.bin SHA-256, refusing to execute as 9.1.3")
        if target not in ("boot", "boot-psc", "explore", "desktop", "launcher", "services"):
            raise ValueError("unknown kernel trace target")
        if isinstance(disk, tuple) and target != "desktop":
            raise ValueError("USB hub requires desktop")
        launcher = target in ("launcher", "services")
        if target != "services" and (micom is not None or capture_com2 is not None):
            raise ValueError("COM2 diagnostics require services")
        if launcher and storage is None:
            raise ValueError(f"{target} requires internal storage")
        if launcher and disk is not None and micom not in BOOT_MODES:
            raise ValueError(f"{target} requires internal storage and USB needs services --micom boot or boot-poll")
        if launcher and micom not in BOOT_MODES and (view is not None or capture is not None):
            raise ValueError("ULC display requires services --micom boot or boot-poll")
        full_board = launcher or target == "desktop"
        if audio is not None and not (target == "desktop" or micom in BOOT_MODES):
            raise ValueError("guest audio requires desktop or services with LG boot")
        if resume_trace is not None and not (target == "services" and micom in BOOT_MODES and audio is not None):
            raise ValueError("LG resume trace requires services with LG boot and guest audio")
        extended = target != "boot"
        if budget is None:
            if full_board:
                budget = (1 << 60) if view else 1_500_000_000
            else:
                budget = 180_000_000 if extended else 5_000_000
        if budget <= 0:
            raise ValueError("expected a positive instruction budget")
        cpu = uc.Uc(uc.UC_ARCH_MIPS, uc.UC_MODE_MIPS32 | uc.UC_MODE_LITTLE_ENDIAN)
        cpu.ctl_set_cpu_model(UC_CPU_MIPS32_74KF)
        cpu.mem_map(0, RAM)
        cpu.mem_write(self.base - KSEG0, bytes(self.image))
        # Au13xx reset fixture: ready UART, stable oscillator, synthetic PLL.
        # Both CE profiles add timer and IRQ delivery below.
        for addr, length in ((UART, 4096), (GPIC, 8192), (SYS, 4096)):
            cpu.mem_map(addr, length, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        cpu.mem_write(UART + 0x1c, b"\x60")
        cpu.mem_write(SYS + 0x14, b"\x20\x01")
        cpu.mem_write(SYS + 0x60, b"\x38")
        output = bytearray()
        blocks = deque(maxlen=8)
        stop = []
        board = None
        if full_board:
            board = DesktopBoard(cpu, stop, disk, view, storage, profile=target)
            if audio is not None:
                board.audio = Output(audio)
            if resume_trace is not None:
                resume_trace.attach(cpu, board)
            if hasattr(view, "bind_report"):
                view.bind_report(board.report)
            board.com2.capture = capture_com2
            if micom is not None:
                board.enable_micom(cpu, micom)
        elif extended:
            board = StartupBoard(cpu, stop)
        refills = 0
        first_miss = None

        def registers(machine, access, addr, width, value, _):
            if addr == UART + 4 and access == uc.UC_MEM_WRITE:
                output.append(value & 255)
                if full_board and output.endswith(b"Explorer(V2.0) taskbar thread started.\r\n"):
                    board.taskbar = True
                if launcher and output.endswith(b"\n"):
                    line = output.rsplit(b"\n", 2)[-2].strip()
                    if line.startswith(b"[LAUNCHER] Launching failed."):
                        stop.append(line.decode("ascii", "replace"))
                if len(output) >= (262144 if full_board else 16384):
                    if view:
                        del output[:131072]  # an open window has no end, keep the recent log
                    else:
                        stop.append("serial output limit")
                elif target == "boot" and output.endswith(b"\n-OEMInit\r\n"):
                    stop.append("OEMInit complete")
                elif target == "boot-psc" and output.endswith(b"\nInitializing PSC1 for SPI operation\r\n"):
                    if (first_miss == 0xd001fef8 and board.ready_seen and len(board.mac_words) == 3
                            and b"\n-OEMInit\r\n" in output and b"[OAL] loader pool:" in output
                            and b"Initializing PSC3 for SMBUS operation\r\n" in output):
                        stop.append(PSC_MILESTONE)
                    else:
                        stop.append("incomplete startup before PSC1")
            elif full_board and GPIC <= addr < GPIC + 0x100:
                board.interrupt(machine, access, addr, value)
            elif full_board and addr == SYS + 0x58 and access == uc.UC_MEM_READ:
                machine.mem_write(addr, struct.pack("<I", board.ticks))
            elif full_board and addr - SYS in (0x10, 0x50, 0x64):
                return
            elif extended and width == 4 and (addr - SYS in (0x20, 0x28)
                                              or (addr == SYS + 0x40 and access == uc.UC_MEM_READ)):
                # FREQCTRL0 and CLKSRC retain writes. TOYREAD stays at zero.
                return
            elif not (addr - UART in {0x10, 0x14, 0x18, 0x1c, 0x28, 0x100}
                      or addr - SYS in {0, 0x14, 0x18, 0x1c, 0x3c, 0x44, 0x48, 0x58, 0x60}
                      or addr - GPIC in {0x48, 0x50, 0x54, 0x58, 0x5c, 0x60}
                      or GPIC + 0x1000 <= addr < GPIC + 0x1200):
                stop.append(f"unsupported register {addr:#x}")
            if stop:
                machine.emu_stop()

        for addr, length in ((UART, 4096), (GPIC, 8192), (SYS, 4096)):
            cpu.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, registers,
                         begin=addr, end=addr + length - 1)
        # A Python callback per block dominates the longer run.
        if not extended or (verbose and not full_board):
            cpu.hook_add(uc.UC_HOOK_BLOCK, lambda m, pc, n, _: blocks.append(hex(pc)))
        # Unicorn can reset PC to zero on translation failure. Capture the
        # effective store address before this known 9.1.3 instruction runs.
        diagnostic = {}

        def store_probe(machine, pc, width, _):
            diagnostic.update(pc=hex(pc), destination=hex((machine.reg_read(UC_MIPS_REG_S3) - 8) & 0xffffffff))

        def refill_probe(machine, pc, width, _):
            # Immediately after OEMTlbMissHandler reads CP0.BadVAddr into k0.
            nonlocal refills, first_miss
            refills += 1
            if first_miss is None:
                first_miss = machine.reg_read(UC_MIPS_REG_K0)

        if extended:
            cpu.hook_add(uc.UC_HOOK_CODE, store_probe, begin=0x8012184c, end=0x8012184c)
            cpu.hook_add(uc.UC_HOOK_CODE, refill_probe, begin=0x8010442c, end=0x8010442c)
        try:
            if full_board and view:
                board.run_interactive(cpu, self.entry, budget)
            else:
                timeout = 240_000_000 if full_board else 90_000_000 if extended else 10_000_000
                cpu.emu_start(self.entry, 0, timeout=timeout, count=budget)
        except uc.UcError as error:
            stop.append(str(error))
        report = {"stop": stop[0] if stop else "execution limit or early exit",
                  "pc": hex(cpu.reg_read(UC_MIPS_REG_PC)), "last_blocks": list(blocks),
                  "uart": output.decode("ascii", "replace"), "os_booted": False}
        if full_board:
            report.update(board.report())
            if resume_trace is not None:
                report["lg_resume_trace"] = resume_trace.report(board)
            if target == "services":
                report["micom_timeout_lines"] = sum(
                    line.startswith("CCmd::") and "TIMEOUT" in line for line in report["uart"].splitlines()
                )
            if capture and board.frame:
                capture(board.frame)
        if diagnostic:
            report["last_probed_store"] = diagnostic
        if extended:
            report.update(refill_handler_entries=refills,
                          first_tlb_miss=hex(first_miss) if first_miss is not None else None,
                          mac_words_read=len(board.mac_words), psc3_ready_seen=board.ready_seen)
            if board.fault:
                report["bus_fault"] = board.fault
        return report
