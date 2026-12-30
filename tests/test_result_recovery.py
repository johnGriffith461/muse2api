"""Offline checks for passive late results and verified restart recovery."""
import copy
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import MuseEngine, MuseGenerationError, MuseResultUnavailable
from generation_timing import TaskDiagnostics, current_attempt, verified_video, video_quality, video_phases


class LateResultTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.directory = Path(root.name)
        self.engine = MuseEngine(SimpleNamespace(profile_dir=root.name, media_dir=root.name))
        self.engine.attachments = Mock(return_value=[])
        self.engine._agent_count = Mock(return_value=0)
        self.engine._send = Mock(return_value='clicked')
        self.engine._debug_dump = Mock()
        self.engine._scroll_bottom = Mock()
        self.engine.extract_bytes = Mock(return_value=(b'fixture', 'video/mp4', 'test.mp4'))
        self.store = Mock()
        self.diag = TaskDiagnostics(self.store, 'task_a', 600, allow_late=True)
        self.diag.event(1, 'begin', (2, 239))
        token = current_attempt.set(lambda event, value: self.diag.event(1, event, value))
        self.addCleanup(current_attempt.reset, token)

    def generate(self, window, ready=True, ready_at=3, deadline=2, reply='{}'):
        clock = [0.0]
        def sleep(seconds):
            clock[0] += seconds
        def attachments():
            if ready and clock[0] > ready_at:
                return [dict(tid='video', vSrc='blob:result', hasVideo=True, w=1280, h=720)]
            return []
        self.engine.attachments.side_effect = attachments
        self.engine.page = Mock()
        self.engine.page.js.return_value = reply
        self.engine._composer_unsent = Mock(side_effect=AssertionError('unexpected retry'))
        with patch('engine.time.time', lambda: clock[0]), patch('engine.time.monotonic', lambda: clock[0]), \
                patch('engine.time.sleep', sleep):
            return self.engine._generate_attached('sample', 'video', deadline, None, None, set(), window)

    @staticmethod
    def clip(ms):
        body = bytes(12) + (1000).to_bytes(4, 'big') + ms.to_bytes(4, 'big')
        return b'\x00\x00\x00$moov\x00\x00\x00\x1cmvhd' + body

    def replay(self, clips, deadline=300, stop=None, excluded=(), poster=False):
        self.now = 0
        def advance(seconds):
            self.now += seconds

        def attachments():
            if poster:
                return [dict(tid='video', videoWrapper=True, src='poster')] if self.now else []
            return [dict(tid='video', vSrc=src, w=1280, h=720) for src, (at, _, _) in clips.items()
                    if self.now >= at]

        def native(src, *args):
            _, ms, mode = clips[src]
            if mode == 'native':
                path = self.directory / 'native.mp4'
                path.write_bytes(self.clip(ms))
                return str(path)
            return None

        def buffered(src, **kwargs):
            _, ms, mode = clips[src]
            if mode == 'broken':
                raise OSError()
            return self.clip(ms), 'video/mp4', 'test.mp4'

        self.engine.attachments.side_effect = attachments
        self.engine._save_selected_video = Mock(side_effect=native)
        self.engine.extract_bytes.side_effect = buffered
        self.engine._download_fallback = Mock(return_value=None)
        self.engine._close_viewer = Mock()
        self.engine._open_video_viewer = Mock(side_effect=lambda *a, **kw:
            dict(src='short' if self.now < 55 else 'full', w=1280, h=720))
        self.engine.page = Mock()
        self.engine.page.js.return_value = '{}'
        hashes = {hashlib.sha256(self.clip(ms)).hexdigest() for ms in excluded}
        with patch('engine.time.time', lambda: self.now), patch('engine.time.monotonic', lambda: self.now), \
                patch('engine.time.sleep', advance), patch('tempfile.tempdir', str(self.directory)):
            result = self.engine._generate_attached('sample', 'video', deadline, None, stop, hashes,
                                                    requested_seconds=22)
        self.engine._send.assert_called_once()
        self.assertEqual(list(self.directory.iterdir()), [Path(result['path'])])
        receipts = [c for c in self.store.update_task.call_args_list
                    if c.kwargs['diagnostics']['attempts'][0]['events'].get('receipt') is not None]
        self.assertEqual(len(receipts), 2)  # receipt then published
        task = dict(id='task_a', kind='video', status='processing', diagnostics=self.diag.data)
        self.assertEqual(verified_video(task, self.directory)['filename'], result['filename'])
        return Path(result['path']).read_bytes()

    def test_short_then_complete(self):
        data = self.replay({'short': (0.5, 11000, 'native'), 'full': (17, 22000, 'blob')})
        self.assertEqual(data, self.clip(22000))
        self.assertLess(self.now, 18)
        row = self.diag.data['attempts'][0]
        self.assertEqual([s['seconds'] for s in row['duration_check']['samples']], [11, 22])
        phases = video_phases(dict(diagnostics=self.diag.data))
        self.assertGreater(phases['duration_check'], 16)
        self.assertEqual(phases['save'], 0)

    def test_short_only_respects_explicit_timeout(self):
        self.assertEqual(self.replay({'short': (0.5, 11000, 'blob')}, deadline=8), self.clip(11000))
        self.assertEqual(self.now, 8)

    def test_new_candidates_do_not_restart_window(self):
        data = self.replay({'first': (0.5, 11000, 'blob'), 'better': (52, 19000, 'native'),
                            'worse': (99, 12000, 'native'), 'late': (124, 22000, 'blob')})
        self.assertEqual(data, self.clip(19000))
        self.assertAlmostEqual(self.now, 120.6)

    def test_unreadable_followup_keeps_short(self):
        data = self.replay({'first': (0.5, 11000, 'native'), 'broken': (3, 0, 'broken')})
        self.assertEqual(data, self.clip(11000))
        self.engine._download_fallback.assert_called_once()

    def test_same_poster_updated_source(self):
        data = self.replay({'short': (0, 11000, 'blob'), 'full': (55, 22000, 'native')}, poster=True)
        self.assertEqual(data, self.clip(22000))
        self.assertLessEqual(self.engine._open_video_viewer.call_count, 5)
        self.assertEqual(self.engine._close_viewer.call_count, self.engine._open_video_viewer.call_count)

    def test_duration_reference_and_tolerance(self):
        data = self.replay({'short': (0.5, 11000, 'blob'), 'ref': (2, 22000, 'native'),
                            'match': (4, 21500, 'native')}, excluded=[22000])
        self.assertEqual(data, self.clip(21500))
        self.assertLess(self.now, 5)

    def test_matching_first_has_no_extra_wait(self):
        self.assertEqual(self.replay({'match': (0.5, 22000, 'blob')}), self.clip(22000))
        self.assertEqual(self.now, 0.6)
        self.assertNotIn('duration_check', self.diag.data['attempts'][0])

    def test_cancel_while_checking(self):
        stop = Mock()
        stop.is_set.side_effect = lambda: self.now > 2
        with self.assertRaises(MuseGenerationError):
            self.replay({'short': (0.5, 11000, 'native')}, stop=stop)
        self.assertEqual(list(self.directory.iterdir()), [])
        self.assertNotIn('receipt', self.diag.data['attempts'][0])

    def test_claim_before_attachment(self):
        result = self.generate(120, ready_at=65, deadline=90, reply='{"cnt":1,"txt":"视频已生成，等待附件加载。"}')
        self.assertEqual(result['kind'], 'video')
        self.assertIn('awaiting_file', self.diag.data['attempts'][0]['events'])
        self.engine._send.assert_called_once()

    def test_transient_file_read(self):
        self.engine.extract_bytes.side_effect = [OSError(), (b'fixture', 'video/mp4', 'test.mp4')]
        self.engine._download_fallback = Mock(return_value=None)
        result = self.generate(120)
        self.assertEqual(result['kind'], 'video')
        self.engine._download_fallback.assert_called_once()
        self.engine._send.assert_called_once()
        self.assertIn('retry_read', self.diag.data['attempts'][0]['events'])

    def test_permanent_file_read_failure(self):
        self.engine.extract_bytes.side_effect = OSError()
        self.engine._download_fallback = Mock(return_value=None)
        with self.assertRaises(MuseResultUnavailable):
            self.generate(120)
        self.assertEqual(self.engine.extract_bytes.call_count, 4)
        self.engine._download_fallback.assert_called_once()
        self.engine._send.assert_called_once()

    def test_native_video_receipt(self):
        import hashlib
        import re
        self.engine._ensure_local().download_dir = str(self.directory)
        def save(script, **kwargs):
            if 'createObjectURL' not in script:
                return '{}'
            name = re.search(r'muse-save-[a-f0-9]{32}', script).group()
            (self.directory / (name + '.mp4')).write_bytes(b'video')
            return dict(ext='.mp4', size=5, read_ms=15)
        with patch.object(self.engine, '_wait_attachment', return_value=dict(vSrc='blob:video')):
            self.engine.page = Mock()
            self.engine.page.js.side_effect = save
            import time
            result = self.engine._generate_attached('test', 'video', time.monotonic()+10, None, None, set())
        self.engine.extract_bytes.assert_not_called()
        self.assertEqual(Path(result['path']).read_bytes(), b'video')
        row = self.diag.data['attempts'][0]
        self.assertEqual(row['receipt']['sha256'], hashlib.sha256(b'video').hexdigest())
        self.assertEqual(row['browser_read'], 0.015)
        self.assertIn('published', row['events'])

    def test_budget(self):
        self.assertEqual([self.diag.late_window(n) for n in [600, 239, 20]], [120, 241, 300])
        self.assertEqual(TaskDiagnostics(self.store, 'explicit', 100).late_window(100), 0)

    def test_late_result_and_restart(self):
        result = self.generate(120)
        self.engine._send.assert_called_once()
        snapshot = self.store.update_task.call_args.kwargs['diagnostics']
        task = dict(kind='video', id='task_a', status='processing', diagnostics=snapshot)
        self.assertEqual(snapshot['attempts'][0]['extra_seconds'], 45)
        for status in ['processing', 'failed']:
            restored = verified_video(dict(task, status=status), self.directory)
            self.assertEqual(restored['filename'], result['filename'])
        for changes in [dict(id='task_b'), dict(status='completed'), dict(result={'filename':'other'})]:
            self.assertIsNone(verified_video(dict(task, **changes), self.directory))
        ambiguous = copy.deepcopy(task)
        ambiguous['diagnostics']['attempts'] *= 2
        self.assertIsNone(verified_video(ambiguous, self.directory))
        path = Path(result['path'])
        path.write_bytes(b'altered')
        self.assertIsNone(verified_video(task, self.directory))
        path.unlink()
        self.assertIsNone(verified_video(task, self.directory))

    def test_duration_and_cache_invalidation(self):
        path = self.directory / 'clip.mp4'
        clip = self.clip
        task = dict(kind='video', status='completed', result={'filename':path.name},
                    api_prompt='全新文生视频创作：生成一个视频（时长严格为 24 秒）：场景')
        path.write_bytes(clip(20040))
        self.assertEqual(video_quality(task, self.directory)['difference_seconds'], -3.96)
        self.assertEqual(video_quality(task, self.directory)['status'], 'short')
        path.write_bytes(clip(24040) + bytes(4))
        self.assertEqual(video_quality(task, self.directory)['status'], 'match')
        self.assertEqual(video_quality(dict(task,duration=22), self.directory)['status'], 'long')
        path.unlink()
        self.assertEqual(video_quality(task, self.directory)['status'], 'unknown')

    def test_observed_times_exclude_incomplete_attempts(self):
        marks = dict(waiting=11, reply=12, video_card=99, candidate=102, published=102.3)
        success = dict(start=1, result='success', events=marks)
        phases = video_phases(dict(diagnostics=dict(attempts=[success, dict(events={})])))
        self.assertEqual(phases, dict(prepare=10, first_reply=1, await_media=87,
                                      preview_to_source=3, save=0.3))

    def test_viewer_limit_preserves_late_source(self):
        clock = [0.0]
        self.engine.page = Mock()
        self.engine.page.js.return_value = '{}'
        self.engine._open_video_viewer = Mock(return_value=None)
        self.engine.attachments.side_effect = lambda: [
            dict(tid='video', videoWrapper=True, src='poster', vSrc='new' if clock[0] >= 22 else '', w=1280, h=720)]
        with patch('engine.time.time', lambda: clock[0]), patch('engine.time.sleep',
                lambda n: clock.__setitem__(0, clock[0] + n)):
            att = self.engine._wait_attachment('', 24, 'video', video_signals=set())
        self.assertEqual(att['vSrc'], 'new')
        self.assertEqual(self.engine._open_video_viewer.call_count, 4)
        self.assertLess(self.engine._open_video_viewer.call_args.kwargs['timeout'], 10)

    def test_lost_click_reply_does_not_repeat(self):
        from engine import MuseSubmissionUnknown
        page = self.engine.page = Mock()
        page.js.side_effect = ['{"x":2,"y":3}', 5, TimeoutError()]
        with patch('engine.time.sleep'):
            with self.assertRaises(MuseSubmissionUnknown):
                MuseEngine._send(self.engine, 'hello')
        self.assertEqual(page.js.call_count, 3)
        self.assertTrue(all(c.args[0] != "Input.dispatchKeyEvent" for c in page.send.call_args_list))

    def test_preview_recheck(self):
        clock = [0.0]
        def sleep(seconds):
            clock[0] += seconds
        self.engine.page = Mock()
        self.engine.page.js.return_value = '{}'
        self.engine.attachments.return_value = [dict(tid='video',videoWrapper=True,src='poster')]
        self.engine._open_video_viewer = Mock(side_effect=[None,dict(src='video',w=1280,h=720)])
        with patch('engine.time.time',lambda:clock[0]), patch('engine.time.sleep',sleep):
            att = self.engine._wait_attachment('',10,'video',video_signals=set())
        self.assertEqual(att['vSrc'],'video')
        self.assertLess(clock[0],4)
        self.assertIn('video_card',self.diag.data['attempts'][0]['events'])

    def test_no_extension_when_explicit(self):
        with self.assertRaises(MuseGenerationError):
            self.generate(0)
        self.assertNotIn('checking', self.diag.data['attempts'][0]['events'])

    def test_no_resubmission(self):
        with self.assertRaises(MuseGenerationError):
            self.generate(120, ready=False)
        self.engine._send.assert_called_once()
        self.engine._composer_unsent.assert_not_called()
        self.assertEqual(self.diag.data['attempts'][0]['extra_seconds'], 45)

    def test_text_only_timeout_uses_short_grace(self):
        with self.assertRaisesRegex(MuseGenerationError, '等待生成超时'):
            self.generate(258, ready=False, deadline=222, reply='{"cnt":1,"txt":"收到","stop":true}')
        self.assertEqual(self.diag.data['attempts'][0]['extra_seconds'], 45)
        self.engine._send.assert_called_once()

    def test_progress_keeps_late_delivery(self):
        result = self.generate(258, deadline=222, ready_at=450,
                               reply='{"cnt":1,"txt":"正在生成视频，请稍候。","stop":true}')
        self.assertEqual(result['kind'], 'video')
        self.assertEqual(self.diag.data['attempts'][0]['extra_seconds'], 258)
        self.engine._send.assert_called_once()

    def test_success_claim_keeps_late_delivery(self):
        result = self.generate(258, deadline=222, ready_at=300,
                               reply='{"cnt":1,"txt":"视频已生成，等待附件加载。"}')
        self.assertEqual(result['kind'], 'video')
        self.assertEqual(self.diag.data['attempts'][0]['extra_seconds'], 258)
        self.engine._send.assert_called_once()


if __name__ == '__main__':
    unittest.main()
