"""Small, in-memory fixtures for the observed 9.1.3 startup after OEMInit."""

import struct

import unicorn as uc

BOARD = 0x1fe00000
MAC = bytes.fromhex("02 00 00 00 09 13")
PSC3 = 0x10a03000
PSC_MILESTONE = "PSC1 SPI initialization started"


class StartupBoard:
    """Expose just the MAC words and PSC3 setup. Never complete bus transfers."""

    def __init__(self, cpu, stop):
        self.mac_words = set()
        self.smbus = False
        self.enabled = False
        self.device = False
        self.ready_seen = False
        self.stop = stop
        self.fault = {}
        for page in (BOARD, PSC3):
            cpu.mem_map(page, 4096, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
            cpu.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, self.access,
                         begin=page, end=page + 4095)
        cpu.mem_write(BOARD + 8, MAC)
        cpu.hook_add(uc.UC_HOOK_MEM_INVALID, self.invalid)

    def invalid(self, machine, access, addr, width, value, _):
        """Keep physical bus errors separate from guest TLB exceptions."""
        self.fault = {"address": hex(addr), "width": width, "access": access}
        if access in (uc.UC_MEM_WRITE_UNMAPPED, uc.UC_MEM_WRITE_PROT):
            self.fault["write_value"] = hex(value)
        return False

    def access(self, machine, access, addr, width, value, _):
        if access == uc.UC_MEM_READ and width == 2 and addr - BOARD in (8, 10, 12):
            self.mac_words.add(addr - BOARD)
            return
        if width == 4 and self.psc(machine, access, addr - PSC3, value):
            return
        self.stop.append(f"unsupported board access at {addr:#x} (width {width})")
        machine.emu_stop()

    def psc(self, machine, access, offset, value):
        # PSC_SEL, CTRL, SMBCFG, SMBMSK, SMBSTAT and SMBTMR only.
        if access == uc.UC_MEM_READ and offset == 0x14:
            status = 0
            if self.enabled:
                status = 1  # serial ready
                if self.device:
                    status |= 2 | (1 << 9) | (1 << 12)  # device ready, empty FIFOs
                    self.ready_seen = True
            machine.mem_write(PSC3 + offset, struct.pack("<I", status))
            return True
        if access != uc.UC_MEM_WRITE:
            return False
        if offset == 0 and value == 5:
            self.smbus = True
        elif offset == 4 and self.smbus and value == 3:
            self.enabled = True
        elif offset == 8 and self.enabled:
            self.device = bool(value & (1 << 26))
        elif offset not in (0x0c, 0x20) or not self.enabled:
            return False
        return True
