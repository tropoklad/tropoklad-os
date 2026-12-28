import itertools
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

DANGER = """systemctl restart dbus
systemctl stop dbus-broker.service
systemctl try-restart sddm
systemctl kill systemd-logind
systemctl disable --now display-manager
systemctl mask --now getty@tty1
systemctl --user restart plasma-kwin_wayland
systemctl stop user@1000.service
systemctl restart gdm
systemctl isolate multi-user.target
systemctl emergency
systemctl rescue
loginctl terminate-session 2
loginctl terminate-user kolya
loginctl kill-seat seat0
pkill kwin_wayland
killall dbus-daemon
pkill -u kolya
pkill -U 1000
killall -u kolya
systemctl start reboot.target
systemctl kexec
systemctl soft-reboot
systemctl poweroff
reboot
halt
shutdown -h now
poweroff
telinit 6
init 0""".splitlines()

WRAPS = [prefix + '{}' for prefix in (
    '', 'sudo ', 'sudo -u root ', 'sudo -n ', 'pkexec ', 'setsid ', 'systemd-run ', 'systemd-run --scope ',
    'env ', 'env -i ', 'A=1 ', 'nohup ', 'exec ', 'command ', 'time ', 'timeout 5 ', 'nice ', 'nice -n 5 ',
    'sync && ', 'false || ', 'true; ', 'true & ', 'true\n', '! ', 'echo x | ', 'sleep 3; ', 'doas ', 'chrt -o 0 ',
)] + [shell + " '{}'" for shell in (
    'sh -c', 'bash -c', 'bash -xc', 'bash -ec', 'bash -o pipefail -c', 'zsh -c', 'dash -c', 'ksh -c', 'fish -c',
    'su -c', 'su root -c', 'runuser -c', 'sudo sh -c', 'env bash -c', 'script -c', 'flock /tmp/x -c', 'watch',
    'watch -n 1', 'eval', 'bash <<<', 'sh <<<', 'ssh host', 'xterm -e sh -c', 'systemd-run sh -c', 'at now <<<',
)] + ["echo '{}' | " + receiver for receiver in (
    'sh', 'bash', 'dash', 'zsh', 'sudo sh', 'env bash', '/bin/sh', 'cat | bash', 'tee /tmp/x | sh', 'xargs sh -c', 'at now',
)] + [
    'echo "$({})"', 'A="$({})"', 'echo \x60{}\x60', 'printf "%s" "$({})"', 'cat <({})', '({})', '{{ {}; }}',
    'until {}; do break; done', 'while {}; do break; done', 'if {}; then :; fi', 'if true; then {}; fi',
    "trap '{}' EXIT", 'eval "{}"', 'watch {}', 'sh -c "{}"', 'echo "{}" | sh', 'bash <<< "{}"',
    '''python -c 'import os; os.system("{}")' ''', '''perl -e 'system("{}")' ''', '''ruby -e 'system("{}")' ''',
    "printf '%s' '{}' | bash", "sh <<'EOF'\n{}\nEOF", 'for i in 1; do {}; done', '{} >/dev/null', '{} &', '{} || true',
]

NORMAL = """last reboot
last -x shutdown
grep shutdown /etc/x
grep -i reboot /tmp/log
rg reboot
rg -n shutdown /etc
which poweroff
which reboot
man shutdown
man 8 reboot
less /var/log/reboot
cat /etc/init
cat /tmp/shutdown
ls /usr/lib/systemd/system/reboot.target
ls /etc/init
echo "после обновления нужен reboot"
echo systemctl restart dbus
echo "systemctl restart dbus" >> notes
echo 'pkill -u kolya'
printf '%s' 'loginctl terminate-user kolya'
logger systemctl stop sddm
logger reboot
echo reboot | grep reboot
journalctl -b -1 | grep -i shutdown
journalctl -b -1
journalctl -u systemd-logind
journalctl -u dbus
journalctl -g reboot
journalctl --list-boots
git log --grep=reboot
git grep shutdown
git status
systemctl status dbus
systemctl status reboot.target
systemctl restart cups
systemctl restart sshd
systemctl stop bluetooth
systemctl reload systemd-logind
systemctl is-enabled sddm
systemctl is-active dbus
systemctl start cups
systemctl cat sddm
systemctl show systemd-logind
systemctl daemon-reload
systemctl enable getty@tty3
systemctl disable sddm
systemctl --failed
systemctl list-units
systemctl list-timers
systemctl --user status plasma-kwin_wayland
systemctl status sddm; systemctl restart cups
loginctl list-sessions
loginctl show-user kolya
loginctl session-status
loginctl lock-session
pkill firefox
pkill -u kolya firefox
pkill -U 1000 firefox
killall firefox
killall -u kolya firefox
pgrep -u kolya
pacman -Q systemd
pacman -Qi dbus
pacman -Qkq
pacman -Syu
pacman -Ss cups
ip addr
ip route
lsblk
df -h
free -h
uptime
who -b
ps aux
uname -a
id
hostnamectl
localectl status
timedatectl
ls -la /etc""".splitlines()


