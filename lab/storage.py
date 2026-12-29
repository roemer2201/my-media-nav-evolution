"""Build four FAT32 volumes for the CE lab and open an image with private writes."""

import mmap
import os
import shutil
import stat
import struct
import tempfile
from contextlib import contextmanager
from pathlib import Path

from media import MIB, SECTOR, fat32, valid_leaf

# Synthetic high-capacity MMC. Leave unused space sparse. The four test
# volumes are sized for the update, not a reconstruction of the car's disk.
CAPACITY = 4096 * MIB
VOLUMES = {"Storage Card": 384, "Storage Card2": 64, "Storage Card3": 64, "Storage Card4": 384}


def partitions(image):
    if len(image) != CAPACITY or image[510:512] != b"\x55\xaa":
        raise ValueError("expected a 4 GiB lab image with an MBR")
    bounds = []
    end = 1
    for i in range(4):
        kind, start, count = struct.unpack_from("<B3xII", image, 450 + 16 * i)
        offset = start * SECTOR
        if (kind not in (11, 12) or start < end or start + count > CAPACITY // SECTOR
                or not fat32(image[offset:offset + SECTOR], count)):
            raise ValueError(f"invalid internal FAT32 partition {i + 1}")
        end = start + count
        bounds.append((start, end))
    return bounds


@contextmanager
def open_storage(path):
    if path is None:
        yield None
        return
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size != CAPACITY:
        raise ValueError("expected a regular 4 GiB lab storage image")
    # Private pages without a 4 GiB memory reservation. Python names the Linux flag since 3.13.
    flags = mmap.MAP_PRIVATE | getattr(mmap, "MAP_NORESERVE", 0x4000)
    with path.open("rb") as source, mmap.mmap(source.fileno(), 0, flags=flags,
                                              prot=mmap.PROT_READ | mmap.PROT_WRITE) as image:
        partitions(image)
        yield image


def populate(volume, folder, prefix=""):
    """Copy only regular files from this volume. Preserve empty directories."""
    seen = set()
    count = 0
    for entry in sorted(folder.iterdir()):
        name = entry.name
        target = prefix + "/" + name
        if not valid_leaf(name) or name.casefold() in seen:
            raise ValueError(f"invalid or ambiguous FAT name: {entry}")
        seen.add(name.casefold())
        mode = entry.lstat().st_mode
        if stat.S_ISDIR(mode):
            volume.makedir(target)
            count += populate(volume, entry, target)
        elif stat.S_ISREG(mode):
            if volume.exists(target):
                raise ValueError(f"FAT short name collision: {entry}")
            with entry.open("rb") as src, volume.openbin(target, "x") as dst:
                shutil.copyfileobj(src, dst, MIB)
            count += 1
        else:
            raise ValueError(f"unsupported storage entry: {entry}")
    return count


def finish_partition(path, offset, size):
    """Check the volume boundary and update both FAT32 boot and FSInfo copies."""
    # pyfatfs may allocate the FAT's padding entries. At this point only
    # this partition and its predecessors exist in the private staging file.
    if path.stat().st_size > offset + size:
        raise ValueError("data exceeds the partition capacity")
    with path.open("r+b") as stream:
        stream.seek(offset)
        boot = stream.read(SECTOR)
        cluster, reserved, fats = struct.unpack_from("<BHB", boot, 13)
        total, length = struct.unpack_from("<II", boot, 32)
        info, backup = struct.unpack_from("<HH", boot, 48)
        clusters = (total - reserved - fats * length) // cluster
        stream.seek(offset + reserved * SECTOR + 8)
        free, hint = 0, 0xffffffff
        for number, (entry,) in enumerate(struct.iter_unpack("<I", stream.read(4 * clusters)), 2):
            if not entry & 0xfffffff:
                if not free:
                    hint = number
                free += 1
        for sector in (0, backup):
            stream.seek(offset + sector * SECTOR + 28)
            stream.write(struct.pack("<I", offset // SECTOR))
            stream.seek(offset + (sector + info) * SECTOR + 488)
            stream.write(struct.pack("<II", free, hint))


def build_storage(root, output):
    """Format a private sparse file, then publish the finished image exclusively."""
    from fs.errors import FSError
    from pyfatfs.PyFat import PyFat
    from pyfatfs.PyFatFS import PyFatFS
    from pyfatfs._exceptions import PyFATException

    if os.path.lexists(output) or not output.parent.is_dir():
        raise ValueError("--output must be a new file in an existing directory")
    if not root.is_dir() or not any((root / key).is_dir() for key in VOLUMES):
        raise ValueError("expected a directory containing at least one Storage Card folder")
    for key in VOLUMES:
        folder = root / key
        if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
            raise ValueError(f"expected a real directory: {folder}")
        if folder.resolve() in output.resolve().parents:
            raise ValueError("place the image outside the input volumes")

    header = bytearray(SECTOR)
    header[510:] = b"\x55\xaa"
    start = MIB // SECTOR
    files = {}
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        path = Path(tmp) / "internal.img"
        path.touch(mode=0o600)
        for i, (name, size) in enumerate(VOLUMES.items()):
            length = size * MIB // SECTOR
            offset = start * SECTOR
            struct.pack_into("<B3sB3sII", header, 446 + i * 16, 0, b"\xfe\xff\xff",
                             12, b"\xfe\xff\xff", start, length)
            try:
                fs = PyFat(offset=offset)
                fs.mkfs(str(path), 32, size=size * MIB, label=f"MEDIA{i + 1}", volume_id=0x9131+i)
                fs.close()
                with PyFatFS(str(path), offset=offset) as volume:
                    files[name] = populate(volume, root / name) if (root / name).is_dir() else 0
                finish_partition(path, offset, size * MIB)
            except (FSError, PyFATException, ValueError) as exc:
                raise ValueError(f"cannot build {name}: {exc}") from exc
            start += length
        with path.open("r+b") as stream:
            stream.truncate(CAPACITY)
            stream.write(header)
        with open_storage(path):
            pass
        os.link(path, output)
    return {"created": str(output), "files": files, "bytes": CAPACITY}
