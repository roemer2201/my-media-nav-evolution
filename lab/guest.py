"""Fixed-address CE PE loader and bounded MIPS calls for local test programs."""

import struct

import pefile
import unicorn as uc
import unicorn.mips_const as reg

STACK = 0x07000000
TRAPS = 0x07100000
RETURN = TRAPS + 0xfff0
RX = uc.UC_PROT_READ | uc.UC_PROT_EXEC
RW = uc.UC_PROT_READ | uc.UC_PROT_WRITE


class Guest:
    """Map a PE and direct each imported call to a local, explicit substitute."""

    def __init__(self, data):
        with pefile.PE(data=data, fast_load=True) as pe:
            opt = pe.OPTIONAL_HEADER
            if (pe.FILE_HEADER.Machine != 0x166 or opt.Magic != 0x10b or opt.Subsystem != 9
                    or pe.FILE_HEADER.Characteristics & 0x2000):
                raise ValueError("expected a Windows CE GUI MIPS R4000 PE32 executable")
            base = opt.ImageBase
            size = opt.SizeOfImage
            self.entry = base + opt.AddressOfEntryPoint
            if (base != 0x10000 or not 0 < size <= 32 << 20 or not pe.sections
                    or opt.AddressOfEntryPoint >= size or size % 4096):
                raise ValueError("unsupported fixed PE layout")
            self.cpu = uc.Uc(uc.UC_ARCH_MIPS, uc.UC_MODE_MIPS32 | uc.UC_MODE_LITTLE_ENDIAN)
            cpu = self.cpu
            cpu.mem_map(base, size, uc.UC_PROT_READ)
            cpu.mem_write(base, data[:min(opt.SizeOfHeaders, size)])
            for section in pe.sections:
                start, raw = section.VirtualAddress, section.PointerToRawData
                length = max(section.SizeOfRawData, section.Misc_VirtualSize)
                if (start % 4096 or not length or start + length > size
                        or raw + section.SizeOfRawData > len(data)):
                    raise ValueError("invalid PE section extent")
                cpu.mem_write(base + start, data[raw:raw + section.SizeOfRawData])
                protection = RX if section.IMAGE_SCN_MEM_EXECUTE else (
                    RW if section.IMAGE_SCN_MEM_WRITE else uc.UC_PROT_READ)
                cpu.mem_protect(base + start, (length + 4095) & ~4095, protection)

            # Every thunk has a real jr ra with a nop delay slot.
            cpu.mem_map(TRAPS, 0x10000, RX)
            cpu.mem_map(STACK, 0x10000, RW)
            self.calls = {}
            cpu.hook_add(uc.UC_HOOK_CODE, self._call, begin=TRAPS, end=RETURN - 1)
            pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
            for dll in getattr(pe, "DIRECTORY_ENTRY_IMPORT", []):
                for imp in dll.imports:
                    if not base <= imp.address <= base + size - 4:
                        raise ValueError("invalid PE import address")
                    key = imp.ordinal if imp.name is None else imp.name.decode("ascii")
                    self.put(imp.address, self.trap(dll.dll.decode("ascii").lower(), key))

    def trap(self, dll, key):
        addr = TRAPS + len(self.calls) * 8
        if addr >= RETURN:
            raise ValueError("too many guest imports")
        self.calls[addr] = dll, key
        self.cpu.mem_write(addr, struct.pack("<II", 0x03e00008, 0))
        return addr

    def _call(self, cpu, pc, size, user):
        if pc % 8 == 4:  # Delay slot of jr ra.
            return
        if pc not in self.calls:
            raise ValueError(f"unknown import thunk at {pc:#x}")
        dll, key = self.calls[pc]
        result = self.api(dll, key)
        if result is None:  # Wait for the next UI event at this same thunk.
            self.waiting = True
            cpu.emu_stop()
        else:
            cpu.reg_write(reg.UC_MIPS_REG_V0, result & 0xffffffff)

    def api(self, dll, key):
        raise ValueError(f"unimplemented guest call: {dll}!{key}")

    def put(self, addr, value):
        self.cpu.mem_write(addr, struct.pack("<I", value))

    def word(self, addr):
        return int.from_bytes(self.cpu.mem_read(addr, 4), "little")

    def arg(self, i):
        if i < 4:
            return self.cpu.reg_read(reg.UC_MIPS_REG_A0 + i)
        return self.word(self.cpu.reg_read(reg.UC_MIPS_REG_SP) + i * 4)

    def invoke(self, entry, *args):
        sp = STACK + 0xff00
        self.cpu.reg_write(reg.UC_MIPS_REG_SP, sp)
        self.cpu.reg_write(reg.UC_MIPS_REG_RA, RETURN)
        for i, value in enumerate(args):
            if i < 4:
                self.cpu.reg_write(reg.UC_MIPS_REG_A0 + i, value)
            else:
                self.put(sp + i * 4, value)
        return self.resume(entry)

    def resume(self, entry=None):
        self.waiting = False
        pc = reg.UC_MIPS_REG_PC
        try:
            self.cpu.emu_start(entry if entry is not None else self.cpu.reg_read(pc),
                               RETURN, timeout=1_000_000, count=200_000)
        except uc.UcError as exc:
            raise ValueError(f"MIPS fault near {self.cpu.reg_read(pc):#x}: {exc}") from exc
        if not self.waiting and self.cpu.reg_read(pc) != RETURN:
            raise ValueError(f"guest did not return within budget near {self.cpu.reg_read(pc):#x}")
        return self.cpu.reg_read(reg.UC_MIPS_REG_V0)
