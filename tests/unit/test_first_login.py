"""Окно «Знакомство» после первого входа. Сценарии настоящие, подменены рабочий стол, KWin и ksmserver."""

import configparser
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

STUBS = {
    'xdg-user-dirs-update': 'true',
    'xdg-user-dir': 'echo "$HOME/desk"',
    'install': 'echo setup >> "$HOME/setup"',
    # Окно открыто, пока в close не появится код, с которым ему закрыться.
    'qml6': '''echo $$ >> "$HOME/opened"
while [[ ! -s $HOME/close ]]; do sleep 0.02; done
exit "$(<"$HOME/close")"''',
    'busctl': '''case "$*" in
*isShuttingDown*) cat "$HOME/leaving" 2>/dev/null ;;
*getWindowInfo*) [[ -e $HOME/drawn ]] && echo '{"data":[{"pid":{"type":"i","data":'"$(tail -n 1 "$HOME/opened")"'}}]}' ;;
*Match*) echo '{"data":[[["0_{11111111-2222-3333-4444-555555555555}"]]]}' ;;
*" Run "*) echo raised >> "$HOME/raised" ;;
esac''',
}


class FirstLogin(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.entry = self.home / 'autostart/tropo-first-login.desktop'
        self.entry.parent.mkdir()
        self.entry.touch()
        (self.home / 'drawn').touch()
        (self.home / 'leaving').write_text('b false\n')
        (self.home / 'tropo').mkdir()                                   # свои процессы window узнаёт по tropo/window
        for name in ('window', 'first-login'):
            source = (REPO / 'src/lib' / name).read_text().replace('/usr/lib/tropo', str(self.home / 'tropo'))
            self.program('tropo/' + name, source)
        for name, body in STUBS.items():
            self.program(name, '#!/bin/bash\n' + body + '\n')
        self.env = dict(os.environ, HOME=str(self.home), XDG_CONFIG_HOME=str(self.home), XDG_RUNTIME_DIR=str(self.home),
                        PATH=f'{self.home}:/usr/bin')

    def program(self, name, text):
        path = self.home / name
        path.write_text(text)
        path.chmod(0o755)

    def start(self, *command):
        run = subprocess.Popen([self.home / 'tropo' / command[0], *command[1:]], env=self.env, stderr=subprocess.DEVNULL)
        self.addCleanup(run.wait, 20)
        self.addCleanup((self.home / 'close').write_text, '1')         # и упавшая проверка не оставит открытых окон
        return run

    def lines(self, name):
        path = self.home / name
        return path.read_text().splitlines() if path.exists() else []

    def opened(self, count):
        """Дождаться, пока откроется столько окон."""
        for _ in range(500):
            if len(self.lines('opened')) >= count:
                break
            time.sleep(0.02)
        self.assertEqual(len(self.lines('opened')), count)

    def close(self, *runs, code=0):
        (self.home / 'close').write_text(str(code))
        for run in runs:
            run.wait(20)
        (self.home / 'close').unlink()

    def login(self, code):
        """Вход, окно, и окно закрылось с этим кодом."""
        before = len(self.lines('opened'))
        run = self.start('first-login')
        self.opened(before + 1)
        self.close(run, code=code)

    def test_retry_then_close(self):
        self.login(134)
        self.assertTrue(self.entry.exists())
        self.login(0)
        self.assertFalse(self.entry.exists() or (self.home / 'tropo-welcome.tries').exists())
        self.assertEqual(self.lines('setup'), ['setup'])
        self.assertEqual(self.start('first-login').wait(20), 0)
        self.opened(2)

    def test_limit(self):
        for attempt in range(1, 4):
            self.login(1)
            self.assertEqual(self.entry.exists(), attempt < 3)
        self.start('first-login').wait(20)
        self.opened(3)

    def test_logout_is_not_closing(self):
        """При выходе из сеанса окно закрывает KWin, и код тоже ноль. Человек его не закрывал: придёт снова."""
        (self.home / 'leaving').write_text('b true\n')
        self.login(0)
        self.assertTrue(self.entry.exists())
        (self.home / 'leaving').unlink()                                # ksmserver уже ушёл и не отвечает
        self.login(0)
        self.assertTrue(self.entry.exists())
        (self.home / 'leaving').write_text('b false\n')
        self.login(0)
        self.assertFalse(self.entry.exists())

    def test_ignored_window_stops_coming(self):
        (self.home / 'leaving').write_text('b true\n')
        for _ in range(3):
            self.login(0)
        self.assertEqual(self.start('first-login').wait(20), 0)
        self.opened(3)
        self.assertFalse(self.entry.exists() or (self.home / 'tropo-welcome.tries').exists())

    def test_menu_raises_first_window(self):
        first = self.start('first-login')
        self.opened(1)
        self.assertEqual(self.start('window', 'welcome').wait(20), 0)
        self.opened(1)
        self.assertEqual(self.lines('raised'), ['raised'])
        self.assertTrue(self.entry.exists())
        self.close(first)
        self.assertFalse(self.entry.exists())

    def test_restored_before_autostart(self):
        """Окно уже открыли Plasma или человек: автозапуск второго не открывает, ярлык ждёт закрытия."""
        restored = self.start('window', 'welcome')
        self.opened(1)
        self.assertEqual(self.start('first-login').wait(20), 0)
        self.opened(1)
        self.assertTrue(self.entry.exists())
        self.close(restored)
        self.assertFalse(self.entry.exists())

    def test_all_at_once(self):
        runs = [self.start('window', 'welcome'), self.start('first-login'), self.start('window', 'welcome')]
        self.opened(1)
        for _ in range(500):
            if sum(run.poll() is not None for run in runs) == 2:
                break
            time.sleep(0.02)
        self.opened(1)
        self.close(*runs)
        self.assertFalse(self.entry.exists())

    def test_slow_window(self):
        """Компьютер медленный, окно ещё не нарисовалось: второй щелчок не открывает второе."""
        (self.home / 'drawn').unlink()
        first = self.start('first-login')
        self.opened(1)
        self.assertEqual(self.start('window', 'welcome').wait(20), 0)
        self.opened(1)
        self.close(first)

    def test_closed_from_menu_after_crash(self):
        self.login(134)
        again = self.start('window', 'welcome')
        self.opened(2)
        self.close(again)
        self.assertFalse(self.entry.exists())

    def test_updated_system_stays_quiet(self):
        self.entry.unlink()
        self.assertEqual(self.start('first-login').wait(20), 0)
        self.assertEqual(self.lines('opened'), [])
        for count in (1, 2):                                            # а из меню открывается сколько угодно раз
            menu = self.start('window', 'welcome')
            self.opened(count)
            self.close(menu)
        self.assertEqual(list(self.entry.parent.iterdir()), [])

    def test_plasma_does_not_remember(self):
        """Имя в excludeApps Plasma сравнивает целиком, а ярлык окна находит по домену программы."""
        config = configparser.ConfigParser()
        config.optionxform = str
        config.read(REPO / 'src/look/ksmserverrc')
        name = config['General']['excludeApps']
        self.assertEqual(name, 'tropoklad.welcome.qml.desktop')
        self.assertIn('window welcome\n', (REPO / 'src/desktop' / name).read_text())
        self.assertIn('Application.domain = "welcome.tropoklad"', (REPO / 'src/desktop/window/welcome.qml').read_text())
        line = next(x for x in (REPO / 'pkg/PKGBUILD').read_text().splitlines() if '$pkgdir/etc/xdg" "$look"' in x)
        self.assertIn(',ksmserverrc,', line)
