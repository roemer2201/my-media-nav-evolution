"""Private 9.1.3 LG hub experiment. Observe named mount events, never export paths."""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import unicorn as uc
from unicorn import mips_const as reg
from desktop import HOME, PC_PHYS, TOUCH_PHYS
from hub import Hub
from kernel import Kernel
from media import open_disk
from resume_trace import IMAGES, signature
from storage import open_storage
from usb import Host, Stick


def volume(index):
    return {0: "MD", 1: "MD2"}.get(index, "other")


def mount_event(cpu, index, attached):
    action = {0: "remove", 1: "attach"}.get(cpu.reg_read(attached), "other")
    return volume(cpu.reg_read(index)) + "." + action


def scan_root(cpu):
    # The board's translated sample register points to SP + 0x20.
    # This FindFirstFileW pattern is at FP + 0x250. Stay on that page.
    if cpu.reg_read(reg.UC_MIPS_REG_FP) != cpu.reg_read(reg.UC_MIPS_REG_SP):
        return "unknown"
    base = cpu.reg_read(TOUCH_PHYS)
    if not 0 < base < 0x10000000 or (base & 4095) + 0x230 + 10 > 4096:
        return "unknown"
    prefix = bytes(cpu.mem_read(base + 0x230, 10))
    # The scanner formats "%s\\*.*" using a bare volume name.
    for root in ("MD", "MD2"):
        for lead in ("", "\\"):
            if prefix.startswith(f"{lead}{root}\\".encode("utf-16le")):
                return root
    return "other"


# Record only bounded categories. A post alone does not establish dispatch.
SITES = {
    0x20850: ("queue_read", None),
    0x206c4: ("post", lambda cpu: mount_event(cpu, reg.UC_MIPS_REG_A3, reg.UC_MIPS_REG_A2)),
    0x20cf8: ("dispatch", lambda cpu: mount_event(cpu, reg.UC_MIPS_REG_S0, reg.UC_MIPS_REG_S3)),
    0x20d3c: ("boot_flag", lambda cpu: "zero" if not cpu.reg_read(reg.UC_MIPS_REG_A0) else "set"),
    0x20d90: ("attached", lambda cpu: "zero" if not cpu.reg_read(reg.UC_MIPS_REG_A0) else "set"),
    0x20d54: ("first_start", None),
    0x20e5c: ("later_start", None),
    0x24604: ("path.MD", None),
    0x24628: ("path.MD2", None),
    0x1383c: ("find_first", scan_root),
    0x13da4: ("find_next", None),
    0x13c98: ("track", None),
    0x1f324: ("index_complete", None),
}


class MountTrace:
    def __init__(self, mgrusb):
        if hashlib.sha256(mgrusb).hexdigest() != IMAGES["MgrUSB"][0]:
            raise ValueError("unsupported MgrUSB.exe for mount observation")
        self.code = {pc: signature(mgrusb, pc) for pc in SITES}
        self.counts = {}

    def attach(self, cpu, board):
        for pc in self.code:
            cpu.hook_add(uc.UC_HOOK_CODE, self.observe, board, begin=pc, end=pc)

    def observe(self, cpu, pc, width, board):
        code = self.code[pc]
        physical = cpu.reg_read(PC_PHYS)
        if not 0 < physical < 0x10000000 or (physical & 4095) + len(code) > 4096:
            return
        if bytes(cpu.mem_read(physical, len(code))) != code:
            return
        label, read = SITES[pc]
        if read:
            label += "." + read(cpu)
        item = self.counts.setdefault(label, {"count": 0, "first_tick": board.ticks})
        item["count"] += 1
        item["last_tick"] = board.ticks

    def report(self, board):
        return self.counts


def compare(card, image, first, second):
    observer = MountTrace((card / "System/MgrUSB.exe").read_bytes())
    frames = 0

    def view(pixels, buttons):
        nonlocal frames
        if pixels:
            frames += 1
        return frames < 2650

    original = Host.attach

    def attach(host, disk):
        original(host, disk)
        host.hub = Hub([host.stick, Stick(right, "09130002")])

    with open_storage(image) as storage, open_disk(first) as left, open_disk(second) as right, \
            patch.object(Host, "attach", attach):
        result = Kernel((card / "NK.bin").read_bytes()).trace(
            2_200_000_000, target="services", storage=storage, micom="boot-poll",
            view=view, disk=left, audio=lambda rate, pcm: None, resume_trace=observer)
    return summarize(result)


def summarize(result):
    hub = result.get("usb_hub", {})
    ports = hub.get("ports", [])
    if (result["stop"] != HOME or "bus_fault" in result or result["touch_samples"]
            or not hub.get("configured") or len(ports) != 2
            or not all(p["configured"] and p["read_only"] and p["sectors_read"] for p in ports)):
        raise ValueError("incomplete read-only LG hub boot")
    return {"ticks": result["rtc_ticks"], "port_reads": [p["sectors_read"] for p in ports],
            "observations": result["lg_resume_trace"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"]),
                             Path(os.environ["MEDIANAV_LAB_TEST_STORAGE"]),
                             args.first, args.second), indent=2))
