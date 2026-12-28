import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "src"))
from tropo import actions, agent, base, cli, crew, health, known, trouble  # noqa: E402
from tropo.base import Done  # noqa: E402
from tropo.malysh import desk, spravka, talk  # noqa: E402

SHOW = 'systemctl show -p ActiveState,UnitFileState,LoadState '
CUPS = SHOW + 'cups.service'
BT = SHOW.rstrip() + ',ConditionResult bluetooth.service'
NM = SHOW + 'NetworkManager.service'
SOCKET = 'systemctl show -p ActiveState --value cups.socket'
LP = 'lpstat -h localhost -p'
BLUE = 'bluetoothctl show'
VOL = 'wpctl get-volume @DEFAULT_AUDIO_SINK@'
IP = 'ip route show default'
IP6 = 'ip -6 route show default'
DNS = 'getent hosts archlinux.org'
RAM = 'free -b'
CPU = 'cat /proc/pressure/cpu'
DF = 'df -B1 --output=avail / /home'
USB = 'lsblk -J -o NAME,TYPE,TRAN,MOUNTPOINT'
KDE = 'kscreen-doctor -o'
ACTIVE = 'LoadState=loaded\nActiveState=active\nUnitFileState=enabled'
STOP = ACTIVE.replace('=active', '=inactive')
ON = 'printer Office is idle.  enabled since Mon'
OK = {CUPS: ACTIVE, BT: ACTIVE, NM: ACTIVE, SOCKET: 'active', LP: ON,
      BLUE: 'Controller AA:BB:CC:DD:EE:FF\n\tPowered: yes', VOL: 'Volume: 0,50 [MUTED]',
      IP: 'default via 192.168.1.1 dev eth0', IP6: '',
      DNS: '2604:cac0:a104:d::3 archlinux.org', RAM: 'Mem: 100 20 30 0 50 80',
      CPU: 'some avg10=51.00 avg60=2.00 avg300=0.00 total=12',
      DF: 'Avail\n4000000000\n9000000000', KDE: 'Output: 1 eDP-1\n\tenabled\n\tScale: 1.25',
      USB: '{"blockdevices":[{"name":"sdb","type":"disk","tran":"usb","mountpoint":null}]}'}

CASES = [
    ('принтер молчит', [CUPS, LP], 'очеред'),
    ('флешку не видит', [USB], 'USB'),
    ('всё мелкое', [KDE], '125 %'),
    ('блютуз наушники не цепляются', [BT, BLUE], 'Bluetooth включён'),
    ('выключился сам', [], 'питани'),
    ('буквы не те печатает', [], 'раскладк'),
    ('экран мигает', [], 'экран'),
    ('нет звука', [VOL], 'выключен'),
    ('Тропо, у меня пропал звук!', [VOL], 'выключен'),
    ('нет интернета', [IP, DNS], 'найден'),
    ('не работает Wi-Fi', [IP, DNS], 'Похоже, связь есть'),
    ('не открывается сайт example.org', [IP, DNS], 'сайт'),
    ('сайты не открываются', [IP, DNS], 'сайт'),
    ('не печатает принтер', [CUPS, LP], 'очеред'),
    ('всё тормозит', [RAM, CPU], 'процессор'),
    ('компьютер тормозит', [RAM, CPU], 'процессор'),
    ('мало места на диске', [DF], '5 ГБ'),
    ('флешка не видна', [USB], 'USB'),
    ('мелкий шрифт', [KDE], '125 %'),
    ('наушники не подключаются', [], 'провод'),
]


