"""9.1.3 board model for booting Explorer or the ULC launcher in a private MIPS machine."""

import hashlib
import struct
import threading
from collections import deque

import unicorn as uc
from unicorn.mips_const import UC_MIPS_REG_ENDING, UC_MIPS_REG_V0

from board import StartupBoard
import i2s
from mmc import MMC, SD, TX, RX
from startup import StartupFiles
from uart import IRQ as UART_IRQ, IRQ3, NO_INTERRUPT, UART0, UART3, Transmitter
from micom import BOOT_MODES
from usb import EHCI, Host, read32, write32

GPIC, SYS, LCD, VIDEO = 0x10200000, 0x10900000, 0x15000000, 0x30000000
# Private register IDs of the pinned, process-local Unicorn build.
TICKS, PC_PHYS, TOUCH_PHYS = range(UC_MIPS_REG_ENDING, UC_MIPS_REG_ENDING + 3)
PERIOD = 6000
STARTUP_TICKS = 240000  # about the instruction budget of a headless boot
DESKTOP = "Windows CE Explorer desktop rendered"
LAUNCHER = "ULC launcher reached the UpgradeManager.exe entry point"
SERVICES = "ULC startup reached MicomManager.exe and serviced COM2 transmission"
HOME = "ULC reached AppMain.exe and rendered the LG home screen with synthetic MICOM"
HOME_DIGEST = "7b25a107f8de66fb91bc360db178d27328f598ac53c7402f837b566a98333e07"
OBSERVE_TICKS = 32768
SERIAL_SLOTS = 8  # longest wait of a pending COM2 interrupt under load
DISPLAY_ENTRIES = {
    # Verify both addresses. Several user processes share the same virtual PCs.
    0xc0224f60: (0x3b5f60, "gwes.dll"),
    0xc08a2510: (0xbee510, "ddi_au13xxlcd.dll"),
}
EXPLORER_ENTRIES = {**DISPLAY_ENTRIES, 0x136c0: (0x9466c0, "explorer.exe")}
LAUNCHER_ENTRIES = {**DISPLAY_ENTRIES, 0x12d84: (0xe60d84, "ulc_launcher.exe")}
# Unlike ROM modules, these 9.1.3 programs have no fixed physical address.
# Match both the virtual entry PC and the first 128 bytes of code in guest RAM.
APPLICATIONS = {
    0x2be20: ("UpgradeManager.exe", "9f32c3a4644f542afaa34c4695a6a70c8f888ea17765469fa1c1c430c1e50a7a"),
    0x53f44: ("MicomManager.exe", "46caf1b4029e0227b87efcadaed399e614afdf88f715c71be24bccb57a5b1cb0"),
    0x8aa58: ("Blue.exe", "a7739c16b86c2544994e4538483bf0d3c12ef16406acb508d5d4bf2e7589454d"),
    0x1356d4: ("AppMain.exe", "0d747135e9a7c3dba71deb0d584eee6d08d5724c5bf9508a20f4ef6cc2fdb9c6"),
    0x25dc0: ("MgrUSB.exe", "1e74e741ab164745c6ee159a971f21d8bc59ca714ca69b427aebe3f614bb4356"),
    0xae9920: ("nngnavi.exe", "6969dc1f4699b8010da4bf0e7c5f8f0c15848a5e3b2a0e503f422d7a4a1d67a0"),
}


def matches_code(cpu, digest):
    # A TLB translation is valid only for the current page.
    physical = cpu.reg_read(PC_PHYS)
    if not 0 < physical < 0x10000000 or (physical & 4095) > 4096 - 128:
        return False
    return hashlib.sha256(cpu.mem_read(physical, 128)).hexdigest() == digest


def has_home(pixels):
    # All six 9.1.3 English tiles, excluding clock and status bar.
    return hashlib.sha256(pixels[116 * 1600:398 * 1600]).hexdigest() == HOME_DIGEST


