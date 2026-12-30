"""Console page queries, retention markers and bounded-memory ZIP export."""
import os
import stat
import re
from statistics import median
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


def media_record(task):
    fields = ('id', 'kind', 'prompt', 'created_at', 'batch', 'shot', 'take', 'duration',
              'size', 'selected_take', 'queue_elapsed', 'elapsed', 'total_elapsed', 'video_completed_at')
    row = {key: task[key] for key in fields if key in task}
    template = task.get('api_prompt') or ''
    if template.startswith(('全新文生视频创作', '基于我本次上传的')):
        prefix, sep, rest = template.partition(' 秒）：')
        match = re.search(r'时长严格为 (\d+)$', prefix)
        if sep and match and rest.startswith((task.get('prompt') or '').strip()):
            row['duration'] = row.get('duration') or int(match[1])
            ratio = re.search(r'生成(?:一个)?(?:严格)?(21:9|16:9|4:3|1:1|3:4|9:16)', prefix)
            if ratio:
                row['size'] = row.get('size') or ratio[1]
    row['has_reference'] = task.get('has_reference') or template.startswith('基于我本次上传的')
    return dict(row, result={'filename': filename(task)}, archived=True, status='completed')


OUTPUT_NAME = re.compile(r'[0-9a-f]{32}\.(?:mp4|mov|webm|jpg|jpeg|webp|png|gif|heic|heif|avif)', re.I)


def cleanup_candidates(media, cutoff):
    return {m['name'] for m in media if not m.get('favorite') and OUTPUT_NAME.fullmatch(m['name'])
            and m.get('mtime', float('inf')) < cutoff}


def day(timestamp):
    return time.strftime('%Y-%m-%d', time.gmtime(timestamp+28800)) if timestamp else ''


