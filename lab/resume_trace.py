"""Opt-in, read-only AppMain/MgrUSB guard tracing for the verified 9.1.3 lab."""
import hashlib

import pefile
import unicorn as uc
from unicorn import mips_const as reg

from desktop import PC_PHYS

# These are selected code locations, not arbitrary memory or IPC capture.
IMAGES = {
    "AppMain": ("8f869e476eca5a1eaf188cb822ef305f8df2ea67a52a649ada889619d7757d20", {
        0xce088: ("mode_dispatch", None, None),
        0xce0b8: ("mode", reg.UC_MIPS_REG_T2, (2, 3, 4, 5, 6, 7)),
        0xce0f4: ("mode_resume_call", None, None),
        0xd2f8c: ("source_request", reg.UC_MIPS_REG_A1, (0, 1, 2, 3, 4, 5, 6, 7)),
        0xe2748: ("settings_open", reg.UC_MIPS_REG_S5, (0xffffffff,)),
        0xe2778: ("settings_read", reg.UC_MIPS_REG_S2, (0, 1)),
        0xe2838: ("settings_valid", reg.UC_MIPS_REG_S2, (0, 1)),
        0xe2874: ("settings_fallback", None, None),
        0xe2b14: ("default_mode", reg.UC_MIPS_REG_S4, (1,)),
        0xe2b8c: ("default_depth", reg.UC_MIPS_REG_S4, (1,)),
        0xcd884: ("restored_depth", reg.UC_MIPS_REG_T0, tuple(range(10))),
        0xcd898: ("restored_mode", reg.UC_MIPS_REG_A1, tuple(range(1, 8))),
        0xd3e5c: ("stack_first", reg.UC_MIPS_REG_S3, tuple(range(1, 8))),
        0xd3ee0: ("stack_promote", reg.UC_MIPS_REG_S0, tuple(range(1, 8))),
        0xd3f04: ("stack_append", reg.UC_MIPS_REG_S3, tuple(range(1, 8))),
        0xd3f34: ("stack_remove_request", reg.UC_MIPS_REG_A1, tuple(range(1, 8))),
        0xd4108: ("check_mass_storage", None, None),
        0xd4110: ("mass_storage_inserted", reg.UC_MIPS_REG_V0, (0, 1)),
        0xd41f0: ("filtered_top", reg.UC_MIPS_REG_S4, tuple(range(1, 8))),
        0xd3548: ("requested_mode", reg.UC_MIPS_REG_A1, tuple(range(1, 8))),
        0xd3554: ("acc_off_after_push", reg.UC_MIPS_REG_A0, (0, 1)),
        0x1be5c: ("acc_off_dispatch", None, None),
        0x1be74: ("acc_on_dispatch", None, None),
        0x1beac: ("power_off_dispatch", None, None),
        0xd02b0: ("acc_off_save_call", None, None),
        0xd0ed0: ("power_off_top", reg.UC_MIPS_REG_T2, tuple(range(1, 8))),
        0xd0edc: ("power_off_usb_connected", reg.UC_MIPS_REG_T2, (0, 1)),
        0xd0ee8: ("power_off_search_active", reg.UC_MIPS_REG_T0, (0, 1)),
        0xd0f0c: ("power_off_save_call", None, None),
        0xd358c: ("source_change_save_call", None, None),
        0x28540: ("explicit_save_call", None, None),
        0xd064c: ("acc_off_store", reg.UC_MIPS_REG_S4, (0, 1)),
        0xd0cec: ("mode_to_settings", reg.UC_MIPS_REG_T0, tuple(range(1, 8))),
        0xd0d0c: ("depth_to_settings", reg.UC_MIPS_REG_T2, tuple(range(10))),
        0xe2488: ("settings_write_return", reg.UC_MIPS_REG_V0, (0, 1)),
        0x127110: ("initial_source_call", None, None),
        0xd1edc: ("initial_ipod_inserted", reg.UC_MIPS_REG_S0, (0,)),
        0xd1f30: ("initial_usb_inserted", reg.UC_MIPS_REG_V0, (0,)),
        0xd1f40: ("initial_mode_depth", reg.UC_MIPS_REG_T0, (0,)),
        0xd1f58: ("initial_mode_two", reg.UC_MIPS_REG_T2, (0, 1, 2, 3, 4, 5, 6, 7)),
        0xd1f6c: ("saved_usb_source", None, None),
        0xd1f90: ("saved_source_clear", None, None),
        0xd317c: ("saved_source_zero", reg.UC_MIPS_REG_T0, (0,)),
        0xd324c: ("saved_source_two", reg.UC_MIPS_REG_T0, (2,)),
        0xd3254: ("requested_source_two", reg.UC_MIPS_REG_S1, (2,)),
        0xd32e8: ("source_guard_21a0", reg.UC_MIPS_REG_T0, (0,)),
        0xd32f4: ("source_guard_21cc", reg.UC_MIPS_REG_T1, (0,)),
        0xd3300: ("source_guard_20d4", reg.UC_MIPS_REG_T2, (0,)),
        0xd3308: ("source_resume_call", None, None),
        0xd38a4: ("source_mode_dispatch", None, None),
        0xd3854: ("source_guard_6b8", reg.UC_MIPS_REG_T1, (0, 1)),
        0xce318: ("resume_guard_object", reg.UC_MIPS_REG_T0, (1,)),
        0xce32c: ("resume_guard_global", reg.UC_MIPS_REG_T0, (0,)),
        0xce2e8: ("virtual_pause_send", None, None),
        0xce370: ("virtual_resume_send", None, None),
    }),
    "MicomManager": ("91668e64c7d428aad2cb430db558d9f49670178953765e6d09d570a226fcd5e8", {
        0x2513c: ("acc_off_notification", None, None),
        0x24e60: ("conditional_off_call", None, None),
        0x251d0: ("acc_off_call", None, None),
        0x273ec: ("local_off_call", None, None),
        0x25118: ("power_off_call", None, None),
        0x3bb58: ("appmain_post_attempt", reg.UC_MIPS_REG_S1, (0x76, 0x77, 0x78)),
    }),
    "MgrUSB": ("740e042fbf9a68dac87325da605e8bcb0d5775e47c209b5b3da3732a6544aad1", {
        0x21010: ("external_command", reg.UC_MIPS_REG_A2, (0x6c, 0x6e, 0x6f, 0x7a, 0x7b)),
        0x21a2c: ("internal_command", reg.UC_MIPS_REG_A2, (0x6d, 0x6e)),
        0x22478: ("virtual_resume_dispatch", None, None),
        0x1cf80: ("virtual_graph_wrapper", None, None),
        0x11504: ("graph_run_call", None, None),
        0x1150c: ("graph_run_return", reg.UC_MIPS_REG_V0, (0, 1)),
        0x11548: ("graph_run_nonnegative", None, None),
    }),
}


