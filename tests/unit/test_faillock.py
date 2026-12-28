import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from tropo import faillock as f

HEADER = 'alice:\nWhen                Type  Source                                           Valid\n'
SAMPLE = HEADER + '2026-12-28 12:25:15 SVC   polkit-1                                             V\n'


class Math(unittest.TestCase):
    def test_config(self):
        self.assertEqual(f.parse_policy('# deny = 8\n# unlock_time=0\n'), f.Policy())
        self.assertEqual(f.parse_policy('deny = 4 # own\n unlock_time=1200\nfail_interval=90'), f.Policy(4, 90, 1200))
        for config in ('unlock_time=0', 'unlock_time=never', 'deny=0', 'deny=65536', 'unlock_time=604801',
                       'fail_interval=no', 'deny=3\ndeny=4', 'admin_group=wheel', 'dir=/custom', 'even_deny_root', 'silent'):
            with self.subTest(config=config):
                self.assertIsNone(f.parse_policy(config))

    def test_boundary_and_sort(self):
        policy = f.Policy(3, 10, 20)
        # Latest is not last in file; only entries strictly within fail_interval count.
        self.assertEqual(f.calculate([100, 91, 90], policy, 100), f.LockState(2, 3, 20, None))
        self.assertEqual(f.calculate([91, 100, 92], policy, 120), f.LockState(3, 3, 20, 121))
        self.assertEqual(f.calculate([91, 100, 92], policy, 121), f.LockState(0, 3, 20, None))
        self.assertEqual(f.calculate([90, 91], policy, 100), f.LockState(1, 3, 20, None))
        self.assertIsNone(f.calculate([110], policy, 100))

    def test_tally(self):
        self.assertEqual(f.parse_tally(HEADER, 'alice'), [])
        self.assertEqual(f.parse_tally(SAMPLE, 'alice'), [1798460715])
        self.assertEqual(f.parse_tally(SAMPLE + '2026-12-28 12:25:16 SVC polkit-1 I\n', 'alice'), [1798460715])
        for output in ('', 'мусор', SAMPLE + 'bad\n', SAMPLE.replace('alice:', 'bob:'), SAMPLE.replace('When', 'Когда'),
                       SAMPLE.replace('12:25:15', '99:25:15'), SAMPLE.replace(' V\n', ' X\n')):
            with self.subTest(output=output):
                self.assertIsNone(f.parse_tally(output, 'alice'))

    def test_warning(self):
        self.assertEqual(f.warning(f.LockState(2, 3, 600, None)),
                         'Осталась одна попытка. Ещё одна отмена или ошибка, и пароль закроется на 10 минут.')
        self.assertIn('20 минут', f.warning(f.LockState(4, 5, 1200, None)))
        self.assertEqual(f.warning(f.LockState(2, 3, 600, None), after=True), '')
        self.assertEqual(f.warning(None), '')
        self.assertEqual(f.warning(f.LockState(0, 3, 600, None)), '')
        message = f.warning(f.LockState(3, 3, 600, 1798461316), after=True)
        self.assertIn('было три отмены или ошибки', message)
        self.assertIn('не блокируй экран', message)


class Reader(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(f.os, 'getuid', return_value=1000))
        self.enterContext(patch.object(f.os, 'geteuid', return_value=1000))
        self.enterContext(patch.object(f.pwd, 'getpwuid', return_value=SimpleNamespace(pw_name='alice')))
        self.enterContext(patch.object(f.time, 'time', return_value=1798460716))
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(f, 'TALLY', self.home))
        self.file = self.home / 'alice'
        self.file.touch()
        original_lstat = Path.lstat

        def lstat(path, *args, **kwargs):
            ret = original_lstat(path, *args, **kwargs)
            if path == self.home:
                return SimpleNamespace(st_mode=0o40755, st_uid=0)
            if path == self.file:
                return SimpleNamespace(st_mode=0o100660, st_uid=1000, st_gid=0)
            return ret

        self.enterContext(patch.object(Path, 'lstat', lstat))
        self.auth = self.enterContext(patch.object(f, '_auth',
                                                 side_effect=lambda n: f.POLKIT_AUTH if n == 'polkit-1' else f.SYSTEM_AUTH))
        self.read = self.enterContext(patch.object(f, '_read', side_effect=lambda p: 'alice:x:1000:1000::/home/alice:/bin/bash\n'
                                                 if p == f.PASSWD else '# deny=3\n'))
        self.run = self.enterContext(patch.object(f.subprocess, 'run',
                                                return_value=SimpleNamespace(returncode=0, stdout=SAMPLE, stderr='')))

    def test_read_own_once_and_c_locale(self):
        with patch.dict(os.environ, {'LC_ALL': 'ru_RU.UTF-8', 'TZ': 'Europe/Berlin'}):
            self.assertEqual(f.state(), f.LockState(1, 3, 600, None))
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0], [f.FAILLOCK, '--user', 'alice'])
        self.assertEqual(self.run.call_args.kwargs['env']['LC_ALL'], 'C')
        self.assertEqual(self.run.call_args.kwargs['env']['TZ'], 'UTC')
        self.assertEqual(self.run.call_args.kwargs['timeout'], 1)

    def test_empty_table(self):
        self.run.return_value.stdout = HEADER
        self.assertEqual(f.state(), f.LockState(0, 3, 600, None))

    def test_absent_tally_does_not_create_file(self):
        self.file.unlink()
        self.assertEqual(f.state(), f.LockState(0, 3, 600, None))
        self.run.assert_not_called()
        self.assertFalse(self.file.exists())

    def test_cannot_read_means_unknown(self):
        for error in (FileNotFoundError(), subprocess.TimeoutExpired(f.FAILLOCK, 1), PermissionError()):
            self.run.side_effect = error
            self.assertIsNone(f.state())
        self.run.side_effect = None
        self.run.return_value.returncode = 1
        self.assertIsNone(f.state())
        self.run.return_value.returncode = 0
        self.run.return_value.stderr = 'warning'
        self.assertIsNone(f.state())

    def test_unknown_auth_stack(self):
        self.auth.side_effect = lambda _: ('auth required pam_unix.so',)
        self.assertIsNone(f.state())
        self.run.assert_not_called()

    def test_unknown_policy(self):
        self.read.side_effect = lambda p: 'alice:x:1000:1000::/home/alice:/bin/bash\n' if p == f.PASSWD else 'unlock_time=0'
        self.assertIsNone(f.state())
        self.run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
