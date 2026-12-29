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
