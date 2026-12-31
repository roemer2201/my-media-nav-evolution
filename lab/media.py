"""512-byte USB media with optional session-only writes. Never mount guest filesystems on the host."""

import mmap
import os
import re
import stat
import struct
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path, PurePosixPath

SECTOR = 512
MIB = 1024 * 1024


def valid_leaf(name):
    return bool(name and not name.endswith((" ", "."))
                and not re.search(r'[\x00-\x1f"*/:<>?\\|]', name)
                and len(name.encode("utf-16le")) <= 510)


def fat32(boot, sectors):
    """Check the BPB and bounds before passing a volume to the guest."""
    if len(boot) != SECTOR or boot[510:] != b"\x55\xaa":
        return False
    size, cluster, reserved, fats, roots, small, _, fat16 = struct.unpack_from("<HBHBHHBH", boot, 11)
    total, length = struct.unpack_from("<II", boot, 32)
    root, = struct.unpack_from("<I", boot, 44)
    if (size != SECTOR or not cluster or cluster > 128 or cluster & (cluster - 1)
            or not reserved or fats not in (1, 2) or roots or small or fat16 or total > sectors):
        return False
    clusters = (total - reserved - fats * length) // cluster
    return 65525 <= clusters < 0xffffff5 and 2 <= root < clusters + 2 <= length * 128


def private_map(stream):
    """Map a file for private writes without reserving memory for its full size."""
    # Python names the Linux flag since 3.13.
    flags = mmap.MAP_PRIVATE | getattr(mmap, "MAP_NORESERVE", 0x4000)
    return mmap.mmap(stream.fileno(), 0, flags=flags, prot=mmap.PROT_READ | mmap.PROT_WRITE)


class Disk:
    def __init__(self, stream):
        self.stream = stream
        self._private = None
        self.write_audit = None
        length = os.fstat(stream.fileno()).st_size
        self.sectors = length // SECTOR
        if length % SECTOR or not 0 < self.sectors <= 0xffffffff:
            raise ValueError("expected a whole number of 512-byte sectors")
        boot = self.read(0, 1)
        if fat32(boot, self.sectors):
            self.partition = 0
            return
        if boot[510:] == b"\x55\xaa":
            for entry in range(446, 510, 16):
                kind, start, count = struct.unpack_from("<B3xII", boot, entry + 4)
                if (kind in (0x0b, 0x0c) and start and start + count <= self.sectors
                        and fat32(self.read(start, 1), count)):
                    self.partition = start
                    return
        raise ValueError("expected FAT32 volume or MBR with a FAT32 primary partition")

    @property
    def writable(self):
        return self._private is not None

    def write(self, start, data):
        if not self.writable:
            raise ValueError("read-only USB disk")
        count, tail = divmod(len(data), SECTOR)
        if tail or not (0 < count <= 65535 and 0 <= start <= self.sectors - count):
            raise ValueError("USB write outside image or incomplete sector")
        self._private[start * SECTOR:(start + count) * SECTOR] = data
        if self.write_audit is not None:
            self.write_audit.record(start, count)

    def read(self, start, count):
        if not (0 <= count <= 65535 and 0 <= start <= self.sectors - count):
            raise ValueError("USB read outside image")
        if self.writable:
            return self._private[start * SECTOR:(start + count) * SECTOR]
        self.stream.seek(start * SECTOR)
        data = self.stream.read(count * SECTOR)
        if len(data) != count * SECTOR:
            raise ValueError("short USB image read")
        return data


_space_lock = threading.Lock()
_space_threads = threading.local()
_space_users = 0


@contextmanager
def keep_spaces():
    """Only ISO writers need long entries for spaced short names.

    pyfatfs drops spaces from the alias but refuses the long entry.
    Share one wrapper across overlapping conversions, including nested
    callbacks. Other threads still use the original validation rules.
    """
    from pyfatfs.EightDotThree import EightDotThree
    global _space_users, _space_original
    with _space_lock:
        if not _space_users:
            _space_original = vars(EightDotThree)["is_8dot3_conform"]
            original = EightDotThree.is_8dot3_conform

            def conform(entry_name, *args, **kwargs):
                if getattr(_space_threads, "depth", 0) and " " in entry_name:
                    return False
                return original(entry_name, *args, **kwargs)

            EightDotThree.is_8dot3_conform = staticmethod(conform)
        _space_users += 1
        _space_threads.depth = getattr(_space_threads, "depth", 0) + 1
    try:
        yield EightDotThree.is_8dot3_conform
    finally:
        with _space_lock:
            _space_threads.depth -= 1
            _space_users -= 1
            if not _space_users:
                EightDotThree.is_8dot3_conform = _space_original


