import io
import sys
import tempfile
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))


class Upgrade(unittest.TestCase):
    def setUp(self):
        from tropo import crew, engine, fetch, games, health, journal, upgrade
        from tropo.base import Done

        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.plan = upgrade.Plan(2, 5000000, 20000000, 10000000, 0, [])
        self.lock = self.root / 'db.lck'
        conf = self.root / 'pacman.conf'
        conf.write_text('[options]\n[core]\nInclude = /etc/pacman.d/mirrorlist\n')
        for module, name, value in (
            (engine, 'STATE', self.root), (journal, 'STATE', self.root), (journal, 'DB', self.root / 'journal'),
            (upgrade, 'PROC', self.root), (upgrade, 'LOCK', self.lock), (upgrade, 'LOG', self.root / 'log'),
            (upgrade, 'NET', self.root / 'net'),
            (upgrade, 'ETC', self.root), (upgrade, 'MODULES', self.root), (crew, 'POWER', self.root / 'power'),
            (engine, 'SETTLE', 0), (games, 'CONF', conf),
        ):
            self.enterContext(patch.object(module, name, value))
        self.space = self.enterContext(patch.object(upgrade.shutil, 'disk_usage', return_value=Mock(free=5e9)))
        self.boot = self.enterContext(patch.object(upgrade, 'boot_id', return_value='before'))
        self.probe = self.enterContext(patch.object(health, 'probe', return_value=health.Health(free_gb=3)))
        self.snap = self.enterContext(patch.object(engine, 'snap'))
        self.snap.booted.return_value = False
        self.snap.pre.return_value = 10
        self.snap.post.return_value = 11
        self.enterContext(patch.object(engine, 'sh'))
        self.pac = self.enterContext(patch.object(upgrade, 'sh', return_value=Done(0, '')))
        self.enterContext(patch.object(engine, 'look'))
        self.fetch = self.enterContext(patch.object(fetch, 'refresh'))

    def apply(self):
        from tropo import engine

        return engine.apply([('update_system', {})], 'Arch', '', 'человек', plan=self.plan)

    def test_errors(self):
        from tropo import upgrade

        for raw, expected in [
            ('error: git: signature from "Test" is unknown trust', 'Неизвестный ключ'),
            ('error: failed to commit transaction (conflicting files)\nlinux: /boot/vmlinuz-linux exists in filesystem',
             'Файл уже существует'),
            ('error: failed to prepare transaction (could not satisfy dependencies)', 'Зависимости'),
            ("error: failed retrieving file 'core.db' from mirror : Connection timed out after 10000 milliseconds",
             'Зеркало'),
            ('error: Partition / too full: 512 blocks needed, 24 blocks free', 'Кончилось место'),
            ("error: failed retrieving file 'linux.pkg.tar.zst' from mirror : Recv failure: Connection reset by peer",
             'Прервалась связь'),
        ]:
            with self.subTest(raw=raw):
                self.assertTrue(upgrade.explain(raw).startswith(expected))
                self.assertIn(raw, upgrade.explain(raw))
        self.assertEqual(upgrade.explain('other error'), 'other error')

    def test_space_and_battery(self):
        from tropo import crew
        from tropo.base import TropoError

        self.space.return_value.free = 1.01e9
        with self.assertRaisesRegex(TropoError, 'Мало места'):
            self.apply()
        self.space.return_value.free = 5e9
        bat = crew.POWER / 'BAT0'
        bat.mkdir(parents=True)
        (bat / 'type').write_text('Battery')
        (bat / 'capacity').write_text('29')
        (bat / 'status').write_text('Discharging')
        with self.assertRaisesRegex(TropoError, '30 %'):
            self.apply()
        self.snap.pre.assert_not_called()
        (bat / 'capacity').write_text('30')
        self.plan.check()
        (bat / 'capacity').write_text('15')
        (bat / 'status').write_text('Charging')
        self.plan.check()

    def test_lock(self):
        from tropo.base import TropoError

        self.lock.touch()
        proc = self.root / '123'
        proc.mkdir()
        (proc / 'comm').write_text('pacman\n')
        with self.assertRaisesRegex(TropoError, 'pacman'):
            self.apply()
        self.snap.pre.assert_not_called()
        self.assertTrue(self.lock.exists())
        (proc / 'comm').write_text('packagekitd\n')
        (proc / 'fd').mkdir()
        (proc / 'fd/3').symlink_to(self.root / 'closed')
        (proc / 'fd/7').symlink_to(self.lock)
        with self.assertRaisesRegex(TropoError, 'магазин'):
            self.apply()
        self.assertTrue(self.lock.exists())
        (proc / 'fd/7').unlink()
        self.plan.check()
        self.assertTrue(self.lock.exists())
        self.plan.check(clean=True)
        self.assertFalse(self.lock.exists())

    def test_decline(self):
        from tropo import cli, journal

        self.lock.touch()
        with (patch.object(cli, 'root'), patch.object(cli.games, 'prepare', return_value=(self.plan, [], [])),
              patch.object(cli.upgrade, 'news', return_value='headline https://archlinux.org/news/item/'),
              patch.object(cli, 'yes', return_value=False) as ask, patch.object(cli.selfupdate, 'update') as own,
              patch('builtins.print')):
            cli.cmd_update(None)
            own.assert_not_called()
            for text in ['Пакетов: 2', '5 МБ', '10 МБ', 'headline', 'https://archlinux.org/news/item/']:
                self.assertIn(text, ask.call_args.args[0])
        self.snap.pre.assert_not_called()
        self.assertFalse(journal.DB.exists())
        self.assertTrue(self.lock.exists())

    def test_news(self):
        from tropo import upgrade

        item = ('<item><title>{}</title><link>https://archlinux.org/news/{}/</link>'
                '<pubDate>Tue, 01 Jan {} 12:00:00 +0000</pubDate><description>private</description></item>')
        data = '<rss>' + item.format('manual intervention', 'old', 2019) + item.format('ordinary', 'other', 2026)
        data += item.format('Manual intervention required', 'keep', 2025) + '</rss>'
        with patch.object(upgrade, 'urlopen', return_value=io.BytesIO(data.encode())):
            text = upgrade.news(1600000000)
            self.assertIn('Manual intervention required', text)
            self.assertIn('/keep/', text)
            for word in ['private', 'other', 'old']:
                self.assertNotIn(word, text)
        with patch.object(upgrade, 'urlopen', side_effect=TimeoutError):
            self.assertEqual(upgrade.news(0), '')

    def test_news_about_other_programs(self):
        from tropo import upgrade
        from tropo.base import Done

        item = ('<item><title>{} requires manual intervention</title><link>https://archlinux.org/news/{}/</link>'
                '<pubDate>Tue, 01 Dec 2026 12:00:00 +0000</pubDate></item>')
        data = '<rss>' + ''.join(item.format(*x) for x in (('kea &gt;= 1:3.0.3-6 update', 'kea'), ('Mkinitcpio &gt;=42', 'mk'),
                                                           ('A big rebuild', 'big'))) + '</rss>'
        self.pac.side_effect = lambda *a, **k: Done(0, 'mkinitcpio\nlinux\n' if a[1] == '-Qq' else 'kea\nmkinitcpio\nlinux\n')
        with patch.object(upgrade, 'urlopen', return_value=io.BytesIO(data.encode())):
            text = upgrade.news(0)
        self.assertNotIn('/kea/', text)        # не стоит
        self.assertIn('/mk/', text)
        self.assertIn('/big/', text)           # не поняли, о чём: показываем

    def _arch_news_feed(self):
        # Заголовки новостей Arch из прогона 28.12.2026 (#9).
        return ('<rss><channel><item><title>Update to ca-certificates-mozilla ≥ 3.131.1-1 to prevent man-in-the-middle attacks'
                '</title><link>https://archlinux.org/news/ca-certificates/</link>'
                '<pubDate>Wed, 21 Oct 2026 12:00:00 +0000</pubDate></item>'
                '<item><title>Update to php ≥ 8.5.12 and/or php-legacy ≥ 8.3.36 to prevent remote code execution</title>'
                '<link>https://archlinux.org/news/php-update/</link><pubDate>Wed, 21 Oct 2026 12:00:00 +0000</pubDate></item>'
                '<item><title>gcc-libs to be replaced by libgcc, libstdc++, etc. by next gcc release</title>'
                '<link>https://archlinux.org/news/gcc-libs/</link><pubDate>Thu, 24 Dec 2026 12:00:00 +0000</pubDate></item>'
                '</channel></rss>').encode()

    def _arch_local(self, ca, compare, foreign='', php=''):
        from tropo.base import Done

        def run(*cmd, **kwargs):
            if cmd == ('pacman', '-Q'):
                return Done(0, f'base 3-3\n{f"ca-certificates-mozilla {ca}" if ca else ""}\n{php}')
            if cmd == ('pacman', '-Qm'):
                return Done(0 if foreign else 1, foreign)
            if cmd[:1] == ('vercmp',):
                return Done(0, str(compare))
            if cmd == ('pacman', '-Qq'):
                return Done(0, 'base\nca-certificates-mozilla')
            if cmd == ('pacman', '-Slq'):
                return Done(0, 'base\nca-certificates-mozilla\ngcc-libs\nphp')
            raise AssertionError(cmd)

        self.pac.side_effect = run

    def test_advisories_actual_arch_versions(self):
        from tropo import upgrade

        for days, version, cmp, expected in ((90, '3.130-1', -1, True), (30, '3.134-1', 1, False),
                                             (90, '3.131.1-1', 0, False), (90, '', 0, False)):
            with self.subTest(days=days, version=version):
                self._arch_local(version, cmp)
                since = datetime(2026, 12, 28, tzinfo=UTC).timestamp() - days * 86400
                with patch.object(upgrade, 'urlopen', side_effect=lambda *a, **k: io.BytesIO(self._arch_news_feed())):
                    text = upgrade.advisories(since)
                    self.assertEqual(upgrade.news(since), '')  # новости безопасности не ручное вмешательство
                self.assertEqual('дыру в сертификатах' in text, expected)
                self.assertNotIn('php-update', text)
                self.assertNotIn('gcc-libs', text)
                if expected:
                    self.assertIn('https://archlinux.org/news/ca-certificates/', text)
                    self.pac.assert_any_call('vercmp', '3.130-1', '3.131.1-1', errors=False)

    def test_gcc_news_only_foreign_packages(self):
        from tropo import upgrade

        for foreign, expected in (('', False), ('tropoklad 0.2.2-1', False),
                                  ('tropoklad 0.2.2-1\ntropoklad-voice 1-1', False),
                                  ('local-driver 1-1', True),
                                  ('tropoklad 0.2.2-1\nlocal-driver 1-1', True)):
            self._arch_local('3.134-1', 1, foreign=foreign)
            with patch.object(upgrade, 'urlopen', return_value=io.BytesIO(self._arch_news_feed())):
                text = upgrade.advisories(0)
            self.assertEqual('gcc-libs' in text, expected)
            self.assertNotIn('сертификатах', text)

    def test_advisories_long_title(self):
        from tropo import upgrade

        self._arch_local('3.130-1', -1)
        data = (f'<rss><channel><item><title>prevent {"a" * 30000}</title>'
                '<link>https://archlinux.org/news/long/</link></item></channel></rss>').encode()
        with patch.object(upgrade, 'urlopen', return_value=io.BytesIO(data)):
            start = time.monotonic()
            self.assertEqual(upgrade.advisories(0), '')
            self.assertLess(time.monotonic() - start, 1)
        self.assertFalse(any(c.args[:1] == ('vercmp',) for c in self.pac.call_args_list))

    def test_nonblocking_advisories_when_rss_unavailable(self):
        from tropo import upgrade

        self._arch_local('3.130-1', -1)
        with patch.object(upgrade, 'urlopen', side_effect=TimeoutError):
            self.assertEqual(upgrade.advisories(0), '')

    def test_daily_security_does_not_cancel_update(self):
        from tropo import daily, engine, upgrade
        from tropo.base import Done

        self._arch_local('3.130-1', -1)
        for manual in (False, True):
            with self.subTest(manual=manual):
                data = self._arch_news_feed()
                if manual:
                    data = data.replace(b'</channel>', b'<item><title>manual intervention required</title>'
                                        b'<link>https://archlinux.org/news/manual/</link>'
                                        b'<pubDate>Thu, 24 Dec 2026 12:00:00 +0000</pubDate></item></channel>')
                config = {'agent': {'mode': 'auto', 'improve': False, 'update': True}}
                with (patch.object(daily, 'load_config', return_value=config),
                      patch.object(daily, 'REPORT', self.root / 'report.json'),
                      patch.object(daily, 'diagnose', return_value=[]), patch.object(daily, 'updates', return_value=2),
                      patch.object(engine, 'recover_self', return_value=False), patch.object(upgrade, 'review'),
                      patch.object(daily.games, 'prepare', return_value=(self.plan, [], [])),
                      patch.object(engine, 'apply', return_value=engine.Outcome(42, True, 'тестовый результат')) as apply,
                      patch.object(daily.selfupdate, 'update', return_value=Done(0, '')),
                      patch.object(daily.pantry, 'daily_check'), patch.object(daily.pantry, 'warning', return_value=''),
                      patch.object(upgrade, 'urlopen', side_effect=lambda *a, raw=data, **k: io.BytesIO(raw))):
                    report = daily.run(None)
                text = '\n'.join(report['lines'])
                self.assertIn('дыру в сертификатах', text)
                if manual:
                    apply.assert_not_called()
                    self.assertIn('Arch просит ручного вмешательства', text)
                    self.assertTrue(report['lines'][0].startswith('Arch просит ручного вмешательства'))
                else:
                    apply.assert_called_once_with([('update_system', {})], 'обновление', 'ежедневное обновление',
                                                  daily.AUTHOR, plan=self.plan)
                    self.assertIn('Обновил пакеты: 2', text)
                    self.assertTrue(report['lines'][0].startswith('Обновил пакеты: 2'))
                    self.assertIn('дыру в сертификатах', report['lines'][1])
                    self.assertNotIn('Arch просит ручного вмешательства', text)

    def test_advice_before_question(self):
        from tropo import cli, upgrade

        self._arch_local('3.130-1', -1)
        with (patch.object(cli, 'root'), patch.object(cli.games, 'prepare', return_value=(self.plan, [], [])),
              patch.object(upgrade, 'urlopen', side_effect=lambda *a, **k: io.BytesIO(self._arch_news_feed())),
              patch.object(cli, 'yes', return_value=False) as ask, patch('builtins.print')):
            cli.cmd_update(None)
        self.assertIn('дыру в сертификатах', ask.call_args.args[0])

    def test_hook_and_false_mirror_explanation(self):
        from tropo import upgrade

        raw = (':: Running post-transaction hooks...\n(15/26) Loading new kernel modules...\n'
               'System has not been booted with systemd as init system (PID 1). Can\'t operate.\n'
               'Failed to connect to system scope bus via local transport: Host is down\n'
               'error: command failed to execute correctly\n(16/26) Rebuilding certificate stores...\n')
        boot, text = upgrade.hook_failures(raw)
        self.assertFalse(boot)
        self.assertIn('Loading new kernel modules', text)
        self.assertIn('Перезагрузи компьютер', text)
        self.assertNotIn('Rebuilding certificate stores', text)
        self.assertEqual(upgrade.hook_failures('(16/26) Rebuilding certificate stores...\n'), (False, ''))
        for line in ('Failed to connect to audit log, ignoring: Invalid argument',
                     'Failed to connect to system scope bus via local transport: Host is down',
                     'Failed to connect to system scope bus via local transport: Connection refused',
                     'Failed to connect to audit log, ignoring: Connection refused'):
            self.assertEqual(upgrade.explain(line), line)
        self.assertTrue(upgrade.explain('error: Failed to connect to mirror.example').startswith('Зеркало Arch'))
        raw = ('Failed to connect to system scope bus via local transport: Connection refused\n'
               'error: failed retrieving file: Connection refused')
        self.assertTrue(upgrade.explain(raw).startswith('Зеркало Arch'))
        self.assertIn(raw, upgrade.explain(raw))

    def test_pacman_success_with_failed_hook(self):
        from tropo import actions, journal
        from tropo.base import Done

        raw = (':: Running post-transaction hooks...\n(15/26) Loading new kernel modules...\n'
               "System has not been booted with systemd as init system (PID 1). Can't operate.\n"
               'Failed to connect to system scope bus via local transport: Host is down\n'
               'error: command failed to execute correctly\n(16/26) Rebuilding certificate stores...\n')
        with patch.object(actions, 'sh', return_value=Done(0, raw)):
            result = actions._pacman('-Syyu')
            self.assertTrue(result.ok)
            self.assertIn('Loading new kernel modules', result.out)
            self.assertIn('Перезагрузи компьютер', result.out)
        with patch.object(actions, 'sh', return_value=Done(0, '(16/26) Rebuilding certificate stores...\n')):
            self.assertEqual(actions._pacman('-Syyu').out, '')
        with patch.object(actions, 'sh', side_effect=[Done(0, ''), Done(0, raw)]):
            done = self.apply()
        self.assertTrue(done.ok)
        self.assertIn('Loading new kernel modules', done.text)
        self.assertIn('Перезагрузи компьютер', done.text)
        self.assertEqual(journal.get(done.id)['status'], 'done')
        self.snap.revert.assert_not_called()
        self.snap.rollback.assert_not_called()

    def test_boot_hook_failure_reverts(self):
        from tropo import actions, journal, upgrade
        from tropo.base import Done

        err = 'error: command failed to execute correctly\n'
        module = '(1/3) Loading new kernel modules...\n' + err
        for step in ('Updating linux initcpios', 'Running mkinitcpio', 'Building initramfs',
                     'Updating GRUB bootloader', 'Updating systemd-boot'):
            with self.subTest(step=step):
                raw = module + f'(2/3) {step}...\n' + err + '(3/3) Rebuilding certificate stores...\n'
                boot, text = upgrade.hook_failures(raw)
                self.assertTrue(boot)
                self.assertIn(step, text)
                self.assertNotIn('Перезагрузи', text)
                with patch.object(actions, 'sh', return_value=Done(0, raw)):
                    result = actions._pacman('-Syyu')
                self.assertFalse(result.ok)
                self.assertIn('Образ загрузки не собрался', result.out)
                self.assertNotIn('Вернул', result.out)  # возврат ещё не произошёл
        self.snap.revert.reset_mock()
        with patch.object(actions, 'sh', side_effect=[Done(0, ''), Done(0, raw)]):
            done = self.apply()
        self.assertFalse(done.ok)
        self.assertIn('Образ загрузки не собрался', done.text)
        self.assertIn('Вернул файлы как были', done.text)
        self.assertNotIn('Перезагрузи', done.text)
        self.assertEqual(journal.get(done.id)['status'], 'reverted')
        self.snap.revert.assert_called_once_with(10, 11)

    def test_other_hook_failure_does_not_revert_or_reboot(self):
        from tropo import actions, journal
        from tropo.base import Done

        raw = ('(1/2) Rebuilding certificate stores...\nerror: command failed to execute correctly\n'
               '(2/2) Updating font cache...\n')
        with patch.object(actions, 'sh', side_effect=[Done(0, ''), Done(0, raw)]):
            done = self.apply()
        self.assertTrue(done.ok)
        self.assertIn('Rebuilding certificate stores', done.text)
        self.assertIn('Проверь, всё ли работает', done.text)
        self.assertNotIn('Перезагрузи', done.text)
        self.assertEqual(journal.get(done.id)['status'], 'done')
        self.snap.revert.assert_not_called()

    def test_service_fell_while_files_were_replaced(self):
        """Служба упёрлась в предел запусков, пока pacman менял её файлы: поднимаем. Не поднялась, значит сломана."""
        from tropo import actions, engine, health, journal
        from tropo.base import Done

        well, ill = health.Health(free_gb=3), health.Health(frozenset({'a.service', 'a.socket'}), free_gb=3)
        for probes, ok in (([well, ill, well], True), ([well, ill, ill, well], False)):
            with self.subTest(ok=ok), patch.object(actions, 'sh', return_value=Done(0, '')):
                engine.sh.reset_mock()
                self.probe.side_effect = probes
                done = self.apply()
                self.assertEqual((done.ok, journal.get(done.id)['status']), (ok, 'done' if ok else 'reverted'))
                engine.sh.assert_any_call('systemctl', 'reset-failed', 'a.service', 'a.socket')
                engine.sh.assert_any_call('systemctl', 'start', 'a.service', 'a.socket', timeout=120)
        self.assertIn('упала служба a.service', done.text)

    def test_old_systemd_is_back(self):
        """Вернули прежний systemd: запущенный должен перезапустить себя, иначе не поднимется ни одна служба."""
        from tropo import engine

        (self.root / '1').mkdir()
        for exe, command in (('systemd', 'daemon-reload'), ('systemd (deleted)', 'daemon-reexec')):
            with self.subTest(exe):
                engine.sh.reset_mock()
                (self.root / '1/exe').unlink(missing_ok=True)
                (self.root / '1/exe').symlink_to(exe)
                engine._revert(1, 2, {})
                self.assertEqual(engine.sh.call_args_list[0].args, ('systemctl', command))

    def test_interruption(self):
        from tropo import actions, engine, journal
        from tropo.base import Done

        paths = [self.root / name for name in ('sync.db', 'local.db', 'kernel')]
        for p in paths:
            p.write_text('old')

        def pacman(*cmd, **kwargs):
            if cmd[1] == '-Syy':
                self.assertIn('archlinux-keyring', cmd)
                for p in paths[:2]:
                    p.write_text('new')
                return Done(0, '')
            self.assertEqual(cmd[1], '-Syyu')
            paths[2].write_text('new')
            raise SystemExit

        self.snap.revert.side_effect = lambda *_: [p.write_text('old') for p in paths]
        with patch.object(actions, 'sh', pacman), self.assertRaises(SystemExit):
            self.apply()
        self.assertEqual(journal.get()['status'], 'started')
        self.assertTrue(all(p.read_text() == 'new' for p in paths))
        self.assertTrue(engine.recover_self())
        self.snap.revert.assert_called_once_with(10, 11)
        self.assertTrue(all(p.read_text() == 'old' for p in paths))
        self.assertEqual(journal.recent(1)[0]['status'], 'reverted')

    def test_no_internet_touches_nothing(self):
        from tropo import engine, fetch, journal
        from tropo.base import Done, TropoError

        self.fetch.side_effect = fetch.Offline('Интернета нет уже 5 минут. Скачано 40 МБ из 90, это сохранено.')
        with self.assertRaisesRegex(TropoError, 'это сохранено. Ничего не менял. Проверь интернет и повтори'):
            self.apply()
        with patch.object(fetch, 'wanted', return_value=[]) as wanted, patch.object(fetch, 'load') as load:
            load.side_effect = fetch.Gone('Файла vlc уже нет.')
            with (patch('tropo.actions.sh', return_value=Done(0, '')),
                  self.assertRaisesRegex(TropoError, 'Обнови систему и повтори')):
                engine.apply([('install_package', {'package': 'vlc'})], 'vlc', '', 'человек')
            self.assertEqual(wanted.call_args.args[3:], ('-S', '--needed', 'vlc'))
        self.snap.pre.assert_not_called()
        self.assertFalse(journal.recent(1))

    def test_pacman_failed(self):
        from tropo import actions
        from tropo.base import Done

        with patch.object(actions, 'sh', side_effect=[Done(0, ''), Done(1, 'No space left on device')]):
            done = self.apply()
        self.assertFalse(done.ok)
        self.assertIn('Кончилось место', done.text)
        self.snap.revert.assert_called_once_with(10, 11)

    def boot_check(self, bad):
        from tropo import actions, health, upgrade
        from tropo.base import Done

        with patch.object(actions, 'sh', return_value=Done(0, '')) as run:
            self.assertTrue(self.apply().ok)
            self.assertEqual([c.args[1] for c in run.call_args_list], ['-Syy', '-Syyu'])
        self.assertLess(time.time() - upgrade.last_update(), 10)
        self.probe.reset_mock()
        upgrade.after_boot()
        self.probe.assert_not_called()
        self.boot.return_value = 'next'
        self.probe.return_value = health.Health(network=not bad, free_gb=3)
        self.assertTrue(upgrade.mark().exists())
        upgrade.after_boot()
        self.assertEqual(upgrade.mark().exists(), bad)
        self.probe.assert_called_once()
        self.snap.revert.assert_not_called()
        self.snap.rollback.assert_not_called()
        return upgrade.warning()

    def test_worse(self):
        warning = self.boot_check(True)
        from tropo import health, upgrade

        self.assertEqual(warning['snapshot'], 10)
        self.assertIn('пропала сеть', warning['text'])
        # Починилось само: предупреждение уходит при следующей проверке, метка тоже.
        self.probe.return_value = health.Health(free_gb=3)
        upgrade.review()
        self.assertIsNone(upgrade.warning())
        self.assertFalse(upgrade.mark().exists())

    def test_away_from_wifi(self):
        from tropo import health, upgrade

        (upgrade.NET / 'wlan0/device').mkdir(parents=True)
        self.probe.return_value = health.Health(free_gb=3)
        self.boot_check(False)
        with patch.object(upgrade, 'latest', return_value=dict(upgrade.latest(), warning=None)):
            self.probe.return_value = health.Health(frozenset({upgrade.WAITS}), False, False, free_gb=3)
            upgrade.review()
            self.assertIsNone(upgrade.warning())
            self.probe.return_value = health.Health(frozenset({'sddm.service'}), False, False, free_gb=3)
            upgrade.review()
        self.assertEqual(upgrade.warning()['text'], 'После обновления стало хуже: упала служба sddm.service.')

    def test_ok(self):
        self.assertIsNone(self.boot_check(False))

    def test_ignore_and_notices(self):
        from tropo import actions
        from tropo.base import Done

        self.plan.skip.extend(['archlinux-*', 'linux'])
        self.assertIn('IgnorePkg', self.plan.describe())
        (self.root / 'old.pacnew').touch()

        def run(*cmd, **kwargs):
            self.assertEqual(cmd[1], '-Syyu')
            (self.root / 'new.pacnew').touch()
            return Done(0, '')

        with patch.object(actions, 'sh', run), patch('tropo.upgrade.modules', side_effect=[True, False]):
            done = self.apply()
        self.assertIn('флешка', done.text)
        self.assertIn('new.pacnew', done.text)
        self.assertNotIn('old.pacnew', done.text)

    def test_completed_only(self):
        from tropo import upgrade

        upgrade.LOG.write_text(
            '[2024-10-10T00:00:00+0000] [PACMAN] starting full system upgrade\n'
            '[2024-10-10T00:00:15+0000] [ALPM] transaction completed\n'
            '[2025-10-10T00:00:00+0000] [PACMAN] starting full system upgrade\n'
            "[2025-10-10T00:00:10+0000] [PACMAN] Running 'pacman -S nano'\n"
            '[2025-10-10T00:00:15+0000] [ALPM] transaction completed\n')
        self.assertEqual(upgrade.last_update(), 1728518415)
        # Свежая установка: первая запись журнала и есть последнее полное обновление, старые новости не о ней.
        upgrade.LOG.write_text("[2025-10-10T00:00:00+0000] [PACMAN] Running 'pacman -r /mnt -Sy base'\n"
                               "[2025-10-11T00:00:00+0000] [PACMAN] Running 'pacman -S nano'\n")
        self.assertEqual(upgrade.last_update(), 1760054400)

    def test_nothing_new(self):
        from tropo import cli
        from tropo.base import Done

        self.plan = type(self.plan)(0, 0, 0, 0, 0, [])
        for own, said in ((Done(0, ''), 'Всё свежее'), (Done(1, 'Нет связи с сервером.'), 'Нет связи')):
            with (self.subTest(said), patch.object(cli, 'root'), patch('builtins.print') as out,
                  patch.object(cli.games, 'prepare', return_value=(self.plan, [], [])), patch.object(cli, 'yes') as ask,
                  patch.object(cli.upgrade, 'news', return_value=''), patch.object(cli.selfupdate, 'update', return_value=own)):
                cli.cmd_update(None)
                ask.assert_not_called()
                self.assertIn(said, out.call_args.args[0])
        self.snap.pre.assert_not_called()

    def test_window(self):
        import json

        from tropo import actions, cli
        from tropo.base import Done

        stream = io.StringIO()
        with (patch.object(cli, 'root'), patch.object(cli.games, 'prepare', return_value=(self.plan, [], [])),
              patch.object(cli.upgrade, 'news', return_value='headline'), patch('sys.stdout', stream),
              patch('sys.stdin', io.StringIO('да\n')), patch.object(actions, 'sh', return_value=Done(0, '')),
              patch.object(cli.selfupdate, 'update', return_value=Done(0, ''))):
            self.assertEqual(cli.main(['update', '--lines']), 0)
        events = [json.loads(line) for line in stream.getvalue().splitlines()]
        self.assertIn('headline', events[1]['ask'])
        self.assertTrue(events[2]['confirmed'])
        self.assertIn('ключи', events[3]['say'])
        self.assertIn('Arch обновлён', events[-1]['end'])
