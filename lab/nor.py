"""Private, erased NOR settings area for the optional 9.1.3 boot experiment."""

import unicorn as uc

CONTROL = 0x1fc00000
SETTINGS = 0x1fff0000
SECTOR = 0x8000
UNLOCK = ((CONTROL + 0xaaa, 0xaa), (CONTROL + 0x554, 0x55))
PROGRAM = UNLOCK + ((CONTROL + 0xaaa, 0xa0),)
ERASE = UNLOCK + ((CONTROL + 0xaaa, 0x80),) + UNLOCK


class SettingsFlash:
    """Only implement the command sequences used by physical_manager.dll."""

    def __init__(self, cpu):
        self.data = bytearray([255]) * (2 * SECTOR)
        self.sequence = ()
        self.erases = self.programs = 0
        for base, size in ((CONTROL, 4096), (SETTINGS, len(self.data))):
            cpu.mem_map(base, size, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
            cpu.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, self.access,
                         begin=base, end=base + size - 1)

    def access(self, cpu, access, addr, width, value, _):
        pos = addr - SETTINGS
        inside = 0 <= pos <= len(self.data) - width
        if access == uc.UC_MEM_READ:
            if not inside or self.sequence:
                raise ValueError("unexpected settings NOR read")
            # The CPU's last store may have been a command, not flash data.
            cpu.mem_write(addr, bytes(self.data[pos:pos + width]))
            return
        if width != 2 or addr & 1:
            raise ValueError("expected an aligned NOR halfword")
        if addr == CONTROL and value == 0xf0:
            self.sequence = ()
            return
        if inside and self.sequence == PROGRAM:
            word = int.from_bytes(self.data[pos:pos + 2], "little") & value
            self.data[pos:pos + 2] = word.to_bytes(2, "little")
            self.programs += 1
        elif inside and self.sequence == ERASE and value == 0x30 and pos % SECTOR == 0:
            self.data[pos:pos + SECTOR] = bytes([255]) * SECTOR
            self.erases += 1
        else:
            prefix = self.sequence + ((addr, value),)
            if prefix not in (PROGRAM[:len(prefix)], ERASE[:len(prefix)]):
                raise ValueError("unsupported settings NOR command")
            self.sequence = prefix
            return
        self.sequence = ()

    def report(self):
        return {"erases": self.erases, "programmed_words": self.programs, "persistent": False}
