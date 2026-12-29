"""Observe selected 9.1.3 CreateFileW calls without changing their results."""

import unicorn as uc
from unicorn.mips_const import (UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_RA,
                                UC_MIPS_REG_SP, UC_MIPS_REG_V0)

# COREDLL in the pinned NK. The final jr ra precedes the 40-byte stack unwind.
OPEN, RETURN = 0x40032890, 0x400328c0
ROM = {OPEN: 0x175890, RETURN: 0x1758c0}
UPGRADE, MICOM, APP = "UpgradeManager.exe", "MicomManager.exe", "AppMain.exe"
CARD2 = "\\Storage Card2\\"

# Return PC -> program, address of the original UTF-16 literal, resource.
# Restrict reporting to these sites. Never copy arbitrary guest paths or data.
SITES = {
    0x14fdc: (UPGRADE, 0x30c2c, "COM2:"),
    0x1637c: (UPGRADE, 0x33bd0, CARD2 + "MgrSys.cfg"),
    0x14e2c: (UPGRADE, 0x333e8, CARD2 + "pwr_count.bin"),
    0x2baa8: (MICOM, 0x66488, "COM2:"),
    0x34df8: (MICOM, 0x603e8, CARD2 + "stationlist.cfg"),
    0x34ed0: (MICOM, 0x603a8, CARD2 + "stationorder.cfg"),
    0x1634c: (MICOM, 0x59dc4, CARD2 + "DriveInfo.cfg"),
    0x37448: (MICOM, 0x6046c, CARD2 + "mgrmcm2.cfg"),
    0x37478: (MICOM, 0x60428, CARD2 + "mgrmcm2_backup.cfg"),
    0x35f24: (MICOM, 0x6046c, CARD2 + "mgrmcm2.cfg"),
    0x35f50: (MICOM, 0x60428, CARD2 + "mgrmcm2_backup.cfg"),
    0x28bd0: (MICOM, 0x5f914, "COM4:"),
    0x20160: (MICOM, 0x5f714, r"\Storage Card\System\ULC_DTC.tbl"),
    0x27f30: (MICOM, 0x604e8, CARD2 + "MgrSys.cfg"),
    0xe2730: (APP, 0x178c14, CARD2 + "MgrSys.cfg"),
    0xe2918: (APP, 0x178d18, CARD2 + "Navi_Time.cfg"),
    0xe29f8: (APP, 0x178d54, CARD2 + "AppBt_setting.cfg"),
    0xe25e8: (APP, 0x178c48, CARD2 + "EcoDrive.cfg"),
    0xe24f4: (APP, 0x178c48, CARD2 + "EcoDrive.cfg"),
}
ACCESS = {0x80000000: "read", 0x40000000: "write", 0xc0000000: "read/write"}


class StartupFiles:
    """Keep only the first matched result per call site for the whole session."""

    def __init__(self, cpu, physical_pc, applications):
        self.physical_pc = physical_pc
        self.applications = applications
        self.pending = {}
        self.results = {}
        for pc in ROM:
            cpu.hook_add(uc.UC_HOOK_CODE, self.observe, begin=pc, end=pc)

    def observe(self, cpu, pc, width, _):
        if not self.applications or cpu.reg_read(self.physical_pc) != ROM[pc]:
            return
        caller = cpu.reg_read(UC_MIPS_REG_RA)
        if caller not in SITES or caller in self.results:
            return
        program, literal, path = SITES[caller]
        sp = cpu.reg_read(UC_MIPS_REG_SP)
        call = self.pending.get(caller)
        if pc == OPEN:
            # The same stack slot can be reused after an abandoned call.
            if call and call[0] == sp:
                del self.pending[caller]
            access = ACCESS.get(cpu.reg_read(UC_MIPS_REG_A1))
            if program in self.applications and cpu.reg_read(UC_MIPS_REG_A0) == literal and access:
                self.pending[caller] = (sp, access)
            return
        if call and call[0] == sp + 40:
            del self.pending[caller]
            self.results[caller] = {"program": program, "path": path, "access": call[1],
                                    "opened": cpu.reg_read(UC_MIPS_REG_V0) != 0xffffffff}
