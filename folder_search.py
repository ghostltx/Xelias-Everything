import hashlib
import os
from pathlib import Path
import stat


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
                        elif all(term in entry.name.lower() for term in terms):
                            info = entry.stat(follow_symlinks=False)
                            if not stat.S_ISREG(info.st_mode):
                                continue
                            if len(files) == limit:
                                return files, True, skipped
                            path = Path(entry.path)
                            files.append(dict(
                                id=hashlib.sha256(os.fsencode(str(path))).hexdigest()[:32],
                                name=entry.name, folder=str(path.parent),
                                extension=path.suffix.lower(), size=info.st_size,
                                modified=info.st_mtime,
                            ))
                    except OSError:
                        skipped += 1
        except OSError:
            if folder == root:
                raise
            skipped += 1
    return files, False, skipped
