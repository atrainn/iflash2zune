#!/usr/bin/env python3
"""
Write a Zune-compatible MBR + two minimal FAT32 partitions to a microSD card.

Why: Draco EBoot's OEMPlatformInit only shows the "Error 5" screen if either
(a) InitializeDiskDrive() fails (ATA controller / IDENTIFY / SET MULTIPLE / MBR
read), or (b) FormatHardDrive() fails.  If the card has a Windows MBR, EBoot's
IsGoodMBR() returns 0x20 and forces a full format before booting recovery.
Pre-creating the exact MBR/BPB layout EBoot expects makes IsGoodMBR() return 0,
skipping FormatHardDrive() entirely and letting EBoot proceed to recovery
("Connect Zune to your PC") if disk initialization itself works.

Layout (from Draco EBoot IsGoodMBR / CreatePartition / ATAFormatVolume):
  MBR sector 0: bytes 0..2 = E9 FD FF, signature 55 AA
    partition 0: start LBA 64,      307200 sectors (150 MiB), type 0x0B
    partition 1: start LBA 307264,  rest of card,            type 0x0B
  Partition 0 BPB: 512 B/sector, 4 sectors/cluster,  reserved=32, 2 FATs
  Partition 1 BPB: 512 B/sector, 64 sectors/cluster, reserved=32, 2 FATs
  Both BPBs must have jump byte 0xEB, extended signature byte 0x29 at 0x42,
  "FAT32   " at 0x52, version 0 at 0x2A, total-sectors-32 equal to the MBR
  partition entry size.

Only metadata (MBR, VBRs, FSInfo, FATs, empty root directories) is rewritten;
the rest of the card is not zeroed.  THIS DESTROYS THE EXISTING MBR/FILESYSTEM
ON THE TARGET DISK - back up any data first.

Usage:
  python tools/prepare_zune_card.py 4                 # Windows physical disk 4 (dry run)
  python tools/prepare_zune_card.py 4 --write --yes   # actually write (Admin PowerShell)
  sudo python3 tools/prepare_zune_card.py /dev/sdX --write --yes
  python3 tools/prepare_zune_card.py disk.img --write --yes   # test on an image file
"""

import argparse
import ctypes
import os
import struct
import sys

SECTOR = 512
P0_START = 64
P0_SECTORS = 307200
P1_START = 307264
RESERVED = 32
NFATS = 2
P0_SPC = 4
P1_SPC = 64


def fat32_params(total_sectors, spc, reserved=RESERVED, nfats=NFATS):
    """Return (fat_sectors, cluster_count) for a FAT32 partition."""
    fat_sectors = 1
    for _ in range(64):
        data_sectors = total_sectors - reserved - nfats * fat_sectors
        if data_sectors <= 0:
            raise ValueError(f"partition too small: {total_sectors} sectors")
        clusters = data_sectors // spc
        needed = ((clusters + 2) * 4 + SECTOR - 1) // SECTOR
        if needed == fat_sectors:
            return fat_sectors, clusters
        fat_sectors = max(needed, fat_sectors + 1) if needed > fat_sectors else needed
    raise ValueError("could not converge on FAT size")


