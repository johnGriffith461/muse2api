"""Independent queue budget and generation task timing."""
from __future__ import annotations
import os
import hashlib
import copy
import re
import logging
from contextvars import ContextVar
from pathlib import Path
import tempfile
import threading
import time
import math
import mmap
from functools import lru_cache
from pydantic import BaseModel, ConfigDict, Field

class QueueSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    queue_timeout: int = Field(default=3600, ge=0, le=86400)

class QueuePolicy:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.value = QueueSettings.model_validate_json(self.path.read_text()) if self.path.exists() else QueueSettings()

    def settings(self):
        with self.lock:
            return self.value.model_dump()

    def save(self, value):
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".queue-", dir=self.path.parent)
            try:
                with os.fdopen(fd, "w") as f:
                    f.write(value.model_dump_json()); f.flush(); os.fsync(f.fileno())
                os.replace(tmp, self.path)
                self.value = value.model_copy(deep=True)
            finally:
                if os.path.exists(tmp): os.unlink(tmp)

class TaskTiming:
    """Store queue, generation and total durations with consistent meanings."""
    def __init__(self, store, task_id):
        self.store, self.task_id = store, task_id
        self.created = time.monotonic()
        self.queue_elapsed = 0.0
        self.started = False

    def queued(self, seconds):
        self.queue_elapsed = seconds
        self.store.update_task(self.task_id, queue_elapsed=round(seconds, 1))

    def acquired(self):
        self.started = True
        self.store.update_task(self.task_id, status="processing", started_at=time.time())

    def account(self, aid, attempt):
        self.store.update_task(self.task_id, account=aid, attempt=attempt)

    def error(self, message):
        self.store.update_task(self.task_id, last_error=message)

    def finish(self):
        total = time.monotonic() - self.created
        return {"elapsed": round(max(0, total - self.queue_elapsed), 1) if self.started else 0,
                "queue_elapsed": round(self.queue_elapsed, 1), "total_elapsed": round(total, 1)}


# Only named events are retained. Each generation thread has its own observer.
current_attempt = ContextVar('current_attempt', default=None)


def observe(stage, value=None):
    callback = current_attempt.get()
    if callback:
        callback(stage, value)


def observe_media_reply(text):
    """Record reported upstream activity without treating it as a confirmed new job."""
    if not text or not current_attempt.get():
        return
    if re.search(r'(?:生成|视频|媒体)通道(?:当前|暂时|正在|有点)?(?:繁忙|忙|拥堵|过载)', text):
        observe('channel_busy')
        if re.search(r'(?:已经|已|正在)(?:直接|自动|再次)?重试', text):
            observe('reported_retry')


def diagnostic_reason(error):
    message = str(error)
    for marker, reason in [('未出现新的生成结果', 'no_result'), ('未能取回文件', 'retrieval'),
                           ('未成功送达', 'delivery'), ('服务暂时不可用', 'busy'),
                           ('额度已耗尽', 'quota'), ('排队时限', 'queue'),
                           ('取消', 'cancelled'), ('超时', 'timeout'), ('时限已到', 'deadline')]:
        if marker in message:
            return reason
    return 'other'


class TaskDiagnostics:
    def __init__(self, store, task_id, budget, allow_late=False):
        self.allow_late = allow_late
        self.store = store
        self.task_id = task_id
        self.lock = threading.Lock()
        self.data = {'budget': budget, 'attempts': [], 'stops': {}}
        self.active = {}
        self.closed = False

    def late_window(self, remaining):
        # Reserve time only for observing the existing result. A short final
        # attempt gets up to five extra minutes towards an eight-minute wait.
        if not self.allow_late:
            return 0
        return min(300, max(120, 480 - int(remaining)))

    def event(self, lane, stage, value=None):
        with self.lock:
            if self.closed:
                return
            now = round(time.time(), 3)
            if stage == 'begin':
                number, remaining = value
                row = dict(lane=lane, number=number, start=now, remaining=round(max(0, remaining), 1), events={})
                self.data['attempts'].append(row)
                self.active[lane] = (row, time.monotonic())
            elif stage == 'stop':
                self.data['stops'][str(lane)] = value
            elif lane in self.active:
                row, start = self.active[lane]
                if stage == 'native_file':
                    row['browser_read'] = value
                    row['events'][stage] = now
                elif stage == 'receipt':
                    row['events'][stage] = now
                    name, size, digest = value
                    row['receipt'] = dict(task_id=self.task_id, filename=name, size=size, sha256=digest)
                elif stage == 'checking':
                    row['extra_seconds'] = value
                    row['events'].setdefault(stage, now)
                elif stage == 'duration_check':
                    requested, actual, best = value
                    row['events'].setdefault(stage, now)
                    check = row.setdefault('duration_check', dict(requested_seconds=requested, samples=[]))
                    check['best_seconds'] = best
                    if len(check['samples']) < 12:
                        check['samples'].append(dict(at=now, seconds=actual))
                elif stage in ('success', 'failure'):
                    row.update(end=now, elapsed=round(time.monotonic()-start, 1), result=value or stage)
                    del self.active[lane]
                elif stage not in row['events']:
                    row['events'][stage] = now
                else:
                    return
            else:
                return
            try:
                self.store.update_task(self.task_id, diagnostics=copy.deepcopy(self.data))
            except Exception as exc:
                logging.warning('Diagnostic write failed: %s', type(exc).__name__)

    def finish(self, error=None):
        with self.lock:
            self.closed = True
            self.data['finished'] = round(time.time(), 3)
            self.data['result'] = diagnostic_reason(error) if error else 'success'
            return self.data


