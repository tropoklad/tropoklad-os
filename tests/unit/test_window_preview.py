import io
import json
import os
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import call, patch

SRC = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(SRC))
from tropo import actions, agent, cli, engine, known  # noqa: E402


class Preview(unittest.TestCase):
    goal = "нет звука"
    muted = known.Problem("звук выключен", steps=(("sound_on", {}),))

    def setUp(self):
        self.local = self.enterContext(patch.object(known, "local", return_value=(self.muted, [])))
        self.apply = self.enterContext(patch.object(engine, "apply", return_value=engine.Outcome(1, True, "")))
        self.enterContext(patch.object(actions, "proven", return_value=True))
        self.strong = self.enterContext(patch.object(agent, "strong"))
        self.sudo = self.enterContext(patch.object(subprocess, "call"))

    def run_do(self, *args, answer="", goal=None):
        raw = json.dumps(self.goal if goal is None else goal) + "\n" + answer
        with patch.object(sys, "stdin", io.StringIO(raw)), redirect_stdout(io.StringIO()) as out, \
                patch.object(os, "geteuid", return_value=int("--preview" in args)):
            self.assertEqual(cli.main(["do", *args]), 0)
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_read_only(self):
        self.local.return_value = known.Problem("Совет"), []
        self.assertEqual(self.run_do("--preview"), [{"end": "Совет"}])
        self.local.return_value = None, []
        self.assertEqual(self.run_do("--preview"), [{"unknown": True}])
        self.strong.assert_not_called()
        self.apply.assert_not_called()
        self.sudo.assert_not_called()

    def test_once(self):
        offer, = self.run_do("--preview")
        self.assertEqual(set(offer), {"ask", "digest"})
        self.assertIn("Звук выключен. Предлагаю включить звук", offer["ask"])
        self.assertIn("Откат", offer["ask"])
        self.apply.assert_not_called()
        end, = self.run_do("--lines", "--approved", offer["digest"])
        self.assertIn("Сделано", end["end"])
        self.assertEqual(self.local.call_args_list, [call(self.goal), call(self.goal, full=True)])
        self.apply.assert_called_once_with(list(self.muted.steps), self.goal, self.muted.text, "человек")

    def test_unknown_uses_agent(self):
        self.local.return_value = None, []
        self.strong.return_value = agent.Report(self.goal, "Ответ")
        self.assertEqual(self.run_do("--lines"), [{"end": "Ответ"}])
        self.strong.assert_called_once()

    def test_changed(self):
        digest = self.run_do("--preview")[0]["digest"]
        for new in (known.Problem("громкость на нуле", steps=self.muted.steps),
                    known.Problem(self.muted.text, steps=(("sound_on", {"other": "value"}),))):
            self.local.return_value = new, []
            ask, end = self.run_do("--lines", "--approved", digest, answer="нет")
            self.assertIn("Предлагаю", ask["ask"])
            self.assertIn("ничего не менял", end["end"])
        self.apply.assert_not_called()

    def test_new_consent(self):
        digest = self.run_do("--preview")[0]["digest"]
        new = known.Problem("нет программы", steps=(("install_package", {"package": "vlc"}),))
        self.local.return_value = new, []
        ask, _ = self.run_do("--lines", "--approved", digest, answer="да")
        self.assertIn("vlc", ask["ask"])
        self.apply.assert_called_once_with(list(new.steps), self.goal, new.text, "человек")

    def test_gone(self):
        digest = self.run_do("--preview")[0]["digest"]
        for new in (None, known.Problem("Уже работает")):
            self.local.return_value = new, []
            end, = self.run_do("--lines", "--approved", digest)
            self.assertTrue(end["end"])
        self.strong.assert_not_called()
        self.apply.assert_not_called()

    def test_untrusted(self):
        digest = self.run_do("--preview")[0]["digest"]
        for token in (digest, "bad"):
            ask, _ = self.run_do("--lines", "--approved", token, goal="другая просьба")
            self.assertIn("ask", ask)
        with self.assertRaises(cli.TropoError):
            cli._phrase(json.dumps({"steps": self.muted.steps, "goal": self.goal}))
        self.apply.assert_not_called()

    def test_terminal(self):
        with patch.object(cli, "yes", return_value=False) as ask, patch.object(os, "geteuid", return_value=0), \
                redirect_stdout(io.StringIO()):
            cli.main(["do", self.goal])
        ask.assert_called_once()
        self.apply.assert_not_called()


