"""Publish only aggregate console metrics for the authenticated OpenResty route."""
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

BEIJING = ZoneInfo('Asia/Shanghai')
DATA = Path('/www/muse2api/data')
LOG = Path('/opt/1panel/www/sites/museapi.lovie.me/log/access.log')
STAMP = Path('/var/lib/muse2api-media-cleanup/last-run')
REQUEST = re.compile(r'\[([^\]]+)\] "(GET|POST) (/v1/[^ ?"]+)(?:\?[^ ]*)? HTTP/[^"]+" (\d{3}) ')
ROUTES = {'/v1/chat/completions', '/v1/responses', '/v1/images/generations', '/v1/images/tasks',
          '/v1/videos', '/v1/videos/generations', '/v1/models', '/v1/images/edits'}
QUERY = re.compile(r'(/v1/(?:images/tasks|videos(?:/generations)?))/[\w-]+')


def client_type(line):
    fields = line.split('"', 6)
    agent = fields[5].lower() if len(fields) > 5 else ''
    for prefix, label in [('node', 'Node.js'), ('curl/', 'curl'), ('mozilla/', '浏览器'),
                          ('python-', 'Python'), ('openai/', 'OpenAI SDK'), ('go-http-client', 'Go')]:
        if agent.startswith(prefix):
            return label
    return '未知'


def calls():
    counts = Counter()
    with LOG.open(errors='replace') as log:
        # Bound each refresh to the most recent 32 MiB of the current log.
        start = max(0, os.fstat(log.fileno()).st_size - 32 * 1024 * 1024)
        if start:
            log.seek(start)
            log.readline()
        for line in log:
            match = REQUEST.search(line)
            if not match:
                continue
            stamp, method, path, status = match.groups()
            if path not in ROUTES:
                query = QUERY.fullmatch(path)
                if not query or method != 'GET':
                    continue
                path = query[1] + '/{id}'
            try:
                local = datetime.strptime(stamp, '%d/%b/%Y:%H:%M:%S %z').astimezone(BEIJING)
            except ValueError:
                continue
            counts[local.date().isoformat(), method + ' ' + path, int(status), client_type(line)] += 1
    return [dict(day=day, route=route, status=status, client=client, count=n)
            for (day, route, status, client), n in sorted(counts.items(), reverse=True)]


def cleanup(now):
    if subprocess.run(['systemctl', 'is-active', '--quiet', 'muse2api-media-cleanup.timer']).returncode:
        return None
    if not STAMP.exists():
        return None
    last = date.fromisoformat(STAMP.read_text().strip())
    due = max(last + timedelta(days=3), now.date())
    tick = datetime(due.year, due.month, due.day, 4, tzinfo=BEIJING)
    if tick <= now:
        tick += timedelta(days=1)
    return dict(last=last.isoformat(), next=int(tick.timestamp()), days=3)


def disk(path):
    usage = shutil.disk_usage(path)
    return dict(total=usage.total, used=usage.used, free=usage.free)


def main():
    now = datetime.now(BEIJING)
    metrics = dict(asOf=int(now.timestamp()), system=disk('/'), data=disk(DATA),
                   cleanup=cleanup(now), calls=calls())
    with tempfile.NamedTemporaryFile('w', dir=DATA, delete=False) as out:
        json.dump(metrics, out)
    os.replace(out.name, DATA / 'console-metrics.json')


if __name__ == '__main__':
    main()