def chs(lba):
    heads, spt = 255, 63
    c = lba // (heads * spt)
    h = (lba // spt) % heads
    s = lba % spt + 1
    if c > 1023:
        return b"\xfe\xff\xff"
    return bytes((h, (s & 0x3F) | ((c >> 2) & 0xC0), c & 0xFF))


def make_mbr(total_sectors):
    mbr = bytearray(b"\xff" * SECTOR)
    mbr[0:3] = b"\xe9\xfd\xff"
    mbr[0x1BE:0x1FE] = b"\x00" * 64
    p1_sectors = total_sectors - P1_START
    entries = ((P0_START, P0_SECTORS), (P1_START, p1_sectors))
    for i, (start, count) in enumerate(entries):
        off = 0x1BE + i * 16
        last = start + count - 1
        mbr[off] = 0x00
        mbr[off + 1:off + 4] = chs(start)
        mbr[off + 4] = 0x0B
        mbr[off + 5:off + 8] = chs(last)
        mbr[off + 8:off + 12] = struct.pack("<I", start)
        mbr[off + 12:off + 16] = struct.pack("<I", count)
    mbr[0x1FE:0x200] = b"\x55\xaa"
    return bytes(mbr)


def make_boot_sector(total_sectors, spc, fatsz, volid, spt, heads, bkboot=6):
    bs = bytearray(SECTOR)
    bs[0:3] = b"\xeb\xfe\x90"
    bs[3:11] = b"MSWIN4.1"
    struct.pack_into("<H", bs, 0x0B, SECTOR)
    bs[0x0D] = spc
    struct.pack_into("<H", bs, 0x0E, RESERVED)
    bs[0x10] = NFATS
    struct.pack_into("<H", bs, 0x11, 0)
    struct.pack_into("<H", bs, 0x13, 0)
    bs[0x15] = 0xF8
    struct.pack_into("<H", bs, 0x16, 0)
    struct.pack_into("<H", bs, 0x18, spt)
    struct.pack_into("<H", bs, 0x1A, heads)
    struct.pack_into("<I", bs, 0x1C, 0)
    struct.pack_into("<I", bs, 0x20, total_sectors)
    struct.pack_into("<I", bs, 0x24, fatsz)
    struct.pack_into("<H", bs, 0x28, 0)
    struct.pack_into("<H", bs, 0x2A, 0)
    struct.pack_into("<I", bs, 0x2C, 2)
    struct.pack_into("<H", bs, 0x30, 1)
    struct.pack_into("<H", bs, 0x32, bkboot)
    bs[0x40] = 0x80
    bs[0x42] = 0x29
    struct.pack_into("<I", bs, 0x43, volid)
    bs[0x47:0x52] = b"NO NAME    "
    bs[0x52:0x5A] = b"FAT32   "
    bs[0x1FE:0x200] = b"\x55\xaa"
    return bytes(bs)


def make_fsinfo(free_clusters):
    fs = bytearray(SECTOR)
    struct.pack_into("<I", fs, 0, 0x41615252)
    struct.pack_into("<I", fs, 0x1E4, 0x61417272)
    struct.pack_into("<I", fs, 0x1E8, free_clusters)
    struct.pack_into("<I", fs, 0x1EC, 3)
    struct.pack_into("<I", fs, 0x1FC, 0xAA550000)
    return bytes(fs)


def first_fat_sector():
    fs = bytearray(SECTOR)
    struct.pack_into("<III", fs, 0, 0x0FFFFFF8, 0x0FFFFFFF, 0x0FFFFFFF)
    return bytes(fs)


def init_win32():
    """Set 64-bit-safe ctypes signatures for kernel32 calls."""
    k = ctypes.windll.kernel32
    k.CreateFileW.argtypes = [
        ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
    ]
    k.CreateFileW.restype = ctypes.c_void_p
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    k.CloseHandle.restype = ctypes.c_int
    k.DeviceIoControl.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32,
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p,
    ]
    k.DeviceIoControl.restype = ctypes.c_int
    k.GetLastError.restype = ctypes.c_uint32
    k.FindFirstVolumeW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32]
    k.FindFirstVolumeW.restype = ctypes.c_void_p
    k.FindNextVolumeW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]
    k.FindNextVolumeW.restype = ctypes.c_int
    k.FindVolumeClose.argtypes = [ctypes.c_void_p]
    k.FindVolumeClose.restype = ctypes.c_int
    k.SetFilePointerEx.argtypes = [
        ctypes.c_void_p, ctypes.c_longlong, ctypes.c_void_p, ctypes.c_uint,
    ]
    k.SetFilePointerEx.restype = ctypes.c_int
    k.WriteFile.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
        ctypes.c_void_p, ctypes.c_void_p,
    ]
    k.WriteFile.restype = ctypes.c_int
    k.FlushFileBuffers.argtypes = [ctypes.c_void_p]
    k.FlushFileBuffers.restype = ctypes.c_int