class Helper(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_RUNTIME_DIR=str(home)))
        self.folder = home / "tropo-window"
        self.folder.mkdir()
        self.file = self.folder / "key-1-2"
        self.file.write_text(json.dumps("тайная просьба"))
        self.helper = home / "window"
        self.program = home / "tropo"
        self.helper.write_text((SRC / "lib/window").read_text().replace("/usr/bin/tropo", str(self.program)))

    def preview(self, script):
        self.program.write_text("#!/bin/bash" + "\n" + script)
        self.program.chmod(0o700)
        result = subprocess.run(["bash", self.helper, "preview", self.file.name], capture_output=True, text=True, timeout=5)
        self.assertFalse(self.file.exists())
        self.assertFalse((self.folder / "lock").exists())
        return result

    def test_private(self):
        result = self.preview('echo "$@"; cat')
        args, payload = result.stdout.splitlines()
        self.assertEqual(args, "do --preview")
        self.assertEqual(json.loads(payload), "тайная просьба")

    def window(self, *args):
        return subprocess.check_output([self.helper, *args], text=True, timeout=3)

    def until(self, word):
        for _ in range(100):
            out = self.window('read')
            if word in out:
                return out
            time.sleep(0.02)
        self.fail(out)

    def test_password_only_before_reply(self):
        home = self.helper.parent
        self.enterContext(patch.dict(os.environ, PATH=f"{home}:{os.environ['PATH']}"))
        self.helper.chmod(0o700)
        pkexec = home / 'pkexec'
        pkexec.write_text("""#!/bin/bash
read -rt 5 || exit 127
[[ $REPLY == exec ]] && exec "$@"
echo '{"say":"Работаю"}'
read -rt 5 || exit 127
""")
        pkexec.chmod(0o700)
        self.window('start', 'do')
        token = json.loads(self.until('password'))['password']
        self.assertIn(token, self.window('read', 'join'))
        self.window('cancel', token)
        self.assertIn('"fail": 126', self.until('"over"'))
        self.window('start', 'do')
        current = json.loads(self.until('password'))['password']
        with self.assertRaises(subprocess.CalledProcessError):
            self.window('cancel', token)
        self.window('answer', 'да')
        self.assertNotIn('password', self.until('Работаю'))
        with self.assertRaises(subprocess.CalledProcessError):
            self.window('cancel', current)
        self.window('answer', 'да')
        self.assertNotIn('fail', self.until('"over"'))
        # После exec даже молчаливую команду уже нельзя отменить кнопкой пароля.
        ready = home / 'ready'
        self.program.write_text('#!/bin/bash\ntouch "$XDG_RUNTIME_DIR/ready"\nread -rt 5\n')
        self.program.chmod(0o700)
        for mode in ('start', 'plain'):
            self.window(mode, 'report')
            if mode == 'start':
                token = json.loads(self.until('password'))['password']
                self.window('answer', 'exec')
            for _ in range(100):
                if ready.exists():
                    break
                time.sleep(0.02)
            ready.unlink()
            self.assertEqual(json.loads(self.window('read')), {'running': True})
            with self.assertRaises(subprocess.CalledProcessError):
                self.window('cancel', token)
            self.window('answer', 'да')
            self.assertNotIn('fail', self.until('"over"'))

    def test_cancel_password(self):
        home = self.helper.parent
        pkexec = home / "pkexec"
        pkexec.write_text("""#!/bin/bash
echo "$@" > "$XDG_RUNTIME_DIR/args"
exit 126
""")
        pkexec.chmod(0o700)
        self.helper.chmod(0o700)
        token = "a" * 64
        with patch.dict(os.environ, PATH=f"{home}:{os.environ['PATH']}"):
            subprocess.run([self.helper, "start", self.file.name, "do", "--lines", "--approved", token], check=True)
            for _ in range(100):
                out = subprocess.check_output([self.helper, "read"], text=True, timeout=2)
                if '"over"' in out:
                    break
                time.sleep(0.02)
        self.assertFalse(self.file.exists())
        self.assertEqual((home / "args").read_text().split(), [str(self.program), "do", "--lines", "--approved", token])
        self.assertIn('"fail": 126', out)
        self.assertIn('"over": true', out)

    def _auth_fixture(self):
        home = self.helper.parent
        checker = home / 'faillock.py'
        checker.write_text(r"""import json, os, sys
from pathlib import Path
folder = Path(os.environ['XDG_RUNTIME_DIR'])
with (folder / 'checks').open('a') as log:
    log.write(sys.argv[1] + '\n')
if sys.argv[1] == 'before' and (folder / 'warn').exists():
    print(json.dumps({'auth_warning': 'Осталась одна попытка.', 'auth_token': sys.argv[2]}))
elif sys.argv[1] == 'after' and (folder / 'locked').exists():
    print(json.dumps({'auth_locked': 'Пароль закрыт до 13:45.'}))
""")
        self.helper.write_text(self.helper.read_text().replace('/usr/lib/tropo/app/tropo/faillock.py', str(checker)))
        self.helper.chmod(0o700)
        pkexec = home / 'pkexec'
        pkexec.write_text('#!/bin/bash\necho called >>"$XDG_RUNTIME_DIR/pkexec-calls"\nexit 126\n')
        pkexec.chmod(0o700)
        self.enterContext(patch.dict(os.environ, PATH=f"{home}:{os.environ['PATH']}"))
        return home

    def _gate(self):
        self.window('start', 'do')
        return next(json.loads(line)['auth_token'] for line in self.until('auth_token').splitlines() if 'auth_token' in line)

    def test_auth_warning_requires_explicit_try_and_reads_once_after_failure(self):
        home = self._auth_fixture()
        (home / 'warn').touch()
        (home / 'locked').touch()
        token = self._gate()
        self.assertFalse((home / 'pkexec-calls').exists())
        self.assertEqual((home / 'checks').read_text().splitlines(), ['before'])
        self.window('read')
        self.window('read')
        with self.assertRaises(subprocess.CalledProcessError):
            self.window('auth-answer', '0-0', 'try')
        self.assertFalse((home / 'pkexec-calls').exists())
        self.window('auth-answer', token, 'try')
        out = self.until('"over"')
        self.assertIn('auth_locked', out)
        self.assertIn('"fail": 126', out)
        self.assertEqual((home / 'pkexec-calls').read_text().splitlines(), ['called'])
        self.assertEqual((home / 'checks').read_text().splitlines(), ['before', 'after'])
        with self.assertRaises(subprocess.CalledProcessError):
            self.window('auth-answer', token, 'try')

    def test_auth_cancel_does_not_launch_and_next_request_after_unlock(self):
        home = self._auth_fixture()
        (home / 'warn').touch()
        token = self._gate()
        self.window('auth-answer', token, 'cancel')
        self.assertIn('ничего не менял', self.until('"over"'))
        self.assertFalse((home / 'pkexec-calls').exists())
        self.assertEqual((home / 'checks').read_text().splitlines(), ['before'])
        (home / 'warn').unlink()
        self.window('start', 'do')
        out = self.until('"fail": 126')
        self.assertNotIn('auth_warning', out)
        self.assertNotIn('auth_locked', out)
        self.assertEqual((home / 'checks').read_text().splitlines(), ['before', 'before', 'after'])

    def test_plain_no_faillock_check(self):
        home = self._auth_fixture()
        (home / 'warn').touch()
        self.program.write_text('#!/bin/bash\necho done\n')
        self.program.chmod(0o700)
        self.window('plain', 'report')
        self.assertIn('done', self.until('"over"'))
        self.assertFalse((home / 'checks').exists())
        self.assertFalse((home / 'pkexec-calls').exists())

    def test_timeout(self):
        self.assertNotEqual(self.preview("sleep 30").returncode, 0)
