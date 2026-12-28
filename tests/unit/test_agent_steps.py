import io
import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))


class Steps(unittest.TestCase):
    def setUp(self):
        # Здесь, а не вверху: иначе Тропо запомнит системные папки раньше, чем test_tropo подставит свои.
        global actions, agent, base, cli, session
        from tropo import actions, agent, base, cli, session
        self.screen = agent.Screen(Mock(), Mock(return_value=True))
        self.apply = self.enterContext(patch.object(agent.engine, 'apply'))
        self.ask = self.enterContext(patch.object(agent.model, 'ask_json'))
        self.enterContext(patch.object(agent.model, 'weak', return_value=False))
        self.enterContext(patch.object(agent.pantry, 'live', return_value=True))
        self.enterContext(patch.object(agent, 'load_config', return_value={'agent': {'max_steps': 5}}))

    def test_read(self):
        self.assertNotIn('read_command', actions.ALL)
        report = agent.Report('')
        directory = self.enterContext(tempfile.TemporaryDirectory()) + '/'
        self.enterContext(patch.object(actions, 'OPEN_DIRS', (*actions.OPEN_DIRS, directory)))
        self.enterContext(patch.object(actions, '_SERVICE_DIRS', (directory,)))
        unit = Path(directory, 'cups.service')
        unit.write_text('token=abcd\n' + 'x ' * 5000)
        for cmd in ('journalctl -u cups', 'systemctl status cups', 'systemctl status', 'ls', 'cat /etc/hosts', 'ip addr',
                    'journalctl -u cups -n 100 --no-pager -b', 'journalctl -b -u cups.service', 'systemctl --failed',
                    'systemctl is-active cups', 'systemctl is-enabled cups', 'systemctl cat cups', 'systemctl --no-pager status',
                    'ip route', 'ip -br addr', 'df -h', 'free -h', 'lsblk', 'ls -l', 'ls -la /etc'):
            done = base.Done(0, 'token=abcd\n' + 'x ' * 5000)
            if cmd == 'systemctl cat cups':
                done = base.Done(0, f'FragmentPath={unit}\nSourcePath=\nDropInPaths=\n')
            with self.subTest(cmd=cmd), patch.object(actions, 'sh', return_value=done) as sh:
                out = agent._step('run_command', {'command': cmd}, '', report, self.screen, 'test')
                self.assertIn('смотрю: ', self.screen.say.call_args.args[0])
                if '-n 100' in cmd:
                    self.assertIn('100', sh.call_args.args)
                    self.assertEqual(sh.call_args.args.count('-n'), 1)
                if cmd == 'cat /etc/hosts':
                    sh.assert_not_called()
                    self.assertEqual(out, actions.post._clean(actions._read({'path': '/etc/hosts'}).out))
                else:
                    self.assertEqual(sh.call_args.args[0], cmd.split()[0])
                    self.assertGreater(sh.call_args.kwargs['timeout'], 0)
                    self.assertGreater(sh.call_args.kwargs['max_bytes'], 0)
                if cmd == 'systemctl cat cups':
                    self.assertEqual(sh.call_args.args[1], 'show')
                    self.assertIn('x x', out)
                self.assertNotIn('abcd', out)
                self.assertLessEqual(len(out), actions.LIMIT + 3)
        self.assertFalse(report.changes or report.did)
        self.screen.ask.assert_not_called()
        self.apply.assert_not_called()

    def test_reject(self):
        for cmd in ('cat /etc/shadow', 'cat /etc/../etc/passwd', 'ls /etc/ssh', 'cat /proc/self/environ',
                    'journalctl --vacuum-time=1d', 'journalctl -u cups --file=/etc/shadow', 'systemctl restart cups',
                    'journalctl -u cups -n all', 'journalctl -u cups -n -1', 'journalctl -u cups -n 999999999999',
                    'journalctl -u --rotate', 'systemctl cat /etc/shadow', 'systemctl cat tropo.service',
                    'systemctl cat --root', 'systemctl is-active *', 'ip route add default', 'ls -la /etc/shadow',
                    'lsblk --output-all', 'free -h -s 1', 'df -h > file',
                    'ip addr flush dev lo', 'ip netns exec n sh', 'ls > /tmp/x', 'ls; reboot', 'ls\nreboot', 'sh -c ls'):
            with self.subTest(cmd=cmd), self.assertRaises(actions.Refused):
                actions.check_view({'command': cmd})
        with patch.object(Path, 'resolve', return_value=Path('/etc/shadow')), self.assertRaises(actions.Refused):
            actions.check_view({'command': 'cat /etc/hosts'})

    def test_run_view(self):
        self.ask.side_effect = [{'action': 'run_command', 'why': '', 'args': {'command': 'ip route'}},
                                {'action': 'finish', 'why': '', 'args': {'summary': 'Проверил маршрут'}}]
        with patch.object(actions, 'sh', return_value=base.Done(0, 'default token=abcd')):
            report = agent.run('покажи маршрут', self.screen, 'test')
        talk, schema = self.ask.call_args.args
        self.assertNotIn('read_command', schema['properties']['action']['enum'])
        self.assertIn('default', talk[-1]['content'])
        self.assertNotIn('abcd', talk[-1]['content'])
        self.assertFalse(report.changes or report.did)
        self.screen.ask.assert_not_called()
        self.apply.assert_not_called()

    def test_fallback(self):
        self.screen.ask.return_value = False
        with patch.object(actions, 'sh') as sh:
            agent._step('run_command', {'command': 'ls -R'}, '', agent.Report(''), self.screen, 'test')
            sh.assert_not_called()
        self.screen.ask.assert_called_once()
        self.apply.assert_not_called()

    def test_private_unit_refused(self):
        self.screen.ask.return_value = False
        cmd = {'command': 'systemctl cat cups'}
        for answer in (base.Done(1, ''), base.Done(0, 'FragmentPath=/etc/shadow\nSourcePath=\nDropInPaths=\n')):
            with patch.object(actions, 'sh', return_value=answer) as sh:
                got = agent._step('run_command', cmd, '', agent.Report(''), self.screen, 'test')
                self.assertEqual(sh.call_args.args[:2], ('systemctl', 'show'))
                self.assertIn('Refused', got)
        # Человек по такой команде не увидит, что за файл откроется, поэтому и спрашивать его нельзя.
        self.screen.ask.assert_not_called()
        self.apply.assert_not_called()

    def test_link_to_closed(self):
        directory = self.enterContext(tempfile.TemporaryDirectory()) + '/'
        self.enterContext(patch.object(actions, 'OPEN_DIRS', (*actions.OPEN_DIRS, directory)))
        link = Path(directory, 'obychnyj.conf')
        link.symlink_to('/etc/shadow')
        got = agent._step('run_command', {'command': f'cat {link}'}, '', agent.Report(''), self.screen, 'test')
        self.assertIn('Refused', got)
        self.screen.ask.assert_not_called()
        # Имя названо прямо: решает человек, как и раньше.
        self.screen.ask.return_value = False
        agent._step('run_command', {'command': 'cat /etc/shadow'}, '', agent.Report(''), self.screen, 'test')
        self.screen.ask.assert_called_once()
        self.apply.assert_not_called()

    def test_why(self):
        self.ask.side_effect = [{'why': why, 'action': 'run_command', 'args': {'command': cmd}}
                                for why, cmd in [('Первая догадка', 'true'), ('Сломалась печать', 'systemctl restart cups')]]
        self.apply.return_value = SimpleNamespace(id=1, ok=True, later=False, text='')
        with patch.object(session, 'closes', return_value=''):
            result = agent.run('почини', self.screen, 'test', left=Mock(side_effect=['ещё', '', '']))
        self.assertIn('Сломалась печать', result.summary)
        self.assertNotIn('Первая догадка', result.summary)
        self.assertIn('systemctl restart cups', result.summary)
        self.assertEqual(self.ask.call_count, 2)

    def test_reason_ending(self):
        self.apply.return_value = SimpleNamespace(id=1, ok=True, later=False, text='')
        for why in ('Печать зависла?', 'Печать зависла!', 'Печать зависла.'):
            self.ask.return_value = {'why': why, 'action': 'run_command', 'args': {'command': 'true'}}
            result = agent.run('почини', self.screen, 'test', left=Mock(return_value=''))
            self.assertTrue(result.summary.startswith(why + ' '), result.summary)

    def test_session(self):
        for cmd in ('systemctl reboot', 'sudo /usr/bin/poweroff', 'halt', 'reboot', 'shutdown -h now',
                    'systemctl poweroff', 'systemctl halt', 'pkill -u ivan', 'killall -u ivan',
                    'systemctl rest\\\nart dbus', *(f'init {i}' for i in range(7))):
            with self.subTest(cmd=cmd), patch.object(session, 'sh', return_value=base.Done(1, '')):
                self.assertTrue(session.command(cmd))
                with self.assertRaises(actions.Refused):
                    actions.check_command({'command': cmd})

    def test_shell(self):
        for cmd in ("# don't stop\nsystemctl restart dbus", 'echo `systemctl restart dbus`',
                    'bash -xc "systemctl restart dbus"', 'bash -ec "systemctl restart dbus"',
                    'bash -o pipefail -c "systemctl restart dbus"'):
            with self.subTest(cmd=cmd), patch.object(session, 'sh', return_value=base.Done(1, '')):
                self.assertTrue(session.command(cmd))

    def test_note(self):
        with patch.object(session, 'sh', return_value=base.Done(1, '')):
            self.assertFalse(session.command('echo "systemctl restart dbus" >> notes'))
            for cmd in ('last reboot', 'journalctl -b -1 | grep -i shutdown', 'which poweroff', 'ls /etc/init'):
                self.assertFalse(session.command(cmd), cmd)
            for cmd in ('sync && sudo -n reboot', 'if true; then reboot; fi', 'A=1 nohup /sbin/shutdown now', 'timeout 5 init 6'):
                self.assertTrue(session.command(cmd), cmd)
            self.assertTrue(session.command('bash -c "systemctl restart dbus"'))
            self.assertTrue(session.command("echo 'note'; systemctl restart 'dbus'"))

    def test_reboot(self):
        with patch.object(agent.known, 'scan', return_value=[]), patch.object(agent, 'strong') as strong:
            result = agent.request('Перезагрузи компьютер!', self.screen)
            strong.assert_not_called()
        self.assertIn('сохран', result.summary.lower())
        self.assertIn('сам', result.summary.lower())
        self.apply.assert_not_called()

    def test_preview(self):
        steps = [('write_config', {'path': '/etc/a', 'content': 'one\ntwo\n'}),
                 ('write_config', {'path': '/etc/b', 'content': 'three\n'})]
        self.enterContext(patch.object(cli, 'root'))
        self.enterContext(patch.object(cli.journal, 'get', return_value={'steps': json.dumps(steps)}))
        accept = self.enterContext(patch.object(cli.engine, 'accept'))
        accept.side_effect = AssertionError("Применено без согласия")
        self.enterContext(patch.object(cli, '_crew_reply'))
        for lines in (True, False):
            with patch('sys.stdin', io.StringIO('нет\n')), patch('sys.stdout', new_callable=io.StringIO) as output:
                cli.cmd_yes(SimpleNamespace(id=1, lines=lines))
            accept.assert_not_called()
            text = json.loads(output.getvalue())['ask'] if lines else output.getvalue()
            for _, args in steps:
                self.assertIn(args['path'], text)
                self.assertIn(args['content'], text)
        accept.side_effect = None
        accept.return_value = SimpleNamespace(ok=False, text='ошибка')
        with patch('sys.stdin', io.StringIO('да\n')), patch('sys.stdout', io.StringIO()), patch.object(cli.crew, 'approved'):
            cli.cmd_yes(SimpleNamespace(id=1, lines=True))
        accept.assert_called_once_with(1)

    def test_visible(self):
        args = {'path': '/etc/a\x1b[2J', 'content': 'раз\tдва\n\r\b\u202eтри'}
        action = replace(actions.ALL['write_config'], check=lambda a: a)
        self.screen.ask.return_value = False
        with patch.dict(actions.ALL, write_config=action):
            agent._step('write_config', args, '', agent.Report(''), self.screen, 'test')
        prompts = [self.screen.ask.call_args.args[0]]
        steps = json.dumps([('write_config', args)])
        with patch.object(cli, 'root'), patch.object(cli.journal, 'get', return_value={'steps': steps}), \
                patch.object(cli, 'yes', return_value=False) as ask, patch.object(cli, '_crew_reply'):
            cli.cmd_yes(SimpleNamespace(id=1, lines=False))
            prompts.append(ask.call_args.args[0])
            with patch('sys.stdin', io.StringIO('нет\n')), patch('sys.stdout', new_callable=io.StringIO) as output:
                cli.cmd_yes(SimpleNamespace(id=1, lines=True))
            prompts.append(json.loads(output.getvalue())['ask'])
        for text in prompts:
            self.assertIn(r'/etc/a\x1b[2J', text)
            self.assertIn('раз\tдва\n' + r'\r\x08\u202eтри', text)
            self.assertNotIn('\x1b', text)
        self.assertIn('\r', args['content'])

    def test_checkup(self):
        for name in ('_storage', '_disabled', '_missing', '_network'):
            self.enterContext(patch.object(agent.known, name, return_value=[]))
        self.enterContext(patch.object(agent, 'strong', return_value=None))
        with patch.object(agent.health, 'failed_units', return_value=[]) as failed:
            self.ask.return_value = {'action': 'finish', 'why': '', 'args': {'summary': 'готово'}}
            result = agent.request('Проверь, нужно ли что-то чинить?', self.screen)
            failed.return_value = ['systemd']
            unknown = agent.request(result.goal, self.screen)
        self.assertIn('служб', result.summary)
        self.assertIn('места', result.summary)
        self.assertIn('достаточно', result.summary)
        self.assertNotIn('Чинить ничего не нужно', result.summary)
        self.assertIn('Звук, экран и устройства не проверял. Если что-то мешает, скажи что.', result.summary)
        self.assertIn('Не удалось', unknown.summary)
        self.apply.assert_not_called()