def desktop_pixels(cpu):
    """Read only the known 800x480 RGB565 scanout with window 0 enabled."""
    if (read32(cpu, LCD + 4) != 0x98f9df80 or not read32(cpu, LCD + 0x24) & 1
            or read32(cpu, LCD + 0x104) >> 25 & 15 != 6
            or read32(cpu, LCD + 0x108) >> 8 & 0x1fff != 1600
            or read32(cpu, LCD + 0x10c) != VIDEO):
        return None
    return bytes(cpu.mem_read(VIDEO, 800 * 480 * 2))


def has_logo(pixels):
    # Hash just the central 512x60 banner, independent of clock and icons.
    banner = b"".join(pixels[i * 1600 + 288:i * 1600 + 1312] for i in range(210, 270))
    return hashlib.sha256(banner).hexdigest() == "a3cba524be1e4fa8cf9660b3b0012fd0f98fa868bcf78bc99e5a8357cc152e4a"


class DesktopBoard(StartupBoard):
    """Boot a pinned CE profile. All physical devices stay disconnected."""

    def __init__(self, cpu, stop, disk, view, storage=None, *, profile="desktop"):
        super().__init__(cpu, stop)
        self.services = profile == "services"
        self.launcher = profile == "launcher" or self.services
        self.rom = LAUNCHER_ENTRIES if self.launcher else EXPLORER_ENTRIES
        self.applications = {}
        self.audio = None
        self.view = view
        self.entries = set()
        self.buttons = deque()
        self.sample = None
        self.enabled_irqs = 0
        self.bank0 = 0
        self.irq = None
        self.previous_irq = 84
        self.device_run = 0
        self.usb_deferred = False
        self.serial_wait = 0
        self.com4_wait = 0
        self.frame = None
        self.started = None
        self.taskbar = False
        self.touch_count = 0
        self.last_touch = 0
        self.ticks = 0
        self.progress = None
        rw = uc.UC_PROT_READ | uc.UC_PROT_WRITE
        for page in (0x10100000, 0x10101000, 0x10103000):
            cpu.mem_map(page, 4096, rw)
            cpu.mem_write(page + 0x1c, b"\x60")
        # GPU ID zero leaves 3D disabled. CE draws through the 2D LCD driver.
        for page in (0x10502000, 0x10503000, 0x10600000, 0x10a00000, 0x10a02000,
                     0x11003000, 0x14002000, 0x14003000, 0x14010000,
                     EHCI, EHCI + 4096, EHCI + 8192, LCD):
            cpu.mem_map(page, 4096, rw)
        cpu.mem_map(VIDEO, 0x2800000, rw)  # LCD, MAE, ITE
        cpu.mem_map(0x37800000, 0x8800000, rw)  # EXT pool
        write32(cpu, LCD + 0x48, 4)  # shutdown complete before panel re-init
        # In ULC, plug the stick in after the guest reaches boot status.
        # Explorer continues to see it from the first controller reset.
        self.pending_disk = disk if self.services else None
        self.usb = Host(cpu, None if self.services else disk)
        self.com2 = Transmitter(cpu)
        self.com4 = None
        self.micom = None
        self.checkpoints = {}
        self.nor = None
        self.mmc = MMC(storage) if storage is not None else None
        # 9.1.3 reads bRunExplorer from the bootloader's argument block.
        # This is RAM below the image, never a change to the NK records.
        cpu.mem_write(0xffc94, b"\x00\x00" if self.launcher else b"\x01\x00")
        cpu.hook_add(uc.UC_HOOK_CODE, self.touch, begin=0xc07b24dc, end=0xc07b24dc)
        for pc in self.rom:
            cpu.hook_add(uc.UC_HOOK_CODE, self.entry, begin=pc, end=pc)
        self.files = None
        if storage is not None or disk is not None:
            for pc in APPLICATIONS:
                cpu.hook_add(uc.UC_HOOK_CODE, self.application, begin=pc, end=pc)
            self.files = StartupFiles(cpu, PC_PHYS, self.applications)
        cpu.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, self.devices,
                     begin=0x10600000, end=0x14021fff)

    def enable_micom(self, cpu, mode):
        from micom import Micom, SITES
        self.micom = Micom(mode)
        for pc in SITES:
            cpu.hook_add(uc.UC_HOOK_CODE, self.manager_site, begin=pc, end=pc)
        if mode in BOOT_MODES:
            from nor import SettingsFlash
            self.nor = SettingsFlash(cpu)
            self.com4 = Transmitter(cpu, UART3)
            # UART0 has no Bluetooth peer. Zero would signal a modem event.
            write32(cpu, UART0 + 12, NO_INTERRUPT)

    def manager_site(self, cpu, pc, width, _):
        from micom import SITES
        name, digest = SITES[pc]
        if self.com2.peer is None or name in self.checkpoints or not matches_code(cpu, digest):
            return
        site = {"pc": hex(pc), "rtc_ticks": self.ticks}
        if name == "boot_status":
            self.micom.status_seen = True
        if name == "appmain_return":
            site["result"] = cpu.reg_read(UC_MIPS_REG_V0)
        self.checkpoints[name] = site
        if name == "boot_status" and self.pending_disk is not None:
            self.usb.attach(self.pending_disk)
            self.pending_disk = None

    def run_interactive(self, cpu, entry, budget, stall_seconds=30):
        """Stop an unresponsive guest even when it no longer polls the window."""
        finished = threading.Event()
        step = min(1, stall_seconds / 10)

        def watch():
            # Count short waits. Wall time also passes while the lab is suspended.
            last = waited = 0
            while not finished.wait(step):
                current = self.progress
                waited = waited + step if current is not None and current == last else 0
                last = current
                if waited >= stall_seconds:
                    self.stop.append(f"no guest display refresh for {stall_seconds:g} seconds")
                    cpu.emu_stop()
                    return

        self.progress = self.ticks
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            cpu.emu_start(entry, 0, count=budget)
        finally:
            finished.set()
            watcher.join()

    def entry(self, cpu, pc, width, _):
        address, name = self.rom[pc]
        if cpu.reg_read(PC_PHYS) == address:
            self.entries.add(name)

    def application(self, cpu, pc, width, _):
        name, digest = APPLICATIONS[pc]
        if name in self.applications or not matches_code(cpu, digest):
            return
        self.applications[name] = {"entry": hex(pc), "rtc_ticks": self.ticks}
        if name == "MicomManager.exe" and self.micom:
            self.com2.peer = self.micom
        if self.launcher and name == "UpgradeManager.exe":
            ready = len(self.entries) == len(self.rom)
            if ready and self.services:
                return
            self.stop.append(LAUNCHER if ready else "incomplete ULC startup")
            cpu.emu_stop()

    def psc(self, cpu, access, offset, value):
        if super().psc(cpu, access, offset, value):
            return True
        if offset == 0x18 and access == uc.UC_MEM_READ:
            write32(cpu, 0x10a03018, 0x10)  # SMB master done
        return offset in (0x10, 0x18, 0x1c)

    def devices(self, cpu, access, addr, width, value, _):
        write = access == uc.UC_MEM_WRITE
        if EHCI <= addr < EHCI + 8192:
            self.usb.access(cpu, addr, write, value)
        elif self.audio and i2s.TX <= addr < i2s.TX + 256:
            self.audio.access(cpu, addr, write, value)
        elif self.mmc and (SD <= addr < SD + 4096 or TX <= addr < RX + 256):
            self.mmc.access(cpu, addr, write, value)
        elif not write:
            if addr == 0x10600018:
                # The SD slot has no card. GO produces a response timeout.
                write32(cpu, addr, 0x20000 if read32(cpu, addr + 8) & 1 else 0)
            elif self.audio and addr == i2s.PSC + 0x14:
                # The CE rate switch waits for DR, then SR to fall and rise.
                serial = read32(cpu, i2s.PSC + 4) == 3
                device = serial and bool(read32(cpu, i2s.PSC + 8) & (1 << 26))
                write32(cpu, addr, 0x1200 | int(serial) | (int(device) << 1))
            elif addr in (0x10a02014, 0x10a00014):
                write32(cpu, addr, 0x1203)  # PSC ready, empty FIFOs
            elif 0x14002000 <= addr < 0x14003000 and addr & 255 == 0x14:
                write32(cpu, addr, 1)  # DMA channel halted

    def interrupt(self, cpu, access, addr, value):
        """Share IP2 across RTC, UART1, UART3, touch, USB, SD0 and descriptor DMA."""
        offset = addr - GPIC
        if access == uc.UC_MEM_WRITE:
            if offset == 0x40:
                self.bank0 |= value
            elif offset == 0x50:
                self.bank0 &= ~value
            elif offset == 0x48:
                self.enabled_irqs |= value
            elif offset == 0x58:
                self.enabled_irqs &= ~value
            # Each mask and pending register spans four 32-bit banks.
            ack = False
            if self.irq is not None:
                bank, bit = divmod(self.irq, 32)
                ack = offset in (0x20 + 4 * bank, 0x50 + 4 * bank) and value & (1 << bit)
            if ack or (offset in (0x48, 0x58) and value & (1 << 20)):
                cpu.reg_write(TICKS, PERIOD if self.enabled_irqs & (1 << 20) else 0)
                self.irq = None
        elif offset == 8:
            write32(cpu, addr, 8)
        elif offset == 0x30:
            self.ticks = cpu.reg_read(TICKS)
            if self.ticks % 8 == 0:
                self.usb.poll(cpu)
            if self.ticks % 32 == 0:
                self.refresh(cpu)
            # Preserve short command/DMA sequences. A source that reasserts
            # immediately must yield to the clock. Bound mixed bursts too.
            clock = self.enabled_irqs & (1 << 20)
            usb = ((self.ticks % 4 == 0 or self.usb_deferred)
                   and self.enabled_irqs & (1 << 26) and self.usb.pending & self.usb.enabled)
            serial = self.bank0 & (1 << UART_IRQ) and self.com2.pending
            auxiliary = self.com4 and self.bank0 & (1 << IRQ3) and self.com4.pending
            self.serial_wait = self.serial_wait + 1 if serial else 0
            self.com4_wait = self.com4_wait + 1 if auxiliary else 0
            if clock and (self.device_run >= 3 or (serial and self.previous_irq in (UART_IRQ, 90))):
                self.irq = 84
            elif self.serial_wait >= SERIAL_SLOTS:
                # The mandatory clock above may still take this opportunity.
                self.irq = UART_IRQ
            elif (self.buttons and self.sample is None and self.enabled_irqs & 8
                  and self.ticks >= self.last_touch + 75):
                self.sample = self.buttons.popleft()
                self.last_touch = self.ticks
                self.irq = 67
            # COM4 also competes for a slot. An early return on odd ticks
            # used to hide these ticks from the clock and other devices.
            elif self.com4_wait >= SERIAL_SLOTS:
                self.irq = IRQ3
            elif usb:
                self.irq = 90
            else:
                self.irq = self.mmc.interrupt(cpu, self.enabled_irqs) if self.mmc else 84
                if self.irq == 84 and self.audio and self.audio.ready(cpu, self.enabled_irqs):
                    self.irq = 75
                if self.irq == 84 and serial:
                    self.irq = UART_IRQ
                elif self.irq == 84 and auxiliary and self.ticks & 1:
                    self.irq = IRQ3
                if clock and self.irq == self.previous_irq:
                    self.irq = 84
            if self.irq == 84 and self.audio:
                self.audio.tick(cpu)
            if self.irq == UART_IRQ:
                self.serial_wait = 0
            if self.irq == IRQ3:
                self.com4_wait = 0
            self.usb_deferred = bool(usb and self.irq != 90)
            self.device_run = 0 if self.irq == 84 else self.device_run + 1
            self.previous_irq = self.irq
            write32(cpu, addr, self.irq)

    def touch(self, cpu, pc, width, _):
        # Supply calibrated samples at the touch driver's PDD/MDD boundary,
        # just before its thread consumes the flags and invokes GWES.
        if self.sample is None:
            return
        flags, x, y = self.sample
        physical = cpu.reg_read(TOUCH_PHYS)
        if not (0 < physical < 0x10000000 and (physical & 4095) <= 4096 - 20):
            raise ValueError("unmapped touch sample")
        write32(cpu, physical, flags)
        cpu.mem_write(physical + 12, struct.pack("<II", y * 4, x * 4))
        self.sample = None
        self.touch_count += 1

    def appmain_ready(self):
        # A successful CreateProcessW alone does not establish entry or rendering.
        upgrade = self.applications.get("UpgradeManager.exe")
        manager = self.applications.get("MicomManager.exe")
        app = self.applications.get("AppMain.exe")
        return (upgrade and manager and app
                and upgrade["rtc_ticks"] < manager["rtc_ticks"] < app["rtc_ticks"]
                and self.com2.sent and self.com2.acknowledged and self.com2.received)

    def refresh(self, cpu):
        home = self.micom and self.micom.mode in BOOT_MODES
        if self.launcher and not home:
            manager = self.applications.get("MicomManager.exe")
            if self.services and manager and self.ticks >= manager["rtc_ticks"] + OBSERVE_TICKS:
                upgrade = self.applications.get("UpgradeManager.exe")
                if (upgrade and upgrade["rtc_ticks"] < manager["rtc_ticks"]
                        and self.com2.sent and self.com2.acknowledged):
                    self.stop.append(SERVICES)
                else:
                    self.stop.append("incomplete COM2 or service startup")
                cpu.emu_stop()
            elif self.ticks >= STARTUP_TICKS:
                self.stop.append("ULC launcher startup limit")
                cpu.emu_stop()
            return
        if home:
            ready, match, success, label, settle = self.appmain_ready(), has_home, HOME, "LG home screen", 0
        else:
            ready = self.taskbar and len(self.entries) == len(self.rom)
            match, success, label, settle = has_logo, DESKTOP, "desktop", 1500
        pixels = desktop_pixels(cpu) if ready else None
        if pixels and self.started is None and match(pixels):
            self.started = self.ticks
        if self.started is not None and pixels:
            self.frame = pixels
        if self.view:
            # Time spent by the host reading media is not a guest stall.
            self.progress = None
            if not self.view(self.frame, self.buttons):
                self.stop.append(success if self.frame else f"closed before {label}")
            self.progress = self.ticks
        if not self.stop and self.started is None and self.ticks >= STARTUP_TICKS:
            self.stop.append(f"{label} startup limit")
        elif not self.view and self.frame and self.ticks >= self.started + settle:
            self.stop.append(success)
        if self.stop:
            cpu.emu_stop()

    def report(self):
        booted = len(self.entries) == len(self.rom) if self.launcher else self.frame is not None
        info = {"os_booted": booted, "rtc_ticks": self.ticks, "applications": self.applications,
                "entered": sorted(self.entries), "touch_samples": self.touch_count,
                "explorer_taskbar": self.taskbar, "com2": self.com2.report()}
        if self.mmc:
            info["storage"] = self.mmc.report()
        if self.audio:
            info["guest_audio"] = self.audio.report()
        if self.files:
            info["file_opens"] = list(self.files.results.values())
        if self.micom:
            info["micom"] = {"synthetic": True, "mode": self.micom.mode,
                             "polls": self.micom.polls, "replies": self.micom.replies,
                             "io_status_reads": self.micom.io_status_reads,
                             "periodic_polls": self.micom.periodic_polls,
                             "periodic_acks": self.micom.periodic_acks,
                             "checkpoints": self.checkpoints, "home_ticks": self.started}
        if self.nor:
            info["settings_nor"] = self.nor.report()
        if self.com4:
            info["com4"] = self.com4.report()
        if self.usb.stick:
            info["usb"] = self.usb.stick.report()
            if self.usb.hub:
                info["usb_hub"] = self.usb.hub.report()
        return info
