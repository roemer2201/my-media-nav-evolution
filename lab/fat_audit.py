"""Opt-in counts of USB writes by FAT32 region; never record names or file data."""
import struct
from collections import Counter

from media import SECTOR, fat32

MAX_TRACKED = 1 << 20
MAX_DIRECTORY_CLUSTERS = 4096


class WriteAudit:
    def __init__(self, disk):
        self.disk = disk
        self.partition = disk.partition
        boot = disk.read(self.partition, 1)
        if not fat32(boot, disk.sectors - self.partition):
            raise ValueError("invalid FAT32 layout for write audit")
        self.spc, self.reserved, self.fats = struct.unpack_from("<BHB", boot, 13)
        self.total, self.fat_size = struct.unpack_from("<II", boot, 32)
        self.flags, = struct.unpack_from("<H", boot, 40)
        self.root, = struct.unpack_from("<I", boot, 44)
        active = self.flags & 15 if self.flags & 0x80 else 0
        if active >= self.fats:
            raise ValueError("invalid active FAT for write audit")
        self.fat_base = self.partition + self.reserved
        self.active_fat = self.fat_base + active * self.fat_size
        self.data_base = self.fat_base + self.fats * self.fat_size
        self.layout_bytes = boot[11:52]
        self.end = self.partition + self.total
        self.clusters = (self.end - self.data_base) // self.spc
        self.writes = Counter()
        self.region_counts = Counter()
        self.sectors = 0

    def record(self, start, count):
        """Called only after a complete private write. Keep diagnostics bounded."""
        self.sectors += count
        for sector in range(start, start + count):
            if sector in self.writes or len(self.writes) < MAX_TRACKED:
                self.writes[sector] += 1
            else:
                self.region_counts["untracked"] += 1

    def directories(self):
        """Follow reachable directory chains, inspecting only FAT/dir metadata."""
        fat = {}
        visited = set()
        todo = [self.root]
        result = set()
        complete = True
        while todo:
            cluster = todo.pop()
            end_of_entries = False
            while 2 <= cluster < self.clusters + 2 and cluster not in visited:
                if len(visited) >= MAX_DIRECTORY_CLUSTERS:
                    return result, False
                visited.add(cluster)
                lba = self.data_base + (cluster - 2) * self.spc
                result.update(range(lba, lba + self.spc))
                data = b"" if end_of_entries else self.disk.read(lba, self.spc)
                for offset in range(0, len(data), 32):
                    # Only attributes, entry marker and child start cluster are needed.
                    if data[offset] == 0:
                        end_of_entries = True
                        break
                    if data[offset] in (0xe5, 0x2e) or data[offset + 11] & 0x18 != 0x10:
                        continue
                    child = ((struct.unpack_from("<H", data, offset + 20)[0] & 0xfff) << 16
                             | struct.unpack_from("<H", data, offset + 26)[0])
                    if 2 <= child < self.clusters + 2:
                        if child not in visited and child not in todo:
                            if len(todo) >= MAX_DIRECTORY_CLUSTERS:
                                complete = False
                            else:
                                todo.append(child)
                    else:
                        complete = False
                sector, offset = divmod(cluster * 4, SECTOR)
                if sector >= self.fat_size:
                    complete = False
                    break
                if sector not in fat:
                    fat[sector] = self.disk.read(self.active_fat + sector, 1)
                cluster = struct.unpack_from("<I", fat[sector], offset)[0] & 0xfffffff
                if cluster >= 0xffffff8:
                    break
                if cluster in visited or not 2 <= cluster < self.clusters + 2:
                    complete = False
                    break
        return result, complete

    def report(self):
        """Classify against directories reachable at sampling time, not write time."""
        unchanged = self.disk.read(self.partition, 1)[11:52] == self.layout_bytes
        directories, complete = self.directories() if unchanged else (set(), False)
        counts = self.region_counts.copy()
        unique = Counter()
        for sector, n in self.writes.items():
            if not self.partition <= sector < self.end:
                kind = "outside_volume"
            elif sector < self.fat_base:
                kind = "reserved"
            elif sector < self.data_base:
                kind = "fat_" + str(1 + (sector - self.fat_base) // self.fat_size)
            elif sector in directories:
                kind = "directory"
            else:
                kind = "data_or_unidentified"
            counts[kind] += n
            unique[kind] += 1
        return {"sectors_by_region": dict(counts), "tracked_distinct_by_region": dict(unique),
                "sectors_written": self.sectors, "directory_scan_complete": complete, "initial_layout_unchanged": unchanged,
                "directory_classification": "reachable_at_sample", "tracked_distinct": len(self.writes)}
