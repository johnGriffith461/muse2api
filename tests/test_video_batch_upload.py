"""Exercise the ASGI routes with an isolated task store and no generation worker."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as home:
    os.environ.update(MUSE2API_HOME=home, MUSE2API_PROFILE_ROOT=home, MUSE2API_KEY="test-only")
    import app
    from requests import Request

    async def post(path, **kwargs):
        req = Request('POST', 'http://test'+path, **kwargs).prepare()
        headers = [(k.lower().encode(), v.encode()) for k, v in req.headers.items()]
        headers.append((b'authorization', b'Bearer test-only'))
        scope = dict(type='http', asgi={'version': '3.0'}, http_version='1.1', method='POST',
                     path=path, headers=headers, query_string=b'', scheme='http', root_path='')
        messages = []

        async def receive():
            return {'type': 'http.request', 'body': req.body, 'more_body': False}

        async def send(message):
            messages.append(message)

        await app.app(scope, receive, send)
        return messages[0]['status'], json.loads(messages[1]['body'])

    async def run():
        media = Path(app.CFG.media_dir)
        assert media.is_relative_to(Path(home))
        media.mkdir(parents=True, exist_ok=True)
        with patch.object(app.store, 'tasks', {}), \
                patch.object(app.store, 'accounts', []), patch.object(app, 'threading') as threads:
            start = threads.Thread.return_value.start
            header = {'Idempotency-Key':'same'}
            data = {'prompt':'scene', 'seconds':'6'}
            def upload(filename, data=b'\x89PNG\r\n\x1a\nsample'):
                return [('input_reference', (filename, data, 'image/png'))]

            status, first = await post('/v1/videos', files=upload('a.png'), data=data, headers=header)
            assert status == 200, first
            status, again = await post('/v1/videos/generations', files=upload('b.png'), data=data, headers=header)
            assert again['id'] == first['id']
            assert (await post('/v1/videos', files=upload('c.png', b'changed'), data=data, headers=header))[0] == 409
            assert (await post('/v1/videos', files=upload('empty', b''), data=data))[0] == 400
            assert (await post('/v1/videos', files=upload('x'), data=dict(data,duration='7')))[0] == 400
            assert (await post('/v1/videos', json={'prompt':'json'}))[0] == 200
            assert start.call_count == 2
            for shot, state in enumerate(('completed','processing','failed','completed'),1):
                task = app.store.create_task('video', 'test', batch='b', shot=shot)
                app.store.update_task(task['id'], status=state, result={'filename':str(shot)+'.mp4'})
            (media/'1.mp4').write_bytes(b'media')
            path = '/v1/videos/batch/resume'
            plan = dict(batch='b', shots=[dict(shot=i,prompt='x') for i in range(1,6)])
            status, preview = await post(path,json=plan)
            assert status == 200 and [v['action'] for v in preview['shots']] == ['skip','skip','review','review','submit'], preview
            assert start.call_count == 2
            status, submitted = await post(path,json=dict(plan,dry_run=False))
            assert submitted['shots'][-1]['action'] == 'accepted'
            status, resumed = await post(path,json=dict(plan,dry_run=False))
            assert resumed['shots'][-1]['id'] == submitted['shots'][-1]['id']
            assert start.call_count == 3
            assert (await post(path,json=dict(plan,shots=plan['shots']*2)))[0] == 400
            print('PASS multipart, JSON, idempotency, failed/missing review, resume')
    asyncio.run(run())