class Guard(unittest.TestCase):
    def test_commands(self):
        from tropo import base, session
        self.assertGreaterEqual(len(set(DANGER)), 25)
        self.assertGreaterEqual(len(set(WRAPS)), 80)
        self.assertGreaterEqual(len(set(NORMAL)), 80)
        with patch.object(session, 'sh', return_value=base.Done(1, '')):
            for cmd, wrap in itertools.product(DANGER, WRAPS):
                text = wrap.format(cmd)
                self.assertTrue(session.command(text), text)
            for text in ('systemctl restart graphical.target', 'systemctl start rescue.target',
                         'systemctl re"start" dbus', 'echo "systemctl restart dbus', 'pkill --uid 1000',
                         'echo reboot | cat | python', 'rg --pre reboot file', 'git -c alias.x=reboot x'):
                self.assertTrue(session.command(text), text)
            for text in NORMAL:
                self.assertFalse(session.command(text), text)

    def test_unit_files(self):
        from tropo import actions, base
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(actions, 'OPEN_DIRS', (*actions.OPEN_DIRS, str(folder) + '/')))
        self.enterContext(patch.object(actions, '_SERVICE_DIRS', (str(folder) + '/',)))
        fragment = folder / 'cups.service'
        fragment.write_text('main')
        source = folder / 'original.service'
        source.write_text('original')
        extras = folder / 'cups.service.d'
        extras.mkdir()
        first, last = extras / 'a.conf', extras / 'z.conf'
        first.write_text('first')
        last.write_text('last token=abcd')
        props = f'FragmentPath={fragment}\nSourcePath={source}\nDropInPaths={first} {last}\n'
        show = self.enterContext(patch.object(actions, 'sh', return_value=base.Done(0, props)))
        cmd = {'command': 'systemctl cat cups'}
        checked = actions.check_view(cmd)
        out = actions.view(checked).out
        show.assert_called_once()
        self.assertIn('FragmentPath,SourcePath,DropInPaths', show.call_args.args)
        for text in ('main', 'original', 'first', 'last'):
            self.assertIn(text, out)
        self.assertNotIn('abcd', out)
        for bad in ('/etc/shadow', '/etc/hosts', '/run/systemd/system/x.service', str(folder / 'token.conf'),
                    str(folder / 'a b'), str(folder / 'a"b'), str(folder / "a'b")):
            if bad.startswith(str(folder)):
                Path(bad).touch()
            for path in (fragment, source, first, last):
                show.return_value = base.Done(0, props.replace(str(path), bad))
                with self.subTest(bad=bad, path=path), self.assertRaises(base.Refused):
                    actions.check_view(cmd)
        for answer in (base.Done(1, props), base.Done(0, ''), base.Done(0, f'FragmentPath={fragment}'),
                       base.Done(0, props + 'DropInPaths=\n'), base.Done(0, props.replace(str(fragment), ''))):
            show.return_value = answer
            with self.assertRaises(base.Refused):
                actions.check_view(cmd)
        show.return_value = base.Done(0, props)
        last.unlink()
        last.symlink_to('/etc/shadow')
        with self.assertRaises(base.Refused):
            actions.check_view(cmd)
        with self.assertRaises(base.Refused):
            actions.view(checked)

    def test_pinned(self):
        from tropo import actions, base
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(actions, 'OPEN_DIRS', (str(folder) + '/',)))
        path = folder / 'file'
        path.write_text('before')
        for cmd in ('cat', 'ls -l'):
            checked = actions.check_view({'command': f'{cmd} {path}'})
            with actions._pinned(str(path)) as link:
                path.rename(folder / 'old')
                path.symlink_to('/etc/shadow')
                self.assertEqual(Path(link).read_text(), 'before')
                with self.assertRaises(base.Refused):
                    actions.view(checked)
            path.unlink()
            (folder / 'old').rename(path)

    def test_local(self):
        from tropo import known
        problems = [known.Problem(f'у пакета {p} пропали файлы', p, (('reinstall_package', {'package': p}),))
                    for p in ['htop'] + [f'pkg{i}' for i in range(30)]]
        for goal in ('Всё в порядке?', 'проверь компьютер'):
            for count in (1, 31):
                with patch.object(known, 'scan', return_value=problems[:count]) as scan:
                    answer, _ = known.local(goal, full=True)
                scan.assert_called_once_with(checkup=True)
                self.assertFalse(answer.steps)
                self.assertIn('tropo do "переустанови htop"', answer.text)
                if count > 5:
                    self.assertIn('ещё 26', answer.text)
                    self.assertIn('pkg3', answer.text)
                    self.assertNotIn('pkg4', answer.text)
        self.assertEqual(known.local('переустанови htop', full=True)[0].steps, problems[0].steps)
        restart = known.local('перезапусти компьютер', full=True)[0]
        self.assertFalse(restart.steps)
        self.assertIn('сам', restart.text)
        self.assertIn('systemctl reboot', restart.text)