def page(items, number, size):
    size = max(1, min(100, size))
    number = max(1, min(number, (len(items)+size-1)//size))
    start = (number-1)*size
    return {'items': items[start:start+size], 'total': len(items), 'page': number}


def shot_groups(tasks, available):
    """Select a single export per shot. An explicit pick stays pinned if its file goes missing."""
    grouped = defaultdict(list)
    for task in tasks:
        if task.get('batch') and task.get('shot'):
            grouped[task['batch'], task['shot']].append(task)
    for key, versions in grouped.items():
        versions.sort(key=lambda t: (t.get('take', 1), t.get('created_at', 0)), reverse=True)
        selected = next((v for v in versions if v.get('selected_take')), None)
        if selected is None:
            selected = next((v for v in versions if status_of(v) == 'succeeded'
                             and filename(v) in available), versions[0])
        status = status_of(selected)
        if status == 'succeeded' and filename(selected) not in available:
            status = 'missing'
        yield key, versions, selected, status


def duration_group(task):
    seconds = task.get('duration')
    if not seconds:
        match = re.search(r'时长严格为 (\d+) 秒', (task.get('api_prompt') or '')[:160])
        if not match:
            return None
        seconds = int(match[1])
    if not isinstance(seconds, (int, float)) or not 4 <= seconds <= 30:
        return None
    return 12 if seconds <= 12 else 20 if seconds <= 20 else 30


def video_estimates(tasks):
    samples = defaultdict(list)
    for task in tasks:
        if task.get('kind') != 'video' or status_of(task) != 'succeeded':
            continue
        tier = duration_group(task)
        elapsed = task.get('elapsed')
        if tier and isinstance(elapsed, (int, float)) and elapsed > 0 and len(samples[tier]) < 30:
            samples[tier].append(elapsed)
    return {tier: dict(seconds=round(median(values)), count=len(values))
            for tier, values in samples.items() if len(values) >= 3}


def library_page(tasks, media, query):
    by_name = {item['name']: item for item in media}
    by_file = {}
    by_id = {}
    counts = Counter(total=0)
    since = None
    board = []
    batch = query.get('batch')
    try:
        cutoff = int(query.get('cleanupBefore') or 0)
    except (TypeError, ValueError):
        raise HTTPException(400, '清理时间无效')
    expiring = cleanup_candidates(media, cutoff)
    daily = defaultdict(Counter)
    matching, active = [], []
    batches = defaultdict(Counter)
    picks = {}
    for (title, number), versions, selected, state in shot_groups(tasks, by_name):
        group = batches[title]
        group['total'] += 1
        group['last_shot'] = max(group['last_shot'], number)
        group[state] += 1
        if state not in ('processing', 'queued') and any(status_of(t) in ('processing', 'queued') for t in versions):
            group['retaking'] += 1
        if title == batch:
            board.append((number, versions, selected, state))
        for version in versions:
            picks[version['id']] = selected['id']
    today = day(time.time())
    search = query.get('q', '').casefold().strip()
    status_filter = query.get('status')
    for task in tasks:
        by_id[task['id']] = task
        name = filename(task)
        if name:
            by_file.setdefault(name, task)
        status = status_of(task)
        if task.get('archived'):
            continue
        counts['total'] += 1
        since = task.get('created_at')
        created = day(task.get('created_at'))
        counts[status] += 1
        daily[created][status] += 1
        daily[created][task.get('kind')] += 1
        flags = {status}
        if status in ('queued', 'processing'):
            active.append(task)
            flags.add('active')
        if status == 'succeeded':
            if not name or name not in by_name:
                flags.add('missing')
                counts['missing'] += 1
            if day(task.get('video_completed_at') or task.get('completed_at') or task.get('updated_at')) == today:
                counts['today'] += 1
                flags.add('today')
        if batch and batch != task.get('batch'):
            continue
        if status_filter and status_filter not in flags:
            continue
        if query.get('kind') and query['kind'] != task.get('kind'):
            continue
        if created < query.get('start','') or (query.get('end') and created > query['end']):
            continue
        if search and search not in ' '.join(str(task.get(k) or '') for k in ('id','prompt','error')).casefold():
            continue
        matching.append(task)
    if batch:
        matching.sort(key=lambda task: (task.get('shot') or 0, -task.get('take', 1)))
    elif query.get('asc') == '1':
        matching.reverse()
    files = []
    media_search = query.get('search','').casefold().strip()
    counts['unlinked'] = sum(m['name'] not in by_file for m in media)
    for item in media:
        if query.get('expiring') == '1' and item['name'] not in expiring:
            continue
        if query.get('unlinked') == '1' and item['name'] in by_file:
            continue
        if query.get('type') and item['kind'] != query['type']:
            continue
        if query.get('favorite') == '1' and not item['favorite']:
            continue
        if query.get('date') and day(item['mtime']) != query['date']:
            continue
        task = by_file.get(item['name'], {})
        if media_search and media_search not in f"{item['name']} {task.get('prompt','')} {task.get('id','')} {task.get('batch','')}".casefold():
            continue
        files.append(item)
    try:
        board_page = page(sorted(board, key=lambda item: item[0]), int(query.get('bp',1)), 12)
        task_page = page(matching, int(query.get('page',1)), int(query.get('limit',20)))
        file_page = page(files, int(query.get('mp',1)), int(query.get('ml',24)))
    except ValueError:
        raise HTTPException(400, '分页参数无效')
    rows = task_page.pop('items')
    task_page['ids'] = [t['id'] for t in rows]
    linked = {t['id']:t for t in rows + active[:3]}
    shots = []
    for number, versions, selected, state in board_page.pop('items'):
        usable = [v for v in versions if status_of(v) == 'succeeded' and filename(v) in by_name]
        active_version = next((t for t in versions if status_of(t) in ('processing','queued')), None)
        shots.append(dict(shot=number, state=state, selected=selected['id'], latest=versions[0]['id'],
                          active=active_version and active_version['id'], versions=[v['id'] for v in usable],
                          total=len(versions)))
        for item in [selected, versions[0], *usable]:
            linked[item['id']] = item
    board_page.update(batch=batch, shots=shots)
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
    rows = [dict(task, export_take=(picks.get(tid) == tid)) if tid in picks else task
            for tid, task in linked.items()]
    storage = dict(cutoff=cutoff, count=len(expiring), bytes=sum(m['bytes'] for m in media if m['name'] in expiring),
                   favoriteBytes=sum(m['bytes'] for m in media if m.get('favorite')))
    return dict(batches=batches, board=board_page, storage=storage, tasks=rows, estimates=video_estimates(tasks),
                media=list(visible.values()), taskPage=task_page,
                mediaPage=file_page, counts=counts, daily=daily, running=len(active),
                since=since, mediaCount=len(media),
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


def zip_stream(paths, labels=None):
    sink = ZipSink()
    with zipfile.ZipFile(sink, 'w', compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
        for index, path in enumerate(paths):
            with path.open('rb') as source:
                info = os.fstat(source.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise OSError('媒体文件不可读')
                entry = zipfile.ZipInfo(labels[index] if labels else path.name, time.localtime(info.st_mtime)[:6])
                entry.file_size = info.st_size
                with archive.open(entry,'w',force_zip64=True) as dest:
                    while chunk := source.read(256*1024):
                        dest.write(chunk)
                        yield from sink.drain()
                yield from sink.drain()
    yield from sink.drain()