class RawDisk:
    def __init__(self, target, write_enabled=False):
        self.path = target
        self.fh = None
        self.win_handle = None
        self.volume_handles = []
        if os.name == "nt":
            if target.isdigit():
                self.path = f"\\\\.\\PhysicalDrive{target}"
                if write_enabled:
                    self._dismount_disk_volumes(int(target))
            self._open_win(write_enabled=write_enabled)

    def _dismount_disk_volumes(self, disk_number):
        """Lock and dismount volumes on the target disk so raw sector writes stick."""
        init_win32()
        kernel32 = ctypes.windll.kernel32
        GENERIC_READ = 0x80000000
        GENERIC_WRITE = 0x40000000
        FILE_SHARE_READ = 1
        FILE_SHARE_WRITE = 2
        OPEN_EXISTING = 3
        FSCTL_LOCK_VOLUME = 0x00090018
        FSCTL_DISMOUNT_VOLUME = 0x00090020
        IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS = 0x00560000
        INVALID = (None, 0, -1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF)

        class DISK_EXTENT(ctypes.Structure):
            _fields_ = [
                ("DiskNumber", ctypes.c_uint32),
                ("StartingOffset", ctypes.c_int64),
                ("ExtentLength", ctypes.c_int64),
            ]

        class VOLUME_DISK_EXTENTS(ctypes.Structure):
            _fields_ = [
                ("NumberOfDiskExtents", ctypes.c_uint32),
                ("Extents", DISK_EXTENT * 8),
            ]

        buf = ctypes.create_unicode_buffer(1024)
        find_handle = kernel32.FindFirstVolumeW(buf, len(buf))
        if find_handle in INVALID:
            return
        try:
            while True:
                vol_path = buf.value
                vh = kernel32.CreateFileW(
                    vol_path, GENERIC_READ | GENERIC_WRITE,
                    FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, 0, None
                )
                if vh not in INVALID:
                    ext = VOLUME_DISK_EXTENTS()
                    returned = ctypes.c_uint32(0)
                    ok = kernel32.DeviceIoControl(
                        vh, IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS, None, 0,
                        ctypes.byref(ext), ctypes.sizeof(ext), ctypes.byref(returned), None
                    )
                    matches = ok and any(
                        ext.Extents[i].DiskNumber == disk_number
                        for i in range(min(ext.NumberOfDiskExtents, 8))
                    )
                    if matches:
                        locked = kernel32.DeviceIoControl(
                            vh, FSCTL_LOCK_VOLUME, None, 0, None, 0, ctypes.byref(returned), None
                        )
                        dismounted = kernel32.DeviceIoControl(
                            vh, FSCTL_DISMOUNT_VOLUME, None, 0, None, 0, ctypes.byref(returned), None
                        )
                        print(f"Volume {vol_path}: lock={'ok' if locked else 'failed'}, "
                              f"dismount={'ok' if dismounted else 'failed'}")
                        self.volume_handles.append(vh)
                    else:
                        kernel32.CloseHandle(vh)
                if not kernel32.FindNextVolumeW(find_handle, buf, len(buf)):
                    break
        finally:
            kernel32.FindVolumeClose(find_handle)

    def _open_win(self, write_enabled=False):
        init_win32()
        GENERIC_READ = 0x80000000
        GENERIC_WRITE = 0x40000000
        FILE_SHARE_READ = 1
        FILE_SHARE_WRITE = 2
        OPEN_EXISTING = 3
        access = GENERIC_READ | (GENERIC_WRITE if write_enabled else 0)
        handle = ctypes.windll.kernel32.CreateFileW(
            self.path, access, FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, 0, None
        )
        if handle in (None, 0, -1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
            err = ctypes.windll.kernel32.GetLastError()
            raise OSError(
                f"CreateFileW({self.path}) failed (Win32 error {err}) — run as Administrator, "
                "close Explorer/disk tools, and make sure no volumes on the disk are mounted"
            )
        self.win_handle = handle

    def close(self):
        if self.win_handle is not None:
            ctypes.windll.kernel32.CloseHandle(self.win_handle)
            self.win_handle = None
        for vh in self.volume_handles:
            ctypes.windll.kernel32.CloseHandle(vh)
        self.volume_handles = []
        if self.fh is not None:
            self.fh.close()
            self.fh = None

    def size_bytes(self):
        if os.name == "nt":
            class GET_LENGTH_INFORMATION(ctypes.Structure):
                _fields_ = [("Length", ctypes.c_longlong)]
            out = GET_LENGTH_INFORMATION()
            chunk = ctypes.c_uint32(0)
            IOCTL_DISK_GET_LENGTH_INFO = 0x0007405C
            ok = ctypes.windll.kernel32.DeviceIoControl(
                self.win_handle, IOCTL_DISK_GET_LENGTH_INFO, None, 0,
                ctypes.byref(out), ctypes.sizeof(out), ctypes.byref(chunk), None
            )
            if ok:
                return out.Length
            if os.path.isfile(self.path):
                return os.path.getsize(self.path)
            err = ctypes.windll.kernel32.GetLastError()
            raise OSError(f"IOCTL_DISK_GET_LENGTH_INFO failed (Win32 error {err})")
        fd = os.open(self.path, os.O_RDONLY)
        try:
            import fcntl
            BLKGETSIZE64 = 0x80081272
            buf = fcntl.ioctl(fd, BLKGETSIZE64, b"\x00" * 8)
            return struct.unpack("<Q", buf)[0]
        except OSError:
            try:
                return os.lseek(fd, 0, os.SEEK_END)
            except OSError:
                return os.path.getsize(self.path)
        finally:
            os.close(fd)

    def write_at(self, offset, data):
        if os.name == "nt":
            init_win32()
            if not ctypes.windll.kernel32.SetFilePointerEx(self.win_handle, offset, None, 0):
                err = ctypes.windll.kernel32.GetLastError()
                raise OSError(f"SetFilePointerEx failed (Win32 error {err})")
            buf = ctypes.create_string_buffer(data, len(data))
            done = ctypes.c_uint32(0)
            if not ctypes.windll.kernel32.WriteFile(
                self.win_handle, buf, len(data), ctypes.byref(done), None
            ):
                err = ctypes.windll.kernel32.GetLastError()
                raise OSError(f"WriteFile failed (Win32 error {err})")
            if done.value != len(data):
                raise OSError(f"Short write: {done.value} of {len(data)} bytes")
            return
        if self.fh is None:
            self.fh = open(self.path, "r+b", buffering=0)
        self.fh.seek(offset)
        self.fh.write(data)

    def flush(self):
        if os.name == "nt":
            ctypes.windll.kernel32.FlushFileBuffers(self.win_handle)
        elif self.fh is not None:
            os.fsync(self.fh.fileno())


def write_zeros(disk, offset, length):
    chunk = b"\x00" * (1024 * 1024)
    left = length
    pos = offset
    while left:
        n = min(left, len(chunk))
        disk.write_at(pos, chunk[:n])
        pos += n
        left -= n


def write_partition(disk, start_lba, total_sectors, spc, volid, spt, heads, write):
    fatsz, clusters = fat32_params(total_sectors, spc)
    base = start_lba * SECTOR
    bs = make_boot_sector(total_sectors, spc, fatsz, volid, spt, heads)
    fsinfo = make_fsinfo(max(clusters - 1, 0))
    fat0 = first_fat_sector()
    fat_off = base + RESERVED * SECTOR
    fat_len = NFATS * fatsz * SECTOR
    root_off = fat_off + fat_len
    root_len = spc * SECTOR

    print(f"  Partition @ LBA {start_lba}: {total_sectors} sectors "
          f"({total_sectors * SECTOR / (1024**3):.2f} GiB), {spc} sectors/cluster, "
          f"{clusters} clusters, {fatsz} FAT sectors each")
    if not write:
        return
    # Zero the reserved area then write VBR, FSInfo, backup boot + FSInfo.
    write_zeros(disk, base, RESERVED * SECTOR)
    disk.write_at(base, bs)
    disk.write_at(base + SECTOR, fsinfo)
    disk.write_at(base + 6 * SECTOR, bs)
    disk.write_at(base + 7 * SECTOR, fsinfo)
    # Zero both FATs, then seed entries 0..2 (media/EOC, dirty/EOC, root EOC).
    write_zeros(disk, fat_off, fat_len)
    for i in range(NFATS):
        disk.write_at(fat_off + i * fatsz * SECTOR, fat0)
    # Empty root directory cluster (must be zeroed, not stale old data).
    write_zeros(disk, root_off, root_len)


def main():
    ap = argparse.ArgumentParser(description="Write Zune EBoot-compatible MBR + FAT32 metadata to a microSD card")
    ap.add_argument("disk", help="Windows disk number (e.g. 4), /dev/sdX, or an image file")
    ap.add_argument("--write", action="store_true", help="Actually write (default: dry run)")
    ap.add_argument("--yes", action="store_true", help="Confirm destructive overwrite of target MBR/FATs")
    ap.add_argument("--size-sectors", type=lambda x: int(x, 0),
                    help="Override disk size (sectors); useful for testing on an image file")
    args = ap.parse_args()

    if args.write and not args.yes:
        sys.exit("ERROR: --write requires --yes (this destroys the existing MBR/filesystem)")
    disk = RawDisk(args.disk, write_enabled=args.write)
    try:
        size = args.size_sectors if args.size_sectors else disk.size_bytes()
        total = size // SECTOR
        if total < P1_START + 1024:
            sys.exit(f"ERROR: target too small ({total} sectors)")
        print(f"Target: {disk.path}")
        print(f"Size: {size} bytes = {total} sectors ({size / (1024**3):.2f} GiB)")
        print("Layout to write:")
        print(f"  MBR LBA 0: E9 FD FF, p0 @ {P0_START} ({P0_SECTORS} sectors), "
              f"p1 @ {P1_START} ({total - P1_START} sectors), type 0x0B")
        write_partition(disk, P0_START, P0_SECTORS, P0_SPC, 0x20202000, 63, 16, args.write)
        write_partition(disk, P1_START, total - P1_START, P1_SPC, 0x08060011, 1, 1, args.write)

        if not args.write:
            print("\nDry run only. Re-run with --write --yes to modify the target.")
            return
        disk.write_at(0, make_mbr(total))
        disk.flush()
        print("\nWrote Zune MBR + both FAT32 partitions (metadata only).")
        print("Unmount/eject and verify with tools/inspect_disk_mbr.py before using in the Zune.")
    finally:
        disk.close()


if __name__ == "__main__":
    main()
