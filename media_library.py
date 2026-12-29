"""Console page queries, retention markers and bounded-memory ZIP export."""
import os
import stat
import time
import zipfile
from collections import Counter, defaultdict
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote, urlsplit

from fastapi import HTTPException


@contextmanager
def retention_lock(media):
    # The Linux cleanup timer takes the same directory lock before unlinking.
    if os.name != 'posix':
        yield
        return
    import fcntl
    fd = os.open(media, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def marker(media, name):
    return Path(media).parent / 'media-favorites' / name


def media_file(media, name):
    if not isinstance(name, str) or not name or name.startswith('.') or any(c in name for c in '/\\:\0'):
        raise HTTPException(400, '无效媒体文件名')
    path = Path(media) / name
    if path.is_symlink() or not path.is_file():
        raise HTTPException(404, '文件已移除')
    return path


def favorite(media, name, enabled):
    if not isinstance(enabled, bool):
        raise HTTPException(400, '请指定收藏状态')
    with retention_lock(media):
        media_file(media, name)
        flag = marker(media, name)
        if enabled:
            flag.parent.mkdir(exist_ok=True)
            flag.touch(exist_ok=True)
        else:
            flag.unlink(missing_ok=True)
    return {'name': name, 'favorite': enabled}


def status_of(task):
    value = task.get('status')
    if value in ('completed', 'done', 'success', 'succeeded'):
        return 'succeeded'
    return {'running': 'processing', 'pending': 'queued', 'error': 'failed'}.get(value, value)


def filename(task):
    result = task.get('result') or {}
    name = result.get('filename')
    if not name:
        name = unquote(urlsplit(result.get('url') or task.get('url') or '').path)
    return os.path.basename(name)


def day(timestamp):
    return time.strftime('%Y-%m-%d', time.gmtime(timestamp+28800)) if timestamp else ''


def page(items, number, size):
    size = max(1, min(100, size))
    number = max(1, min(number, (len(items)+size-1)//size))
    start = (number-1)*size
    return {'items': items[start:start+size], 'total': len(items), 'page': number}


def library_page(tasks, media, query):
    by_name = {item['name']: item for item in media}
    by_file = {}
    by_id = {}
    counts = Counter(total=len(tasks))
    daily = defaultdict(Counter)
    matching, active = [], []
    today = day(time.time())
    search = query.get('q', '').casefold().strip()
    status_filter = query.get('status')
    for task in tasks:
        by_id[task['id']] = task
        name = filename(task)
        if name:
            by_file.setdefault(name, task)
        status = status_of(task)
        created = day(task.get('created_at'))
        counts[status] += 1
        daily[created][status] += 1
        daily[created][task.get('kind')] += 1
        flags = {status}
        if status in ('queued', 'processing'):
            active.append(task)
            flags.add('active')
        if status == 'succeeded':
            if name and name not in by_name:
                flags.add('missing')
            if day(task.get('video_completed_at') or task.get('completed_at') or task.get('updated_at')) == today:
                counts['today'] += 1
                flags.add('today')
        if status_filter and status_filter not in flags:
            continue
        if query.get('kind') and query['kind'] != task.get('kind'):
            continue
        if created < query.get('start','') or (query.get('end') and created > query['end']):
            continue
        if search and search not in ' '.join(str(task.get(k) or '') for k in ('id','prompt','error')).casefold():
            continue
        matching.append(task)
    if query.get('asc') == '1':
        matching.reverse()
    files = []
    media_search = query.get('search','').casefold().strip()
    for item in media:
        if query.get('type') and item['kind'] != query['type']:
            continue
        if query.get('favorite') == '1' and not item['favorite']:
            continue
        if query.get('date') and day(item['mtime']) != query['date']:
            continue
        task = by_file.get(item['name'], {})
        if media_search and media_search not in f"{item['name']} {task.get('prompt','')} {task.get('id','')}".casefold():
            continue
        files.append(item)
    try:
        task_page = page(matching, int(query.get('page',1)), int(query.get('limit',20)))
        file_page = page(files, int(query.get('mp',1)), int(query.get('ml',24)))
    except ValueError:
        raise HTTPException(400, '分页参数无效')
    rows = task_page.pop('items')
    task_page['ids'] = [t['id'] for t in rows]
    linked = {t['id']:t for t in rows + active[:3]}
    works = file_page.pop('items')
    file_page['names'] = [m['name'] for m in works]
    visible = {m['name']:m for m in works + media[:6]}
    for tid in query.get('watch','').split(',')[:32]:
        if tid in by_id:
            linked[tid] = by_id[tid]
    for m in visible.values():
        t = by_file.get(m['name'])
        if t:
            linked[t['id']] = t
    for t in linked.values():
        name = filename(t)
        if name in by_name:
            visible[name] = by_name[name]
    return dict(tasks=list(linked.values()), media=list(visible.values()), taskPage=task_page,
                mediaPage=file_page, counts=counts, daily=daily, running=len(active),
                since=tasks[-1].get('created_at') if tasks else None, mediaCount=len(media),
                mediaBytes=sum(m['bytes'] for m in media), recent=[m['name'] for m in media[:6]])


class ZipSink:
    def __init__(self):
        self.parts = []

    def write(self, data):
        if data:
            self.parts.append(data)
        return len(data)

    def flush(self):
        pass

    def drain(self):
        chunks, self.parts = self.parts, []
        yield from chunks


def zip_stream(paths):
    sink = ZipSink()
    with zipfile.ZipFile(sink, 'w', compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
        for path in paths:
            with path.open('rb') as source:
                info = os.fstat(source.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise OSError('媒体文件不可读')
                entry = zipfile.ZipInfo(path.name, time.localtime(info.st_mtime)[:6])
                entry.file_size = info.st_size
                with archive.open(entry,'w',force_zip64=True) as dest:
                    while chunk := source.read(256*1024):
                        dest.write(chunk)
                        yield from sink.drain()
                yield from sink.drain()
    yield from sink.drain()
