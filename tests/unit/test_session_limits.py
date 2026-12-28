"""Нечётные строки рабочие, чётные отложены. Все примеры остаются текстом."""
import random
import sys
import unittest
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from tropo import base, session

ACTIONS = ('systemctl restart dbus', 'reboot', 'loginctl terminate-user kolya', 'pkill -u kolya',
           'systemctl isolate multi-user.target')


class Advice(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(session, 'sh', lambda *a, **kw: base.Done(1, '')))

    def sample(self, offset):
        for name, size in [('forms', 40), ('daily', 150)]:
            lines = Path(__file__).with_name(f'session_{name}.txt').read_text().splitlines()
            self.assertEqual(len(set(lines)), size)
            for line in lines[offset::2]:
                for text in ([line.format(a) for a in ACTIONS] if name == 'forms' else [line]):
                    with self.subTest(text=text):
                        self.assertEqual(bool(session.command(text)), name == 'forms')

    def test_work(self):
        self.sample(0)

    def test_reserved(self):
        self.sample(1)

    def test_repeat(self):
        for text in ("echo 'sh /tmp/a; sh /tmp/a' > /tmp/a; sh /tmp/a",
                     "echo 'if nmcli; then sh wifi; else sh wifi; fi' > wifi; sh wifi"):
            self.assertFalse(session.command(text))
        for text in ("echo 'sh a; sh a; reboot' >a; sh a",
                     "echo reboot >a; nohup sh a",
                     '''python3 -c "print('reboot')" | sh''',
                     "echo 'sh b' >a; echo ls >b; sh a; echo reboot >b; sh a",
                     "u=cups; sh -c 'systemctl restart $u'; u=dbus; sh -c 'systemctl restart $u'",
                     "echo ls | sh -c sh; echo reboot | sh -c sh",
                     "sh -c 'echo reboot'; sh -c 'echo reboot' | sh"):
            self.assertTrue(session.command(text), text)
        self.assertIn('проверить', session.command('echo x >a; ' + 'cat a a >a; ' * 30))

    def test_redirect(self):
        for io in ('2>x', '2>> x', '&>x', '&>> x', '>&2', '2>&1', '<&-', '>|x', '{fd}>x', '>/dev/null 2>&1', '12>x'):
            for name in ('pkill', 'killall'):
                self.assertTrue(session.command(f'{name} -u kolya {io} || true'), io)
                self.assertFalse(session.command(f'{name} -u kolya app {io}'), io)
        self.assertFalse(session.command('pkill -u kolya 2 >x'))
        for io in ('1>', '&>', '&>>', '>|', '1>>'):
            self.assertTrue(session.command(f'echo reboot {io}x 2>&1; sh x'), io)

    def test_patterns(self):
        for p in ('', '.', '.*', '^', 'kwin', 'gnome-shell', '/usr/bin/kwin_wayland', 'plasma', 'kwin.wayland'):
            self.assertTrue(session.command(f"pkill -u kolya -f '{p}'"), p)
            self.assertTrue(session.command(f"pkill -f '{p}'"), p)
        for option in ('-f', '--full'):
            self.assertFalse(session.command(f"pkill -u kolya {option} 'python3 /home/kolya/bot.py'"))
        self.assertFalse(session.command('killall kwin_effects_demo'))
        for text in ('killall plasmashell; kstart plasmashell', 'pkill plasmashell', 'notify-send "reboot later"',
                     'echo "$(date): нужен reboot" >> log.txt', 'type poweroff'):
            self.assertFalse(session.command(text), text)
        for text in ('echo "$(reboot)"', 'sh -c "$(date); reboot"', 'x=`reboot`', 'sudo bash <<EOF\nreboot\nEOF'):
            self.assertTrue(session.command(text), text)

    def test_slow_systemd_is_not_a_reason_to_refuse(self):
        with patch.object(session.time, 'monotonic', side_effect=range(1000)):
            self.assertFalse(session.command('systemctl restart cups; systemctl restart bluetooth'))
        self.assertTrue(session.command('''python3 -c "print('ok'); os.system('reboot')"'''))
        self.assertTrue(session.command("""perl -e 's/halt/0/; system("reboot")'"""))

    def test_time(self):
        for text in stress():
            start = perf_counter()
            session.command(text)
            self.assertLess(perf_counter() - start, 0.2, text[:60])


def stress():
    rng = random.Random(314)  # noqa: S311
    yield "echo 'sh /tmp/a; sh /tmp/a' > /tmp/a; sh /tmp/a"
    yield "echo 'if nmcli; then sh wifi; else sh wifi; fi' > wifi; sh wifi"
    for _ in range(60):
        yield ''.join(rng.choices("abя01 _-$;|&<>{}()'\"\\#\n", k=20000))
    for part in ('x;', '"a";', 'sudo ', '$( ', '<(', '<<E ', 'loginctl ', '/Shutdown ', 'systemctl restart x;', 'x=1 '):
        yield (part * 20000)[:20000]
    for n in (10, 50, 100, 350):
        yield ''.join(f"echo 'sh a{i+1}; sh a{i+1}' >a{i}; " for i in range(n)) + 'sh a0'