def convert_iso(source, target, progress=None):
    """Project an ISO 9660/Joliet data disc into a private, disposable FAT32 image."""
    import pycdlib
    from fs.errors import FSError
    from pyfatfs.PyFat import PyFat
    from pyfatfs.PyFatFS import PyFatFS
    from pyfatfs._exceptions import PyFATException

    iso = pycdlib.PyCdlib()
    opened = False
    try:
        if progress:
            progress("Scanning ISO directory tree")
        iso.open_fp(source)
        opened = True
        name = "joliet_path" if iso.has_joliet() else "iso_path"
        entries = []
        seen = set()
        size = 64 * MIB
        for parent, directories, files in iso.walk(**{name: "/"}):
            for folder, children in ((True, directories), (False, files)):
                for child in children:
                    src = str(PurePosixPath(parent, child))
                    # Joliet names can carry a version suffix such as ";1" as well.
                    leaf = child if folder else re.sub(r";[0-9]+$", "", child).rstrip(".")
                    path = str(PurePosixPath(parent, leaf))
                    if not valid_leaf(leaf) or ".." in PurePosixPath(path).parts or path.casefold() in seen:
                        raise ValueError(f"invalid or ambiguous FAT name in disc image: {path!r}")
                    seen.add(path.casefold())
                    length = 0 if folder else iso.get_record(**{name: src}).get_data_length()
                    size += length + 16384
                    if length >= 2**32 or size > 30 * 1024 * MIB or len(entries) >= 100000:
                        raise ValueError("disc exceeds temporary FAT32 image limits")
                    entries.append((folder, path, src))
        if not entries:
            raise ValueError("no ISO 9660 files or directories found")
        total = len(entries)
        if progress:
            progress(f"Converting ISO to FAT32 (0/{total} entries)")
        last = time.monotonic()
        target.touch(exist_ok=False)
        volume = PyFat()
        volume.mkfs(str(target), PyFat.FAT_TYPE_FAT32, size=(size + size // 32 + 511) & ~511,
                    label="MEDIANAV", volume_id=0x913)
        volume.close()
        with keep_spaces() as conform, PyFatFS(str(target)) as fs:
            # In each folder, first add the names that are their own short name.
            # A generated short name could otherwise take the place of one.
            entries.sort(key=lambda item: (item[1].count("/"), not conform(PurePosixPath(item[1]).name)))
            for done, (folder, path, src) in enumerate(entries, 1):
                if folder:
                    fs.makedir(path)
                else:
                    with fs.openbin(path, "x") as stream:
                        iso.get_file_from_iso_fp(stream, **{name: src}, blocksize=1024 * 1024)
                if progress and done < total and time.monotonic() - last >= 1:
                    progress(f"Converting ISO to FAT32 ({done}/{total} entries)")
                    last = time.monotonic()
        if progress:
            progress(f"Converted ISO to FAT32 ({total}/{total} entries)")
    except (pycdlib.pycdlibexception.PyCdlibException, FSError, PyFATException) as exc:
        raise ValueError(f"cannot convert data ISO to FAT32: {exc}") from exc
    finally:
        if opened:
            iso.close()


@contextmanager
def open_disk(path, *, progress=None, session_writes=False, write_regions=False):
    if write_regions and (path is None or not session_writes):
        raise ValueError("USB write region audit requires a private writable disk")
    if path is None:
        yield None
        return
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("USB input must be a regular image file")
    with ExitStack() as stack:
        source = stack.enter_context(path.open("rb"))
        if path.suffix.lower() == ".iso":
            directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="medianav-usb-"))
            temp = Path(directory) / "stick.img"
            convert_iso(source, temp, progress)
            source = stack.enter_context(temp.open("rb"))
        disk = Disk(source)
        if session_writes:
            disk._private = stack.enter_context(private_map(source))
        if write_regions:
            from fat_audit import WriteAudit
            disk.write_audit = WriteAudit(disk)
        yield disk
