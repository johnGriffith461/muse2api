"""Run with python tests/test_library.py. Uses temporary files only."""
import io
import os
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import media_library as lib

with tempfile.TemporaryDirectory() as tmp:
    media = Path(tmp)/'media'
    media.mkdir()
    paths = [media/(str(i)*32+'.mp4') for i in range(5)]
    for path in paths:
        path.write_bytes(b'x'*600000)
        os.utime(path,(1000000000,1000000000))
    lib.favorite(media, paths[0].name, True)
    files = [dict(name=p.name,kind='video',mtime=1000000000,bytes=p.stat().st_size,
                  favorite=lib.marker(media,p.name).exists()) for p in paths]
    tasks = [dict(id=str(i),prompt='topic '+str(i),kind='video',created_at=1000000000,
                  status='completed',result={'filename':p.name}) for i,p in enumerate(paths)]
    result = lib.library_page(tasks,files,dict(limit='2',page='2',ml='2',mp='3'))
    assert result['taskPage']['ids']==['2','3'] and result['mediaPage']['names']==[paths[4].name]
    assert result['counts']['succeeded']==5
    result = lib.library_page(tasks,files,dict(q='topic 4',favorite='1'))
    assert result['taskPage']['ids']==['4'] and result['mediaPage']['names']==[paths[0].name]
    chunks = list(lib.zip_stream(paths))
    assert max(map(len,chunks))<=262144
    with zipfile.ZipFile(io.BytesIO(b''.join(chunks))) as archive:
        assert archive.testzip() is None and len(archive.namelist())==5
    if os.name=='posix':
        import runpy
        cleanup=runpy.run_path(str(Path(__file__).resolve().parents[1]/'tools/muse2api-media-cleanup.py'))['cleanup']
        cleanup(Path(tmp),Path(tmp)/'stamp')
        assert [p.exists() for p in paths]==[True,False,False,False,False]
    lib.favorite(media,paths[0].name,False)
    assert not lib.marker(media,paths[0].name).exists()
print('PASS library filters, favorites, pagination, streamed ZIP')

with tempfile.TemporaryDirectory() as tmp:
    paths = [Path(tmp)/name for name in ['c.mp4','a.mp4']]
    for path in paths:
        path.write_bytes(path.name.encode())
    tasks = [dict(id=str(n), kind='video', status='completed', batch='B', shot=n,
                  result={'filename':p.name}) for n,p in zip([3,1],paths)]
    files = [dict(name=p.name,bytes=5,kind='video') for p in paths]
    view = lib.library_page(tasks,files[:1],{'batch':'B','limit':'1'})
    assert view['taskPage']['ids']==['1'] and view['batches']['B']['missing']==1
    assert lib.library_page(tasks[:1],files,{'unlinked':'1'})['mediaPage']['names']==['a.mp4']
    data = b''.join(lib.zip_stream(paths, ['00003.mp4','00001.mp4']))
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.read('00001.mp4') == b'a.mp4'
    print('PASS batch paging, integrity and numbered archive')

takes = [dict(id=str(i), batch='X', shot=1, take=i, status='completed',
              kind='video', duration=10, elapsed=i*20, result={'filename':str(i)+'.mp4'})
         for i in (1, 2, 3)]
names = {'1.mp4', '2.mp4'}
assert next(lib.shot_groups(takes, names))[2]['id'] == '2'
takes[0]['selected_take'] = True
assert next(lib.shot_groups(takes, names))[2]['id'] == '1'
assert next(lib.shot_groups(takes, {'2.mp4'}))[3] == 'missing'
assert lib.video_estimates(takes)[12] == {'seconds':40, 'count':3}
assert not lib.video_estimates(takes[:2])
assert lib.duration_group({'api_prompt':'全新文生视频创作（纯文本）：生成一个视频（时长严格为 15 秒）：片段'}) == 20
print('PASS take selection, missing pinned files and median estimate')

files = [dict(name=name, bytes=5, kind='video') for name in names]
view = lib.library_page(takes,files,{'batch':'X'})
assert view['estimates'][12]['seconds'] == 40
assert [t['id'] for t in view['tasks'] if t['export_take']] == ['1']
assert view['batches']['X']['succeeded'] == view['batches']['X']['total'] == 1
assert all('export_take' not in task for task in takes)

# Media outlives task history, but a vanished file must not return as an archived job.
from types import SimpleNamespace
from store import Store
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    cfg = SimpleNamespace(tasks_file=str(root/'tasks.json'), media_dir=tmp, accounts_file=str(root/'accounts.json'))
    db = Store(cfg)
    files = []
    ids = []
    for i in (1, 2):
        name = str(i)*32+'.mp4'
        (root/name).write_bytes(bytes([i]))
        files.append(dict(name=name, bytes=1, mtime=100, kind='video', favorite=i==2))
        item = db.create_task('video','shot',batch='Episode',shot=4,take=i, duration=8,size='16:9')
        ids.append(item['id'])
        db.update_task(ids[-1],status='completed', result={'filename':name},account='private-field')
    assert db.choose_take(ids[0])
    assert db.delete_task(ids[0])
    assert db.clear_tasks()==1
    db = Store(cfg)
    assert not db.list_tasks()
    view = lib.library_page(db.library_tasks(),files,dict(batch='Episode',cleanupBefore='101',expiring='1'))
    assert view['board']['shots'][0]['selected']==ids[0]
    assert view['counts']['total']==0 and view['counts']['unlinked']==0
    assert view['mediaPage']['names']==[files[0]['name']] and view['storage']['bytes']==1
    assert 'private-field' not in (root/'media-records.json').read_text()
    assert db.choose_take(ids[1])
    db = Store(cfg)
    assert [t['id'] for t in db.library_tasks() if t.get('selected_take')]==[ids[1]]
    (root/files[0]['name']).unlink()
    assert len(db.library_tasks())==1
    assert ids[0] not in (root/'media-records.json').read_text()
print('PASS archived media, restart, selection, expiration, cleanup scope')