class Trouble(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(base.os, 'geteuid', return_value=os.getuid() or 1000))
        self.calls = []
        self.answers = {}
        self.enterContext(patch.object(base, 'sh', self.command))
        self.enterContext(patch.object(actions, 'sh', self.command))
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(talk.memory, 'home', return_value=self.home))
        self.enterContext(patch.object(known, 'sh', self.command))
        self.enterContext(patch.object(health, 'sh', self.command))
        self.enterContext(patch.object(known.shutil, 'disk_usage', return_value=SimpleNamespace(free=50e9, used=1, total=50e9)))
        self.enterContext(patch.object(known, 'unplugged', return_value=''))
        self.cards_missing = self.enterContext(patch.object(known, '_no_sound_card', return_value=False))

    def command(self, *cmd, timeout=None, errors=True, max_bytes=None):
        if cmd[0] == str(base.LIB / 'as-person'):
            cmd = cmd[1:]
        key = ' '.join(cmd)
        if key == SHOW + 'bluetooth.service':
            key = BT
        self.calls.append(key)
        if key in OK:
            self.assertEqual(timeout, 3)
            if key != LP:
                self.assertFalse(errors)
            self.assertEqual(max_bytes, 256 * 1024)
        value = self.answers.get(key, OK.get(key, Done(0, '')))
        if key == LP and not errors and isinstance(value, Done) and value.code == 1:
            return Done(1, '')
        if isinstance(value, Exception):
            raise value
        return value if isinstance(value, Done) else Done(0, value)

    def diagnose(self, goal, overrides=None):
        self.calls = []
        self.answers = overrides or {}
        return known.diagnose(goal, []) or trouble.diagnose(goal), self.calls

    def test_route(self):
        for goal, commands, expected in CASES:
            with self.subTest(goal=goal):
                problem, calls = self.diagnose(goal)
                self.assertEqual(calls, commands)
                self.assertIn(expected.lower(), problem.text.lower())
                self.assertEqual(problem.steps, (('sound_on', {}),) if VOL in commands else ())

    def test_each_reply(self):
        fallback = [('нет интернета', IP6, {IP: ''}), ('нет интернета', NM, {IP: '', IP6: ''}),
                    ('принтер не работает', SOCKET, {CUPS: STOP})]
        cases = [(goal, cmd, {}) for goal, commands, _ in CASES for cmd in commands]
        for goal, cmd, setup in cases + fallback:
            replies = [Done(127, ''), Done(124, OK[cmd]), PermissionError(), Done(126, ''), Done(1, 'Permission denied'),
                       '', 'Ответ неизвестен', 'réponse inconnue', OK[cmd] + ' ' * 300000]
            for bad in replies:
                with self.subTest(goal=goal, command=cmd, reply=str(bad)[:40]):
                    problem, calls = self.diagnose(goal, {**setup, cmd: bad})
                    self.assertIn(cmd, calls)
                    self.assertFalse(problem.steps)
                    self.assertLess(len(problem.text), 350)
                    if bad != '' or cmd not in (IP, IP6):
                        self.assertRegex(problem.text, 'Не |не удалась|Нет прав|слишком|не удалось')

    def test_other(self):
        for goal in ('отмени печать', 'поставь принтер', 'сайт удали файл не открывается', 'нет звука и нет интернета',
                     'не открывается сайт, перезагрузи', 'не открывается сайт и', 'не открывается сайт удали'):
            with self.subTest(goal=goal):
                self.assertEqual(self.diagnose(goal), (None, []))

    def test_wrong_answer(self):
        cases = [
            (IP, 'unreachable default metric 5', 'Похоже, связь есть'), (DNS, 'ошибка', 'найден'),
            (KDE, 'Scale: 1.5oops', '150 %'), (KDE, 'Output: 1 HDMI\n disabled\n Scale: 2', '200 %'),
            (LP, 'printer disabled is idle.  enabled since Wed', 'остановлена'),
            (LP, 'printer Foo', 'видит принтер'), (LP, 'printer X disabled since Wed -', 'возобнови'),
            (BLUE, 'Alias: Powered: no\n Powered: yes', 'выключен'),
            (CPU, 'some avg10=0.01oops', 'не вижу'), (RAM, 'Mem: 100 x x x x 1', 'десятой'),
            (USB, '{"blockdevices":[]}', 'нет USB'), (USB, '{"blockdevices":[{"type":"disk","tran":"usb"}]}', 'Вижу USB'),
            (DF, 'Avail\n1\n10000000000', 'Перенеси'), (VOL, 'Volume: 1.50 [MUTED]', 'Нажми'),
        ]
        for command, output, wrong in cases:
            with self.subTest(command=command):
                goal = next(g for g, cmds, _ in CASES if command in cmds)
                p, _ = self.diagnose(goal, {command: output})
                self.assertTrue(p)
                self.assertNotIn(wrong, p.text)

    def test_colours(self):
        p, _ = self.diagnose('мелкий экран', {KDE: '\033[01;33m\tScale: \033[0;0m1,25'})
        self.assertIn('125 %', p.text)

    def test_encrypted_disk(self):
        disk = json.loads(OK[USB])['blockdevices'][0]
        disk['children'] = [{'type': 'part', 'mountpoint': None, 'children': [{'type': 'crypt', 'mountpoint': '/media/user'}]}]
        p, _ = self.diagnose('не вижу флешку', {USB: json.dumps({'blockdevices': [disk]})})
        self.assertIn('подключённый', p.text)

    def test_sound(self):
        self.assertEqual(self.diagnose('нет звука', {VOL: Done(1, '')})[1], [VOL])
        self.cards_missing.return_value = True
        p, calls = self.diagnose('нет звука', {VOL: Done(3, '')})
        self.assertEqual(calls, [])
        self.assertIn('карт', p.text)

    def test_socket(self):
        p, calls = self.diagnose('принтер не печатает', {CUPS: STOP})
        self.assertFalse(p.steps)
        self.assertEqual(calls, [CUPS, SOCKET, LP])
        self.assertIn('очередь', p.text)
        p, _ = self.diagnose('принтер молчит', {CUPS: STOP, LP: 'printer Office disabled since Mon - paper jam'})
        self.assertIn('остановлена', p.text)

    def test_contradiction(self):
        p, _ = self.diagnose('нет интернета', {IP: '', IP6: '', NM: ACTIVE + '\nActiveState=failed'})
        self.assertFalse(p.steps)

    def test_after_restart(self):
        self.enterContext(patch.object(actions, '_runs', lambda unit: True))
        self.enterContext(patch.object(actions.time, 'sleep', lambda _: None))
        self.enterContext(patch.object(actions, 'sh', lambda *cmd, **kw: Done(1, 'Permission denied')))
        self.assertFalse(actions._started('NetworkManager.service'))
        def ipv6(*cmd, **kw):
            return Done(0, 'default via fe80::1 dev wlan0' if '-6' in cmd else '')

        self.enterContext(patch.object(actions, 'sh', ipv6))
        self.assertTrue(actions._started('NetworkManager.service'))

    def test_root(self):
        self.enterContext(patch.object(base.os, 'geteuid', lambda: 0))
        fake = Mock(return_value=Done(1, ''))
        self.enterContext(patch.object(base, 'sh', fake))
        self.enterContext(patch.object(actions, 'sh', fake))
        for goal, command in [('нет звука', VOL), ('экран мелкий', KDE)]:
            self.assertFalse(self.diagnose(goal)[0].steps)
            self.assertEqual(fake.call_args.args, (str(base.LIB / 'as-person'), *command.split()))

    def test_service_error(self):
        self.enterContext(patch.object(actions, 'sh', lambda *args, **kw: Done(124, '')))
        with self.assertRaisesRegex(actions.Refused, 'проверить'):
            actions.check_unit({'unit': 'cups.service'})

    def test_health(self):
        self.enterContext(patch.object(health, 'failed_units', lambda: []))
        self.enterContext(patch.object(health, 'sh', lambda *args, **kw: Done(127, 'ip: нет такой программы')))
        self.assertFalse(health.probe().network)

    def test_ambiguous_scale(self):
        p, _ = self.diagnose('экран мелкий', {KDE: 'Scale: 1.25\nScale: 2'})
        self.assertNotIn('увеличь масштаб', p.text)

    def test_print_queue(self):
        p, _ = self.diagnose('принтер не работает', {LP: ON})
        self.assertNotIn('видит принтер', p.text)

    def test_service_missing(self):
        p, _ = self.diagnose('принтер не печатает', {CUPS: 'LoadState=not-found\nActiveState=inactive'})
        self.assertIn('не найдена', p.text)

    def test_no_blind_advice(self):
        cases = [
            ('нет звука', VOL, 'включи звук'), ('не вижу флешку', USB, 'другой USB-разъём'),
            ('блютуз наушники не цепляются', BT, 'режим сопряжения'),
        ]
        for goal, key, wrong in cases:
            with self.subTest(goal=goal):
                p, _ = self.diagnose(goal, {key: Done(124, '')})
                self.assertNotIn(wrong, p.text)

    def test_missing_session_permissions(self):
        p, _ = self.diagnose('нет звука', {VOL: PermissionError()})
        self.assertIn('нет прав', p.text.lower())

    def test_print_hold(self):
        p, _ = self.diagnose('принтер молчит', {LP: 'printer test is holding new jobs.  enabled since Mon'})
        self.assertIn('задерж', p.text)

    def test_no_blind_restart(self):
        p, _ = self.diagnose('нет интернета', {IP: 'default via 10.1.1.1 dev eth0 linkdown', IP6: '', NM: STOP})
        self.assertFalse(p.steps)

    def test_multiple_displays(self):
        p, _ = self.diagnose('всё мелкое', {KDE: 'Output: 1 HDMI\n disconnected\n Scale: 2\n' + OK[KDE]})
        self.assertIn('125 %', p.text)

    def test_bad_service_output(self):
        self.enterContext(patch.object(actions, 'sh', lambda *a, **k: Done(1, 'ActiveState=active')))
        self.assertFalse(actions._runs('cups.service'))

    def test_bad_route(self):
        self.enterContext(patch.object(actions, '_runs', lambda unit: True))
        self.enterContext(patch.object(actions.time, 'sleep', lambda _: None))
        self.enterContext(patch.object(actions, 'sh', lambda *a, **k: Done(0, 'default error')))
        self.assertFalse(actions._started('NetworkManager.service'))

    def test_no_rights_voice(self):
        p, _ = self.diagnose('принтер молчит', {CUPS: STOP, SOCKET: 'inactive'})
        self.enterContext(patch.object(desk, 'mine', lambda: True))
        self.enterContext(patch.object(actions, 'sh', Mock(side_effect=PermissionError())))
        self.assertFalse(desk.complaint(p).ask)

    def test_alternatives(self):
        cases = [
            ('нет интернета', {IP: '', IP6: 'default via fe80::1 dev wlp0s1'}, 'найден'),
            ('нет интернета', {DNS: Done(2, '')}, 'Не удалось узнать адрес'),
            ('нет интернета', {IP: '', IP6: ''}, 'маршрут'),
            ('принтер молчит', {LP: 'printer X disabled since Mon -\n\tpaper jam'}, 'остановлена'),
            ('блютуз наушники не цепляются', {BLUE: 'Powered: no'}, 'выключен'),
            ('нет звука', {VOL: 'Volume: 0.00'}, 'на нуле'),
            ('нет звука', {VOL: 'Volume: 0.85'}, 'включён'),
            ('всё тормозит', {RAM: 'Mem: 100 95 2 1 3 5'}, 'десятой'),
            ('мало места на диске', {DF: 'Доступно\n8000000000\n1000'}, 'для /home'),
            ('всё мелкое', {KDE: 'Scale: 1.25\nScale: 2'}, 'несколько'),
        ]
        for goal, overrides, part in cases:
            with self.subTest(goal=goal):
                p, _ = self.diagnose(goal, overrides)
                self.assertIn(part, p.text)
                self.assertEqual(p.steps, (('sound_on', {}),) if part == 'на нуле' else ())

    def test_wifi_on_wired_route(self):
        p, _ = self.diagnose('не работает Wi-Fi')
        self.assertIn('не проверял, открываются ли сайты', p.text)
        self.assertNotIn('Wi-Fi работает', p.text)

    def test_powered_off_service(self):
        p, _ = self.diagnose('блютуз наушники не цепляются', {BT: STOP.replace('enabled', 'disabled')})
        self.assertFalse(p.steps)
        self.assertNotIn('режим сопряжения', p.text)

    def test_exact_route(self):
        p, _ = self.diagnose('нет интернета', {IP: 'default via ошибка'})
        self.assertNotIn('Похоже, связь есть', p.text)

    def test_error_in_health(self):
        self.enterContext(patch.object(health, 'failed_units', lambda: []))
        self.enterContext(patch.object(health, 'sh', lambda *cmd, **kw: Done(0, OK[IP] if cmd[0] == 'ip' else '')))
        self.assertFalse(health.probe().dns)

    def test_check_denied(self):
        self.enterContext(patch.object(actions, 'sh', lambda *a, **kw: Done(1, 'Permission denied')))
        result = desk.restart_service('cups.service')
        self.assertNotIn('её нет', result.say)
        self.assertFalse(result.ask)

    def test_voice_unconfirmed(self):
        cases = [(0, {}), (0, {'ok': True}), (0, {'ok': True, 'id': 7}),
                 (0, {'ok': True, 'id': 7, 'proven': None}), (124, {'ok': True, 'id': 7, 'proven': True})]
        row = {'action': 'restart_unit', 'args': {'unit': 'cups.service'}, 'said': 'перезапустил службу печати'}
        self.enterContext(patch.object(desk, 'pending', return_value=row))
        self.enterContext(patch.object(desk, 'drop'))
        self.enterContext(patch.object(desk, '_store'))
        command = self.enterContext(patch.object(desk, 'sh'))
        for code, reply in cases:
            with self.subTest(code=code, reply=reply):
                command.return_value = code, json.dumps(reply)
                result = desk.decide(True)
                self.assertFalse(result.ok)
                self.assertNotIn('работает', result.say)

    def test_voice_no(self):
        self.enterContext(patch.object(desk, 'pending', lambda: {'action': 'restart_unit'}))
        self.enterContext(patch.object(desk, 'drop', Mock()))
        self.enterContext(patch.object(desk, 'sh', Mock(side_effect=AssertionError('запуск без согласия'))))
        self.assertIn('ничего не трогаю', desk.decide(False).say)

    def test_consent(self):
        cases = [(CUPS, 'принтер не работает', {SOCKET: 'inactive'}),
                 (BT, 'bluetooth наушники не подключаются', {}), (NM, 'нет интернета', {IP: '', IP6: ''})]
        for unit, goal, setup in cases:
            with self.subTest(goal=goal), patch.object(agent.engine, 'apply') as apply, \
                    patch.object(agent.engine, 'offer', return_value=7) as offer:
                for state in ('disabled', 'masked', 'static', ''):
                    p, _ = self.diagnose(goal, {unit: STOP.replace('enabled', state), **setup})
                    self.assertFalse(p.steps)
                for state in ('not-found', 'masked', 'error'):
                    p, _ = self.diagnose(goal, {unit: STOP.replace('loaded', state), **setup})
                    self.assertFalse(p.steps)
                p, _ = self.diagnose(goal, {unit: STOP, **setup})
                self.assertEqual(p.steps, (('restart_unit', {'unit': unit.split()[-1]}),))
                self.assertTrue(p.requested_only)
                with redirect_stdout(io.StringIO()):
                    cli.cmd_ask(SimpleNamespace(goal=[goal]))
                offer.assert_not_called()
                ask = Mock(return_value=False)
                agent.request(goal, agent.Screen(ask=ask))
                ask.assert_called_once()
                agent.request(goal, agent.Screen())
                offer.assert_called_once()
                apply.assert_not_called()

    def test_voice(self):
        self.answers = {CUPS: STOP, SOCKET: 'inactive'}
        self.enterContext(patch.object(desk, 'pending', return_value={}))
        self.enterContext(patch.object(talk.memory, 'command', return_value=None))
        self.enterContext(patch.object(desk, 'mine', return_value=True))
        self.enterContext(patch.object(actions, 'check_unit_stop', lambda args: args))
        command = self.enterContext(patch.object(desk, 'sh', return_value=(0, '')))
        save = self.enterContext(patch.object(desk, '_store'))
        result = talk.answer('принтер молчит')
        self.assertTrue(result.local and result.ask)
        self.assertEqual(save.call_args.args[0], 'pending.json')
        command.assert_called_once()
        self.assertEqual(command.call_args.args[0], 'pkcheck')

    def test_cli_local(self):
        self.enterContext(patch.object(agent, 'run', side_effect=AssertionError('ушло в модель')))
        for goal, _, expected in CASES:
            with self.subTest(goal=goal), redirect_stdout(io.StringIO()) as output:
                cli.cmd_ask(SimpleNamespace(goal=goal.split()))
                self.assertIn(expected.lower(), output.getvalue().lower())

    def test_no_password(self):
        with patch.object(cli.subprocess, 'call') as sudo, redirect_stdout(io.StringIO()) as out:
            cli.main(['do', 'всё мелкое'])
            self.assertIn('125 %', out.getvalue())
            sudo.assert_not_called()

    def test_night(self):
        def sudo(args):
            self.assertEqual(args[:-1], ['sudo', '/usr/bin/tropo', 'crew', '--lines', '--night', '--request-file'])
            self.assertEqual(json.loads(Path(args[-1]).read_text()), 'нет звука')
            return 7

        with (patch.object(cli.subprocess, 'call', sudo), patch('sys.stdin', io.StringIO('"нет звука"\n')),
              self.assertRaises(SystemExit) as end):
            cli.main(['crew', '--lines', '--night'])
        self.assertEqual(end.exception.code, 7)
        self.assertFalse(self.calls)

    def test_sudo(self):
        for command in ('crew', 'do'):
            with self.subTest(command=command), patch.object(cli.subprocess, 'call', return_value=0) as sudo:
                with self.assertRaises(SystemExit):
                    cli.main([command, 'нет звука'])
                sudo.assert_called_once()
                self.assertEqual(sudo.call_args.args[0][:-1], ['sudo', '/usr/bin/tropo', command, '--request-file'])
                self.assertFalse(Path(sudo.call_args.args[0][-1]).exists())

    def test_chat_start(self):
        with (patch.object(sys, 'argv', ['tropo', 'chat']), patch.object(cli.os, 'execvp', side_effect=SystemExit) as sudo,
              patch('builtins.input', side_effect=AssertionError('до sudo')), self.assertRaises(SystemExit)):
            cli.main(['chat'])
        sudo.assert_called_once_with('sudo', ['sudo', '/usr/bin/tropo', 'chat'])

    def test_confirmation(self):
        def sudo(args):
            self.assertEqual(args[:3], ['sudo', '/usr/bin/tropo', 'do'])
            with patch.object(base.os, 'geteuid', return_value=0):
                return cli.main(args[2:])

        with (patch.object(cli.subprocess, 'call', sudo), patch.object(cli.signal, 'signal'),
              patch.object(agent.engine, 'apply', return_value=agent.engine.Outcome(1, True, '')) as apply,
              patch('builtins.input', side_effect=['нет', 'нет звука', 'да', EOFError]), redirect_stdout(io.StringIO()) as out):
            with self.assertRaises(SystemExit) as end:
                cli.main(['do', 'нет звука'])
            self.assertEqual(end.exception.code, 0)
            apply.assert_not_called()
            with patch.object(base.os, 'geteuid', return_value=0):
                cli.main(['chat'])
            self.assertEqual(out.getvalue().count('Предлагаю включить звук'), 2)
            apply.assert_called_once()
            self.assertEqual(apply.call_args.args[0], [('sound_on', {})])

    def brigade(self, goal):
        self.enterContext(patch.object(crew.post, 'STATE', self.home))
        self.enterContext(patch.object(crew.journal, 'DB', self.home / 'journal.db'))
        self.enterContext(patch.object(crew, 'load_config', return_value={'agent': {'mode': 'auto', 'night_enabled': False}}))
        self.enterContext(patch.object(crew, 'sh'))
        self.enterContext(patch.object(crew, 'wake'))
        task = crew.submit(goal)
        self.assertTrue(crew.run())
        return crew.recent(task)[0]['details']

    def test_crew_prefers_known(self):
        self.answers = {'systemctl is-active NetworkManager.service': 'inactive',
                        'systemctl is-enabled NetworkManager.service': 'enabled', IP: '', IP6: '', NM: STOP}
        with (patch.object(health, 'probe', return_value=health.Health()), patch.object(agent.engine, 'offer') as offer,
              patch.object(agent.engine, 'apply', return_value=agent.engine.Outcome(1, True, '')) as apply):
            self.brigade('нет интернета')
            offer.assert_not_called()
            apply.assert_called_once()
            self.assertEqual(apply.call_args.args[0], [('restart_unit', {'unit': known.NM})])

    def test_crew_restart(self):
        self.answers = {CUPS: STOP, SOCKET: 'inactive'}
        with (patch.object(health, 'probe', return_value=health.Health()), patch.object(agent.engine, 'offer') as offer,
              patch.object(agent.engine, 'apply') as apply):
            self.brigade('принтер молчит')
            offer.assert_called_once()
            self.assertEqual(offer.call_args.args[0], [('restart_unit', {'unit': 'cups.service'})])
            apply.assert_not_called()

    def test_question(self):
        known.shutil.disk_usage.return_value.free = 1e9
        self.answers = {'paccache -dk2': 'finished dry run: 3 candidates'}
        ask = Mock(return_value=False)
        with (patch.object(agent.engine, 'apply') as apply, patch.object(agent.engine, 'offer') as offer,
              patch.object(base.os, 'geteuid', return_value=0), patch.object(cli.signal, 'signal'),
              patch('builtins.input', side_effect=['нет звука?', 'нет', EOFError]), redirect_stdout(io.StringIO()) as out):
            agent.request('место?', agent.Screen(ask=ask))
            ask.assert_called_once()
            self.assertIn('кэш', ask.call_args.args[0])
            cli.main(['chat'])
            self.assertIn('Предлагаю включить звук', out.getvalue())
            apply.assert_not_called()
            offer.assert_not_called()
        self.assertTrue(known.undoing('отмени?'))

    def test_question_crew(self):
        known.shutil.disk_usage.return_value.free = 1e9
        self.answers = {'paccache -dk2': 'finished dry run: 3 candidates'}
        with (patch.object(agent.engine, 'apply') as apply, patch.object(agent.engine, 'offer') as offer,
              patch.object(health, 'probe') as probe):
            details = self.brigade('место?')
            apply.assert_not_called()
            offer.assert_not_called()
            probe.assert_not_called()
            self.assertIn('1.0 ГБ', details)

    def test_model_question(self):
        reply = {'tasks': [{'role': 'fixer', 'goal': 'проверь соединение'}]}
        finish = {'action': 'finish', 'why': 'Ответ словами', 'args': {}}
        with (patch.object(crew.model, 'ask_json', side_effect=[reply, finish, finish]) as model,
              patch.object(health, 'probe', side_effect=[health.Health(), health.Health(network=False)]) as probe,
              patch.object(agent.pantry, 'live', return_value=True), patch.object(agent.model, 'weak', return_value=False)):
            self.assertIn('Ответ словами', self.brigade('можешь проверить соединение?'))
            self.assertIn('Goal: проверь соединение', model.call_args.args[0][1]['content'])
            self.assertIn('clean_package_cache', model.call_args.args[1]['properties']['action']['enum'])
            self.assertEqual(probe.call_count, 2)
            self.assertIn('Стало хуже: пропала сеть', crew.post.status())

    def speaker(self, *cmd):
        if cmd[1] == 'set-volume':
            self.level = f'Volume: {int(cmd[-1][:-1]) / 100:.2f}'
        if cmd[1] == 'set-mute':
            self.level = self.level.removesuffix(' [MUTED]') + (' [MUTED]' if cmd[-1] == '1' else '')
        return 0, self.level if cmd[1] == 'get-volume' else ''

    def test_desk_volume(self):
        self.level = 'Volume: 0.20'
        with patch.object(desk, 'sh', self.speaker):
            self.assertEqual(desk.volume(to=30).say, 'Громкость 30%.')
        self.assertNotIn(VOL, self.calls)

    def test_voice_two_actions(self):
        self.level = 'Volume: 0.20'
        reply = {'tool_calls': [{'function': {'name': 'volume', 'arguments': args}} for args in ('{}', '{"mute": true}')]}
        with (patch.object(talk, 'ask', return_value=reply) as ask, patch.object(talk, 'facts', return_value=''),
              patch.object(desk, 'sh', self.speaker)):
            self.assertEqual(talk.answer('назови громкость и выключи звук').say, 'Громкость 20%.\nЗвук выключил.')
            ask.assert_called_once()

    def test_voice_capabilities(self):
        with (patch.object(talk, 'ask', return_value={'content': 'Умею шутить.'}) as ask,
              patch.object(talk, 'facts', return_value=''), patch.object(desk, 'sh', return_value=(0, ''))):
            self.assertEqual(talk.answer('что ты умеешь?').say, 'Умею шутить.')
            ask.assert_called_once()

    def test_voice_network(self):
        for state, status, expected in [(20, 1, 'кабель'), (50, 2, 'страницу входа'), (70, 4, 'доступен'), (60, 3, 'ограничен')]:
            props = [(0, f'u {state}'), (0, f'u {status}')]
            with self.subTest(state=state), patch.object(desk, 'sh', side_effect=props):
                reply = talk.answer('не открываются сайты')
                self.assertEqual(reply.calls[0][0], 'check_internet')
                self.assertIn(expected, reply.say)

    def test_voice_offline(self):
        self.answers = {IP: '', IP6: ''}
        with patch.object(desk, 'sh', return_value=(0, 'u 20')):
            reply = talk.answer('нет интернета')
            self.assertFalse(reply.ask)
            self.assertIn('кабель', reply.say)

    def test_voice_before_reference(self):
        with patch.object(spravka, 'book') as book, patch.object(desk, 'sh', return_value=(1, '')):
            reply = talk.answer('не печатает принтер')
            self.assertIn('очеред', reply.say)
            self.assertFalse(reply.ask)
            book.assert_not_called()

    def test_voice_slow(self):
        with patch.object(desk, 'sh', return_value=(1, '')), patch.object(desk.shutil, 'disk_usage', side_effect=OSError):
            reply = talk.answer('компьютер тормозит')
            self.assertEqual(reply.calls[0][0], 'check_computer')
            self.assertIn('не смог проверить место', reply.say)

    def test_voice_disk(self):
        disk = SimpleNamespace(free=1e9, used=49e9, total=50e9)
        with (patch.object(desk, 'sh', return_value=(1, '')), patch.object(desk.shutil, 'disk_usage', return_value=disk),
              patch.object(actions, 'cache_candidates', return_value=[])):
            reply = talk.answer('мало места на диске')
            self.assertEqual(reply.calls[0][0], 'disk_space')
            self.assertIn('Мало места', reply.say)

    def test_voice_sound(self):
        self.answers = {VOL: 'Volume: 0.50'}
        with patch.object(desk, 'sh', return_value=(0, 'Volume: 0,20')):
            reply = talk.answer('нет звука')
            self.assertEqual(reply.calls[0][0], 'check_sound')
            self.assertIn('громкость 20%', reply.say)
            self.assertFalse(reply.ask)

    def test_voice_question(self):
        reply = {'tool_calls': [{'function': {'name': 'volume', 'arguments': '{"to": 50}'}}]}
        self.level = 'Volume: 0.50'
        with (patch.object(talk, 'ask', return_value=reply) as ask, patch.object(talk, 'facts', return_value=''),
              patch.object(desk, 'sh', side_effect=self.speaker) as commands):
            self.assertIn('50%', talk.answer('можно прибавить?').say)
            self.assertTrue(ask.call_args.kwargs['tools'])
            commands.assert_any_call('wpctl', 'set-volume', desk.SINK, '50%')
            self.assertIn('Пока ничего', talk.answer('что ты обо мне помнишь?').say)
            ask.assert_called_once()

    def test_louder_question(self):
        for goal in ('сделай громче?', 'можешь сделать погромче?'):
            self.level = 'Volume: 0.50'
            with (self.subTest(goal=goal), patch.object(talk, 'ask', side_effect=AssertionError('ушло в модель')),
                  patch.object(desk, 'sh', side_effect=self.speaker) as commands):
                self.assertIn('60%', talk.answer(goal).say)
                commands.assert_any_call('wpctl', 'set-volume', desk.SINK, '60%')

    def test_sound_question(self):
        def speaker(*cmd, **kw):
            if cmd[1] == 'set-mute':
                self.answers[VOL] = 'Volume: 0.50'
            return self.command(*cmd, **kw)

        with patch.object(actions, 'sh', speaker):
            question = talk.answer('нет звука?')
            self.assertTrue(question.ask)
            self.assertIn('Включить звук?', question.say)
            self.assertEqual(desk.pending()['action'], 'sound_on')
            self.assertFalse(any('set-' in cmd for cmd in self.calls))
            self.assertIn('включён', talk.answer('да').say)
            self.assertEqual(self.calls.count('wpctl set-mute @DEFAULT_AUDIO_SINK@ 0'), 1)
            self.assertFalse(desk.pending())

    def test_only_screen(self):
        self.answers = {'pacman -Qkq': PermissionError()}
        self.assertIn('125 %', agent.request('всё мелкое', agent.Screen()).summary)
        self.assertIn('125 %', self.brigade('всё мелкое'))
        self.assertEqual(self.calls, [KDE, KDE])

    def test_partial_scale(self):
        p, _ = self.diagnose('всё мелкое', {KDE: OK[KDE] + '\nOutput: 2 HDMI\n enabled'})
        for word in ('eDP-1', '125 %', 'HDMI', 'Не удалось'):
            self.assertIn(word, p.text)

    def test_ipv6(self):
        for bad in (Done(1, ''), PermissionError()):
            p, calls = self.diagnose('нет интернета', {IP: bad, IP6: 'default via fe80::1 dev wlan0'})
            self.assertEqual(calls, [IP, IP6, DNS])
            for word in ('IPv4', 'найден', 'не проверял, открываются ли сайты'):
                self.assertIn(word, p.text)

    def test_loopback(self):
        for ip in ('127.0.0.1', '::1', '::ffff:127.0.0.1'):
            p, _ = self.diagnose('нет интернета', {DNS: ip + ' archlinux.org'})
            self.assertNotIn('найден', p.text)

    def test_route_families(self):
        for first, second, expected in [('', '', False), ('default metric ошибка', '', None),
                                        ('default dev wan linkdown', 'default via fe80::1 dev wlan0', True)]:
            with self.subTest(first=first):
                read = Mock(side_effect=[first, second])
                self.assertIs(health.default_route(read), expected)

    def test_existing_phrases(self):
        self.enterContext(patch.object(desk, 'apps', return_value={}))
        self.enterContext(patch.object(desk, 'sh', return_value=(0, 'firefox.desktop')))
        self.enterContext(patch.object(desk, '_tropo', return_value=(None, Mock(search=Mock(return_value=[])))))
        self.enterContext(patch.object(desk, 'pending', return_value={}))
        self.enterContext(patch.object(talk.memory, 'command', return_value=None))
        self.enterContext(patch.object(talk, '_remember'))
        do = self.enterContext(patch.object(desk, 'do', return_value=desk.Result('проверка')))
        for filename in ('frazy.json', 'spravka_voprosy.json'):
            for row in json.loads((HERE / filename).read_text(encoding='utf-8')):
                with self.subTest(text=row['text']):
                    goal = row['text']
                    self.assertIsNone(trouble.diagnose(goal))
                    clean = talk.memory.hide(goal)
                    if calls := desk.quick(clean):
                        do.reset_mock()
                        talk.answer(goal)
                        do.assert_called_once_with(calls, goal)
                    elif answer := spravka.book().answer(clean):
                        self.assertTrue(talk.answer(goal).say.startswith(answer))

    def test_voice_priority(self):
        self.answers = {CUPS: STOP, SOCKET: 'inactive'}
        with (patch.object(desk, 'mine', return_value=True), patch.object(actions, 'check_unit_stop', lambda args: args),
              patch.object(desk, 'sh', return_value=(0, ''))):
            for goal, unit in [('принтер не печатает', CUPS), ('принтер молчит', CUPS), ('блютуз наушники не цепляются', BT)]:
                self.answers[unit] = STOP
                self.assertTrue(talk.answer(goal).ask)
                self.assertEqual(desk.pending()['action'], 'restart_unit')
                self.assertEqual(desk.pending()['args']['unit'], unit.split()[-1])
                self.assertIn('ничего', talk.answer('нет').say)
                self.assertFalse(desk.pending())
        self.answers.update({'systemctl is-enabled cups.service': 'disabled', 'systemctl is-enabled cups.socket': 'disabled'})
        ask = Mock(return_value=False)
        agent.request('принтер молчит', agent.Screen(ask=ask))
        self.assertIn('cups.socket', ask.call_args.args[0])
        result = talk.answer('принтер не печатает')
        self.assertIn('cups.socket', result.say)
        self.assertNotIn('перезапустить', result.say.lower())

    def test_unknown_volume(self):
        with patch.object(desk, 'sh', return_value=(0, 'мусор')):
            for value in ('', 'мусор', 'x' * 300000):
                self.answers = {VOL: value}
                reply = talk.answer('нет звука')
                self.assertFalse(reply.ask)
                self.assertEqual(reply.say, desk.check_sound().say)
                self.assertNotIn('Не вижу', reply.say)

    def test_sound_buttons(self):
        with patch.object(desk, 'sh', return_value=(0, OK[VOL])) as external:
            self.assertTrue(talk.answer('нет звука').ask)
            self.assertIn('ничего', talk.answer('нет').say)
            self.assertFalse(desk.pending())
            self.answers = {VOL: 'Volume: 0.00'}
            self.assertTrue(talk.answer('Тропо, у меня пропал звук!').ask)
            self.assertFalse(any('set-' in cmd for cmd in self.calls))

            def speaker(*cmd, **kw):
                if cmd[1] == 'set-volume':
                    self.answers[VOL] = 'Volume: 0.40'
                return self.command(*cmd, **kw)

            with patch.object(actions, 'sh', speaker):
                self.assertIn('включён', talk.answer('да').say)
                self.assertFalse(desk.decide(True).ok)
            self.assertEqual(self.calls.count('wpctl set-volume @DEFAULT_AUDIO_SINK@ 40%'), 1)
            external.assert_not_called()

    def test_access_complaints(self):
        self.answers = {'pacman -Qkq': Done(1, 'cups /var/cache/cups/rss\ncups /var/spool/cups/tmp')}
        with redirect_stdout(io.StringIO()) as out:
            cli.main(['ask', 'всё мелкое'])
            cli.main(['do', 'всё мелкое'])
        self.assertNotIn('cups', out.getvalue())
        self.assertNotIn('cups', self.brigade('всё мелкое'))
        self.assertNotIn('pacman -Qkq', self.calls)

    def test_access(self):
        self.answers = {'pacman -Qkq': Done(1, 'cups /var/cache/cups/rss\ncups /var/spool/cups/tmp')}
        with patch.object(Path, 'lstat', side_effect=PermissionError()):
            self.assertFalse(known.scan())

    def test_no_adapter(self):
        p, _ = self.diagnose('блютуз наушники не цепляются', {BT: STOP + '\nConditionResult=no'})
        self.assertIn('адаптер', p.text)
        self.assertFalse(p.steps)

    def test_no_printers(self):
        for output in ('No destinations added', 'lpstat: No destinations added.'):
            p, _ = self.diagnose('принтер молчит', {LP: Done(1, output)})
            self.assertIn('Принтер не добавлен', p.text)

    def test_variants(self):
        for goal, expected in [('звука нет', VOL), ('не слышно', VOL), ('вай-фай не работает', DNS),
                               ('wi-fi не работает', DNS), ('интернета нет', DNS), ('компьютер очень тормозит', CPU)]:
            with self.subTest(goal=goal):
                self.assertIn(expected, self.diagnose(goal)[1])
        for goal in ('поставь программу для звука', 'не слышно собеседника', 'звука нет и экран мигает',
                     'вай-фай не работает на телефоне', 'компьютер очень тормозит в игре'):
            self.assertEqual(self.diagnose(goal), (None, []))


class Commands(unittest.TestCase):
    def test_voice_import_is_light(self):
        result = subprocess.run(
            [sys.executable, '-c', 'import sys; import tropo.malysh.talk; '
             'assert not {"tropo.trouble", "tropo.known", "tropo.actions"}.intersection(sys.modules)'],
            env=dict(os.environ, PYTHONPATH=str(HERE.parents[1] / 'src')), capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())

    def test_output_limit(self):
        with self.assertRaisesRegex(trouble.Unclear, 'слишком длинный'):
            trouble._read(sys.executable, '-c', 'print("x"*300000)')

    def test_timeout(self):
        with self.assertRaisesRegex(trouble.Unclear, 'Не дождался'):
            trouble._read(sys.executable, '-c', 'import time; time.sleep(8)')

    def test_real_pipe_limit(self):
        result = base.sh(sys.executable, '-c', 'print("x"*300000)', max_bytes=base.DIAGNOSTIC_LIMIT)
        self.assertEqual(result, Done(125, ''))
