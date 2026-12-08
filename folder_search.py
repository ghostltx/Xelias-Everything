import ctypes
import hashlib
import os
from pathlib import Path
import stat


def local_drive_roots():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetLogicalDrives.argtypes = ()
    kernel32.GetLogicalDrives.restype = ctypes.c_uint32
    kernel32.GetDriveTypeW.argtypes = (ctypes.c_wchar_p,)
    kernel32.GetDriveTypeW.restype = ctypes.c_uint
    drives = kernel32.GetLogicalDrives()
    if not drives:
        raise ctypes.WinError(ctypes.get_last_error())
    roots = []
    for index in range(26):
        if drives & (1 << index):
            root = f"{chr(ord('A') + index)}:\\"
            if kernel32.GetDriveTypeW(root) in (2, 3):  # DRIVE_REMOVABLE, DRIVE_FIXED
                roots.append(Path(root))
    return roots


def scan_drives(query, cancelled, limit=200):
    if cancelled.is_set() or not query.strip():
        return [], False, 0
    files = []
    skipped = 0
    for root in local_drive_roots():
        if cancelled.is_set():
            return [], False, 0
        try:
            matches, truncated, unavailable = scan_folder(root, query, cancelled, limit - len(files))
        except OSError:
            skipped += 1
            continue
        files.extend(matches)
        skipped += unavailable
        if truncated:
            return files, True, skipped
    return ([], False, 0) if cancelled.is_set() else (files, False, skipped)


def scan_folder(root, query, cancelled, limit=200):
    terms = query.lower().split()
    files = []
    skipped = 0
    if not terms:
        return files, False, skipped

    pending = [root]
    while pending and not cancelled.is_set():
        folder = pending.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if cancelled.is_set():
                        return [], False, 0
                    try:
                        if entry.is_symlink() or entry.is_junction():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(entry.path)
                        if all(term in entry.name.lower() for term in terms):
                            info = entry.stat(follow_symlinks=False)
                            is_directory = stat.S_ISDIR(info.st_mode)
                            if not is_directory and not stat.S_ISREG(info.st_mode):
                                continue
                            if len(files) == limit:
                                return files, True, skipped
                            files.append(result_entry(Path(entry.path), info, is_directory))
                    except OSError:
                        skipped += 1
        except OSError:
            if folder == root:
                raise
            skipped += 1
    return ([], False, 0) if cancelled.is_set() else (files, False, skipped)


def result_entry(path, info, is_directory):
    return dict(
        id=hashlib.sha256(os.fsencode(str(path))).hexdigest()[:32],
        name=path.name, folder=str(path.parent),
        extension="" if is_directory else path.suffix.lower(),
        size=0 if is_directory else info.st_size,
        modified=info.st_mtime, path=str(path), is_directory=is_directory,
    )


def list_folder(root, cancelled, limit=5000):
    """List only the direct children of root (no recursion)."""
    items = []
    skipped = 0
    with os.scandir(root) as entries:
        for entry in entries:
            if cancelled.is_set():
                return [], False, 0
            try:
                if entry.is_symlink() or entry.is_junction():
                    continue
                info = entry.stat(follow_symlinks=False)
                is_directory = stat.S_ISDIR(info.st_mode)
                if not is_directory and not stat.S_ISREG(info.st_mode):
                    continue
                if len(items) == limit:
                    return items, True, skipped
                items.append(result_entry(Path(entry.path), info, is_directory))
            except OSError:
                skipped += 1
    return ([], False, 0) if cancelled.is_set() else (items, False, skipped)