def verified_video(task, directory):
    """Recover only one complete, unambiguous file recorded by this task."""
    if (task.get('kind') != 'video' or task.get('status') not in ('processing', 'failed')
            or task.get('result') or task.get('url') or task.get('video')):
        return None
    rows = (task.get('diagnostics') or {}).get('attempts', [])
    receipts = [row['receipt'] for row in rows if row.get('receipt')]
    if len(receipts) != 1:
        return None
    receipt = receipts[0]
    name = receipt.get('filename', '')
    if (receipt.get('task_id') != task['id'] or not isinstance(name, str)
            or not re.fullmatch(r'[0-9a-f]{32}[.](mp4|webm|mov)', name)):
        return None
    path = Path(directory) / name
    try:
        if path.is_symlink() or not path.is_file():
            return None
        with path.open('rb') as stream:
            size = os.fstat(stream.fileno()).st_size
            if not size or size != receipt.get('size'):
                return None
            digest = hashlib.sha256()
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(block)
            if digest.hexdigest() != receipt.get('sha256'):
                return None
    except OSError:
        return None
    return dict(filename=name, size=size, kind='video')


@lru_cache(maxsize=512)
def _measured_duration(path, size, modified_ns):
    # Reuse the media parser. File identity invalidates the cache after a replacement.
    from engine import _mp4_duration, _webm_duration
    try:
        with path.open('rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            seconds = _webm_duration(data) if path.suffix.lower() == '.webm' else _mp4_duration(data)
        if seconds and math.isfinite(seconds) and seconds > 0:
            return round(seconds, 3)
    except (OSError, ValueError, OverflowError, IndexError):
        return None
    return None


def duration_status(requested, actual):
    if not actual or not isinstance(requested, (int, float)) or requested <= 0:
        return 'unknown'
    difference = round(actual - requested, 3)
    if abs(difference) <= 0.5:
        return 'match'
    return 'short' if difference < 0 else 'long'


def video_quality(task, directory):
    """Inspect the file without changing generation status or triggering another job."""
    import media_library
    if task.get('kind') != 'video' or media_library.status_of(task) != 'succeeded':
        return None
    requested = task.get('duration')
    if not requested:
        template = task.get('api_prompt') or ''
        if template.startswith(('全新文生视频创作', '基于我本次上传的')):
            match = re.search(r'时长严格为 (\d+) 秒）：', template[:1200])
            if match:
                requested = int(match[1])
    name = media_library.filename(task)
    path = Path(directory) / name
    actual = None
    try:
        if name and path.suffix.lower() in ('.mp4', '.mov', '.webm') and not path.is_symlink() and path.is_file():
            info = path.stat()
            actual = _measured_duration(path, info.st_size, info.st_mtime_ns)
    except OSError:
        pass
    quality = dict(requested_seconds=requested, actual_seconds=actual, status=duration_status(requested, actual))
    if quality['status'] != 'unknown':
        quality['difference_seconds'] = round(actual - requested, 3)
    return quality


def video_phases(task):
    """Report observed events only. A reply does not prove that rendering started."""
    rows = (task.get('diagnostics') or {}).get('attempts', [])
    if not rows:
        return None
    row = next((item for item in rows if item.get('result') == 'success'), rows[-1])
    marks = row.get('events') or {}
    card = marks.get('video_card') or marks.get('viewer')
    candidate = marks.get('candidate')
    phases = {}
    for key, start, end in (
        ('prepare', row.get('start'), marks.get('waiting')),
        ('first_reply', marks.get('waiting'), marks.get('reply')),
        ('await_media', marks.get('reply'), card or candidate),
        ('preview_to_source', card, candidate),
        ('duration_check', marks.get('duration_check'), marks.get('duration_selected')),
        ('save', marks.get('duration_selected') or candidate, marks.get('published')),
    ):
        if start and end and end >= start:
            phases[key] = round(end-start, 3)
    return phases
