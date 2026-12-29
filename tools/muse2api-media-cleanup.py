import hashlib
import fcntl
import os
import re
import stat
import time
from datetime import date, timedelta
from pathlib import Path

DAYS = 3
OUTPUT = re.compile(r'[0-9a-f]{32}\.(?:mp4|mov|webm|jpg|jpeg|webp|png|gif|heic|heif|avif)', re.I)


def cleanup(data, stamp):
    fd = os.open(data / 'media', os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        cleanup_locked(data, stamp)
    finally:
        os.close(fd)


def cleanup_locked(data, stamp):
    today = date.today()
    if stamp.exists():
        due = date.fromisoformat(stamp.read_text().strip()) + timedelta(days=DAYS)
        if today < due:
            print(f'Next cleanup date: {due}')
            return

    media = data / 'media'
    thumbnails = data / 'thumbnails'
    if media.resolve() != media or thumbnails.resolve() != thumbnails:
        raise RuntimeError('Unexpected media path')

    cutoff = time.time() - DAYS * 86400
    removed = previews = retained = 0
    for path in media.iterdir():
        if not OUTPUT.fullmatch(path.name):
            continue
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        if info.st_mtime >= cutoff or (data / 'media-favorites' / path.name).exists():
            retained += 1
            continue
        prefix = hashlib.sha256(path.name.encode()).hexdigest()
        for preview in thumbnails.glob(f'{prefix}-*.jpg'):
            if not preview.is_symlink() and preview.is_file():
                preview.unlink(missing_ok=True)
                previews += 1
        path.unlink(missing_ok=True)
        removed += 1

    temp = stamp.with_suffix('.tmp')
    temp.write_text(today.isoformat())
    temp.replace(stamp)
    print(f'Removed {removed} media, {previews} thumbnails. Kept {retained} recent media. Next cleanup date: {today + timedelta(days=DAYS)}')


if __name__ == '__main__':
    cleanup(Path('/www/muse2api/data'), Path('/var/lib/muse2api-media-cleanup/last-run'))