def signature(data, address):
    with pefile.PE(data=data, fast_load=True) as pe:
        size = min(64, 4096 - (address & 4095))
        code = pe.get_data(address - pe.OPTIONAL_HEADER.ImageBase, size)
        if len(code) != size:
            raise ValueError("short resume trace code signature")
        return code


class ResumeTrace:
    """Only per-site counts and first/last ticks; never register dumps or PCM bytes."""

    def __init__(self, appmain, mgrusb, micom=None):
        self.sites = {}
        self.counts = {}
        self.first_run_frames = None
        images = [("AppMain", appmain), ("MgrUSB", mgrusb)]
        if micom is not None:
            images.append(("MicomManager", micom))
        for program, data in images:
            digest, sites = IMAGES[program]
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"unsupported {program}.exe for resume trace")
            for address, (name, register, allowed) in sites.items():
                self.sites[address] = (program, name, register, allowed, signature(data, address))

    def attach(self, cpu, board):
        for addr in self.sites:
            cpu.hook_add(uc.UC_HOOK_CODE, self.observe, board, begin=addr, end=addr)

    def observe(self, cpu, pc, width, board):
        program, name, register, allowed, code = self.sites[pc]
        physical = cpu.reg_read(PC_PHYS)
        if not 0 < physical < 0x10000000 or (physical & 4095) + len(code) > 4096:
            return
        if bytes(cpu.mem_read(physical, len(code))) != code:
            return
        value = None
        if register is not None:
            raw = cpu.reg_read(register)
            if name in ("external_command", "internal_command"):
                raw &= 0xffff
            value = str(raw) if raw in allowed else "other"
        key = program + "." + name + ("" if value is None else "." + value)
        item = self.counts.setdefault(key, {"count": 0, "first_tick": board.ticks, "last_tick": board.ticks})
        item["count"] += 1
        item["last_tick"] = board.ticks
        if name == "graph_run_call" and self.first_run_frames is None and board.audio is not None:
            self.first_run_frames = board.audio.frames

    def report(self, board):
        frames = None if board.audio is None else board.audio.frames
        after = None if self.first_run_frames is None or frames is None else frames - self.first_run_frames
        programs = sorted({site[0] for site in self.sites.values()})
        return {"programs": programs, "sites": self.counts, "pcm_frames": frames,
                "pcm_frames_after_first_run_call": after}
