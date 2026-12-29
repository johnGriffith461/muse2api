"""Publish only aggregate console metrics for the authenticated OpenResty route."""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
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


CHECKPOINTS = Path('/opt/1panel/www/m2a-custom/console-counts')


def records(db, path):
    # Save the cursor in the same transaction as counts. Leave partial lines for next time.
    with path.open('rb') as log:
        stat = os.fstat(log.fileno())
        row = db.execute('SELECT inode,pos FROM cursors WHERE path=?', (path.name,)).fetchone()
        if row and stat.st_ino == row[0] and stat.st_size >= row[1]:
            log.seek(row[1])
        pos = log.tell()
        while pos < stat.st_size:
            line = log.readline()
            if not line.endswith(b'\n'):
                break
            pos = log.tell()
            yield line.decode(errors='replace')
        db.execute('REPLACE INTO cursors VALUES (?,?,?)', (path.name, stat.st_ino, pos))


def collect_calls(db, cutoff):
    db.execute('CREATE TABLE IF NOT EXISTS cursors(path TEXT PRIMARY KEY,inode INTEGER,pos INTEGER)')
    db.execute('''CREATE TABLE IF NOT EXISTS calls(day TEXT,client TEXT,route TEXT,status INTEGER,
                 epoch INTEGER,n INTEGER,PRIMARY KEY(day,client,route,status,epoch))''')
    counts = Counter()
    if LOG.exists():
        for line in records(db, LOG):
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
            counts[local.date().isoformat(), client_type(line), method+' '+path, int(status)] += 1
    db.executemany('INSERT INTO calls VALUES(?,?,?,?,0,?) ON CONFLICT DO UPDATE SET n=n+excluded.n',
                   [(*key,n) for key,n in counts.items()])
    for path in CHECKPOINTS.glob('*.log'):
        for line in records(db, path):
            match = re.fullmatch(r'(\d+)\|(\d{4}-\d\d-\d\d)\|(主控|ID · [a-fA-F0-9]{1,8})\|((?:GET|POST) /v1/[a-z/{}]+)\|(\d{3})\|(\d+)\n', line)
            if match:
                epoch, day, source, route, status, count = match.groups()
                db.execute('INSERT INTO calls VALUES(?,?,?,?,?,?) ON CONFLICT DO UPDATE SET n=max(n,excluded.n)',
                           (day, source, route, int(status), int(epoch), int(count)))
    db.execute('DELETE FROM calls WHERE day<?', (cutoff,))
    result = [[], []]
    for keyed, day, client, route, status, count in db.execute(
            'SELECT epoch>0,day,client,route,status,sum(n) FROM calls GROUP BY 1,2,3,4,5 ORDER BY day DESC'):
        result[keyed].append(dict(day=day, client=client, route=route, status=status, count=count))
    return result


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


def counters():
    ticks = list(map(int,Path('/proc/stat').read_text().splitlines()[0].split()[1:9]))
    routes = Path('/proc/net/route').read_text().splitlines()[1:]
    iface = next((r.split()[0] for r in routes if r.split()[1]=='00000000'), None)
    net = Path('/sys/class/net') / (iface or 'lo') / 'statistics'
    return (sum(ticks), ticks[3]+ticks[4], int((net/'rx_bytes').read_text()),
            int((net/'tx_bytes').read_text()), time.monotonic())


def sample(db, now, system, data):
    db.execute('CREATE TABLE IF NOT EXISTS samples(ts INTEGER PRIMARY KEY,cpu REAL,mem REAL,rx INTEGER,tx INTEGER,sys INTEGER,storage INTEGER)')
    mem = {line.split()[0]:int(line.split()[1])*1024 for line in Path('/proc/meminfo').read_text().splitlines()}
    before = counters()
    time.sleep(1)
    ticks, idle, rx, tx, elapsed = [b-a for a,b in zip(before,counters())]
    cpu = round(100*(ticks-idle)/max(1,ticks),1)
    ram = round(100*(1-mem['MemAvailable:']/mem['MemTotal:']),1)
    db.execute('REPLACE INTO samples VALUES(?,?,?,?,?,?,?)',
               (now,cpu,ram,round(rx/elapsed),round(tx/elapsed),system['used'],data['used']))
    db.execute('DELETE FROM samples WHERE ts<?',(now-7*86400,))
    history = db.execute('SELECT min(ts),round(avg(cpu),1),round(avg(mem),1),max(rx),max(tx),max(sys),max(storage) FROM samples GROUP BY ts/300 ORDER BY 1').fetchall()
    return dict(history=history,cpu=cpu,ram=ram,rx=round(rx/elapsed),tx=round(tx/elapsed),
                memory=mem['MemTotal:'], uptime=int(float(Path('/proc/uptime').read_text().split()[0])))


def breakdown():
    paths = {'媒体':DATA/'media', '缩略图':DATA/'thumbnails', '下载缓存':DATA/'downloads',
             '站点日志':LOG.parent, '控制台备份':Path('/www/console-c192'),
             '服务备份':Path('/data/muse2api/backup'), '统计数据库':DATA/'console-history.sqlite3'}
    result = {}
    for label,path in paths.items():
        if path.exists():
            size = subprocess.run(['du','-sxB1',str(path)],capture_output=True,text=True)
            if size.returncode==0:
                result[label]=int(size.stdout.split()[0])
    return result


def main():
    now = datetime.now(BEIJING)
    ts = int(now.timestamp())
    system, data = disk('/'), disk(DATA)
    db = sqlite3.connect(DATA/'console-history.sqlite3')
    with db:
        calls, keyed = collect_calls(db, (now.date()-timedelta(days=29)).isoformat())
        resources = sample(db, ts, system, data)
    db.close()
    metrics = dict(asOf=ts, system=system, data=data, resources=resources, sizes=breakdown(),
                   cleanup=cleanup(now), calls=calls, keyed=keyed)
    with tempfile.NamedTemporaryFile('w', dir=DATA, delete=False) as out:
        json.dump(metrics, out, separators=(',',':'))
    os.replace(out.name, DATA / 'console-metrics.json')


if __name__ == '__main__':
    main()
