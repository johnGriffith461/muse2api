"""Offline checks for passive late results and verified restart recovery."""
import copy
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import MuseEngine, MuseGenerationError, MuseResultUnavailable
from generation_timing import TaskDiagnostics, current_attempt, verified_video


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
        self.assertEqual(snapshot['attempts'][0]['extra_seconds'], 120)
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

    def test_no_extension_when_explicit(self):
        with self.assertRaises(MuseGenerationError):
            self.generate(0)
        self.assertNotIn('checking', self.diag.data['attempts'][0]['events'])

    def test_no_resubmission(self):
        with self.assertRaises(MuseGenerationError):
            self.generate(120, ready=False)
        self.engine._send.assert_called_once()
        self.engine._composer_unsent.assert_not_called()
        self.assertEqual(self.diag.data['attempts'][0]['extra_seconds'], 120)


if __name__ == '__main__':
    unittest.main()
