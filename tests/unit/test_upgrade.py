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

    def _hook_fixture(self, hooks):
        """Формат libalpm hook.c / util.c, настоящий вывод и строки дочернего процесса отдельно."""
        stamp = '[2026-12-28T04:00:00+0000]'
        log = [f"{stamp} [PACMAN] Running 'pacman -Syyu'", f'{stamp} [ALPM] transaction started',
               f'{stamp} [ALPM] transaction completed']
        output = [':: Running post-transaction hooks...']
        for index, (name, title, child, failed) in enumerate(hooks, 1):
            log.append(f"{stamp} [ALPM] running '{name}'...")
            output.append(f'({index}/{len(hooks)}) {title}...')
            for line in child:
                log.append(f'{stamp} [ALPM-SCRIPTLET] {line}')
                output.append(line)
            if failed:
                output.append('error: command failed to execute correctly')
        return '\n'.join(output) + '\n', '\n'.join(log) + '\n'

    def test_hook_and_false_mirror_explanation(self):
        from tropo import upgrade

        raw, log = self._hook_fixture([
            ('30-systemd-modules-load.hook', 'Loading new kernel modules',
             ["System has not been booted with systemd as init system (PID 1). Can't operate.",
              'Failed to connect to system scope bus via local transport: Host is down'], True),
            ('80-ca-certificates.hook', 'Rebuilding certificate stores', [], False),
        ])
        report = upgrade.hook_failures(raw, log)
        text = report.warning
        self.assertFalse(report.fatal)
        self.assertIn('Loading new kernel modules', text)
        self.assertIn('Перезагрузи компьютер', text)
        self.assertNotIn('Rebuilding certificate stores', text)
        success, success_log = self._hook_fixture([('80-ca-certificates.hook', 'Rebuilding certificate stores', [], False)])
        self.assertEqual(upgrade.hook_failures(success, success_log), upgrade.HookReport(False))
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
        from tropo import actions, journal, upgrade
        from tropo.base import Done

        raw, log = self._hook_fixture([
            ('30-systemd-modules-load.hook', 'Loading new kernel modules',
             ['Failed to connect to system scope bus via local transport: Host is down'], True),
            ('80-ca-certificates.hook', 'Rebuilding certificate stores', [], False),
        ])
        with (patch.object(actions, 'sh', return_value=Done(0, raw)),
              patch.object(upgrade, 'hook_log_end', return_value=log)):
            result = actions._pacman('-Syyu')
            self.assertTrue(result.ok)
            self.assertIn('Loading new kernel modules', result.out)
            self.assertIn('Перезагрузи компьютер', result.out)
        success, success_log = self._hook_fixture([('80-ca-certificates.hook', 'Rebuilding certificate stores', [], False)])
        with (patch.object(actions, 'sh', return_value=Done(0, success)),
              patch.object(upgrade, 'hook_log_end', return_value=success_log)):
            self.assertEqual(actions._pacman('-Syyu').out, '')
        with (patch.object(actions, 'sh', side_effect=[Done(0, ''), Done(0, raw)]),
              patch.object(upgrade, 'hook_log_end', return_value=log)):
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

        for name, step in (('90-mkinitcpio-install.hook', 'Updating linux initcpios'),
                           ('90-mkinitcpio-install.hook', 'Running mkinitcpio'),
                           ('90-mkinitcpio-install.hook', 'Building initramfs'),
                           ('99-grub.hook', 'Updating GRUB bootloader'),
                           ('95-systemd-boot.hook', 'Updating systemd-boot')):
            with self.subTest(step=step):
                raw, log = self._hook_fixture([
                    ('30-systemd-modules-load.hook', 'Loading new kernel modules', [], True),
                    (name, step, ["==> ERROR: module not found: 'broken_driver'",
                                  '(3/3) Rebuilding certificate stores...'], True),
                    ('80-ca-certificates.hook', 'Rebuilding certificate stores', [], False),
                ])
                report = upgrade.hook_failures(raw, log)
                text = report.warning
                self.assertTrue(report.fatal)
                self.assertIn(step, text)
                self.assertIn("module not found: 'broken_driver'", text)
                self.assertNotIn('Перезагрузи', text)
                with (patch.object(actions, 'sh', return_value=Done(0, raw)),
                      patch.object(upgrade, 'hook_log_end', return_value=log)):
                    result = actions._pacman('-Syyu')
                self.assertFalse(result.ok)
                self.assertIn('Образ загрузки не собрался', result.out)
                self.assertNotIn('Вернул', result.out)
        self.snap.revert.reset_mock()
        with (patch.object(actions, 'sh', side_effect=[Done(0, ''), Done(0, raw)]),
              patch.object(upgrade, 'hook_log_end', return_value=log)):
            done = self.apply()
        self.assertFalse(done.ok)
        self.assertIn('Образ загрузки не собрался', done.text)
        self.assertIn('Вернул файлы как были', done.text)
        self.assertNotIn('Перезагрузи', done.text)
        self.assertEqual(journal.get(done.id)['status'], 'reverted')
        self.snap.revert.assert_called_once_with(10, 11)

    def test_other_hook_failure_does_not_revert_or_reboot(self):
        from tropo import actions, journal, upgrade
        from tropo.base import Done

        raw, log = self._hook_fixture([
            ('80-ca-certificates.hook', 'Rebuilding certificate stores', [], True),
            ('90-fontconfig.hook', 'Updating font cache', [], False),
        ])
        with (patch.object(actions, 'sh', side_effect=[Done(0, ''), Done(0, raw)]),
              patch.object(upgrade, 'hook_log_end', return_value=log)):
            done = self.apply()
        self.assertTrue(done.ok)
        self.assertIn('Rebuilding certificate stores', done.text)
        self.assertIn('Проверь, всё ли работает', done.text)
        self.assertNotIn('Перезагрузи', done.text)
        self.assertEqual(journal.get(done.id)['status'], 'done')
        self.snap.revert.assert_not_called()

    def test_dkms_failure_says_module_and_no_reboot(self):
        from tropo import upgrade

        raw, log = self._hook_fixture([
            ('30-systemd-modules-load.hook', 'Loading new kernel modules', [], True),
            ('70-dkms-install.hook', 'Install DKMS modules',
             ['==> dkms install --no-depmod nvidia/580.95.05 -k 6.17.7-arch1-1',
              'Error! Bad return status for module build on kernel: 6.17.7-arch1-1',
              'Consult /var/lib/dkms/nvidia/580.95.05/build/make.log'], True),
        ])
        report = upgrade.hook_failures(raw, log)
        text = report.warning
        self.assertFalse(report.fatal)
        self.assertIn('nvidia', text)
        self.assertIn('6.17.7-arch1-1', text)
        self.assertIn('tropo undo', text)
        self.assertIn('Не перезагружай', text)
        self.assertNotIn('Перезагрузи компьютер', text)
        self.assertFalse(report.reboot_safe)
        # Даже если старые модули ядра исчезли, итоговый отчёт engine не предлагает перезагрузку.
        from tropo import actions
        from tropo.base import Done

        with (patch.object(actions, 'sh', side_effect=[Done(0, ''), Done(0, raw)]),
              patch.object(upgrade, 'hook_log_end', return_value=log),
              patch.object(upgrade, 'modules', side_effect=[True, False])):
            done = self.apply()
        self.assertTrue(done.ok)
        self.assertIn('Ядро обновилось', done.text)
        self.assertIn('Не перезагружай компьютер', done.text)
        self.assertNotIn('Перезагрузи компьютер', done.text)
        self.snap.revert.assert_not_called()

    def test_dkms_headers_from_pkgbase(self):
        from tropo import upgrade

        kernel = '7.3.11-zen1-1-zen'
        pkgbase = self.root / kernel / 'pkgbase'
        pkgbase.parent.mkdir()
        line = f'==> ERROR: Missing {kernel} kernel headers for module foo/1.'
        raw, log = self._hook_fixture([('70-dkms-install.hook', 'Install DKMS modules', [line, line], False)])
        for name in (None, 'custom', 'linux; bad', 'linux', 'linux-zen', 'linux-lts', 'linux-hardened'):
            with self.subTest(name=name):
                if name:
                    pkgbase.write_text(name + '\n')
                report = upgrade.hook_failures(raw, log)
                self.assertFalse(report.fatal)
                self.assertFalse(report.reboot_safe)
                text = report.warning
                self.assertEqual(text.count(f'Драйвер foo/1 не готов для ядра {kernel}: нет заголовков.'), 1)
                self.assertNotIn('Missing', text)
                self.assertNotIn('==>', text)
                self.assertIn('Не перезагружай компьютер', text)
                if name in (None, 'custom', 'linux; bad'):
                    self.assertIn('поставь заголовки для этого ядра', text)
                    self.assertNotIn('-headers', text)
                else:
                    self.assertEqual(text.count(f'sudo pacman -S {name}-headers'), 1)
                    self.assertNotIn('tropo undo', text)

    def test_arch_dkms_zero_exit_and_status(self):
        from tropo import actions, journal, upgrade
        from tropo.base import Done

        kern = '7.3.11-arch1-2'
        install = f'==> dkms install --no-depmod tropo-fixture/1.0 -k {kern}'
        broken = f"==> WARNING: `dkms install --no-depmod tropo-fixture/1.0 -k {kern}' exited 10"
        missing = f'==> ERROR: Missing {kern} kernel headers for module tropo-fixture/1.0.'
        depends = f'==> ERROR: Missing dependencies to install module tropo-fixture/1.0 for kernel {kern}.'
        status = f'tropo-fixture/1.0, {kern}, x86_64: '
        for child, actual, safe in (
            ([install, f'Error! Bad return status for module build on kernel: {kern}', broken], Done(0, ''), False),
            ([missing], Done(0, ''), False), ([depends], Done(0, ''), False),
            ([install], Done(0, status + 'built'), False),
            ([install], Done(0, status.replace(kern, '7.3.6-arch1-1') + 'installed'), False),
            ([install], Done(0, status.replace('1.0', '1.1') + 'installed'), False),
            ([install], Done(0, status.replace('x86_64', 'aarch64') + 'installed'), False),
            ([install], Done(0, status + 'installed (WARNING! Diff between built and installed module!)'), False),
            ([install], Done(124, ''), False), ([install], Done(0, status + 'installed'), True),
        ):
            with self.subTest(child=child, actual=actual):
                raw, log = self._hook_fixture([
                    ('70-dkms-install.hook', 'Install DKMS modules', child, False),
                ])
                self.pac.return_value = actual
                self.pac.reset_mock()
                result = upgrade.hook_failures(raw, log, verify_dkms=True)
                self.pac.assert_called_once_with('dkms', 'status', timeout=30, errors=False)
                self.assertEqual(result.reboot_safe, safe)
                self.assertFalse(result.fatal)
                if safe:
                    self.assertEqual(result, upgrade.HookReport(False))
                else:
                    reason = ('нет заголовков' if missing in child else 'нет зависимости' if depends in child
                              else 'не собрался' if broken in child else 'установка не подтвердилась')
                    command = 'dkms status' if missing in child else 'sudo tropo undo'
                    self.assertEqual(result.warning.count(reason), 1)
                    self.assertNotRegex(result.warning, r'==>|WARNING|Missing|Error!|[\x60]')
                    for part in ('tropo-fixture/1.0', kern, 'Не перезагружай компьютер', command):
                        self.assertIn(part, result.warning)
        # Архивный DKMS сообщает о сбое, хотя pacman и настоящий hook вернули 0.
        raw, log = self._hook_fixture([
            ('70-dkms-install.hook', 'Install DKMS modules', [install, broken], False),
        ])
        self.pac.return_value = Done(0, '')
        with (patch.object(actions, 'sh', side_effect=[Done(0, ''), Done(0, raw)]),
              patch.object(upgrade, 'hook_log_end', return_value=log),
              patch.object(upgrade, 'modules', side_effect=[True, False])):
            done = self.apply()
        self.assertTrue(done.ok)
        self.assertEqual(journal.get(done.id)['status'], 'done')
        self.assertIn('Не перезагружай компьютер', done.text)
        self.assertIn('tropo undo', done.text)
        self.assertNotIn('Перезагрузи компьютер', done.text)
        self.snap.revert.assert_not_called()

    def test_dkms_status_checks_all_attempted_pairs_not_fake_hook(self):
        from tropo import upgrade
        from tropo.base import Done

        kern = '7.3.11-arch1-2'
        raw, log = self._hook_fixture([
            ('69-other.hook', 'Not DKMS', [f"==> WARNING: `dkms install --no-depmod fake/1 -k {kern}' exited 10"], False),
            ('70-dkms-install.hook', 'Install DKMS modules',
             [f'==> dkms install --no-depmod good/1 -k {kern}', f'==> dkms install --no-depmod bad/1 -k {kern}'], False),
        ])
        self.pac.return_value = Done(0, f'good/1, {kern}, x86_64: installed')
        result = upgrade.hook_failures(raw, log, verify_dkms=True)
        self.assertFalse(result.reboot_safe)
        self.assertIn('bad/1', result.warning)
        self.assertNotIn('good/1', result.warning)
        self.assertNotIn('fake/1', result.warning)
        # Хвосты из dkms.in 3.5.2: первый у исправного модуля поверх штатного, второй значит, что стоит не то, что собрано.
        for tail, safe in ((' (Original modules exist)', True), (' (Differences between built and installed modules)', False)):
            self.pac.return_value = Done(0, '\n'.join(f'{m}/1, {kern}, x86_64: installed{tail}' for m in ('good', 'bad')))
            self.assertEqual(upgrade.hook_failures(raw, log, verify_dkms=True).reboot_safe, safe, tail)
        self.pac.reset_mock()
        raw, log = self._hook_fixture([('70-dkms-install.hook', 'Install DKMS modules', [], False)])
        self.assertEqual(upgrade.hook_failures(raw, log, verify_dkms=True), upgrade.HookReport(False))
        self.pac.assert_not_called()  # например BUILD_EXCLUSIVE_KERNEL исключил все модули

    def test_progress_carriage_returns_do_not_force_rollback(self):
        from tropo import upgrade

        # libalpm пишет одну строку с CR; subprocess.run(..., encoding=...) превращает CR в LF.
        raw, log = self._hook_fixture([
            ('69-progress.hook', 'Progress', ['\r50%\r100%'], False),
            ('80-ca-certificates.hook', 'Rebuilding certificate stores', [], True),
        ])
        raw = raw.replace('\r', '\n')
        report = upgrade.hook_failures(raw, log)
        self.assertFalse(report.fatal)
        self.assertIn('Rebuilding certificate stores', report.warning)
        self.assertNotIn('Не удалось сверить', report.warning)
        # CR не превращает вывод ребёнка в поддельную ошибку pacman.
        raw, log = self._hook_fixture([
            ('69-progress.hook', 'Progress',
             ['\r(2/2) Updating linux initcpios...\rerror: command failed to execute correctly'], False),
            ('90-mkinitcpio-install.hook', 'Updating linux initcpios', [], False),
        ])
        self.assertEqual(upgrade.hook_failures(raw.replace('\r', '\n'), log), upgrade.HookReport(False))

    def test_real_arch_dkms_3_5_2_and_progress(self):
        # Exact outputs and appended logs from the four genuine Arch pacman transactions,
        # https://github.com/drewpratt219/tropoklad-os/actions/runs/52257583791/job/161603335435
        # The real package's DKMS hook returns zero even after the compiler fails.
        from tropo import upgrade
        from tropo.base import Done

        trials = (
            ('build-fails', (
                'loading packages...\n'
                'resolving dependencies...\n'
                'looking for conflicting packages...\n'
                '\n'
                'Package (1)         New Version  Net Change\n'
                '\n'
                'tropo-fixture-dkms  1-1            0.00 MiB\n'
                '\n'
                'Total Installed Size:  0.00 MiB\n'
                '\n'
                ':: Proceed with installation? [Y/n] \n'
                'checking keyring...\n'
                'checking package integrity...\n'
                'loading package files...\n'
                'checking for file conflicts...\n'
                ':: Processing package changes...\n'
                'installing tropo-fixture-dkms...\n'
                ':: Running post-transaction hooks...\n'
                '(1/3) Arming ConditionNeedsUpdate...\n'
                '(2/3) Install DKMS modules\n'
                '==> dkms install --no-depmod tropo-fixture/1.0 -k 7.3.11-arch1-2\n'
                'Deprecated feature: CLEAN (/usr/src/tropo-fixture-1.0/dkms.conf)\n'
                '\n'
                'Error! Bad return status for module build on kernel: 7.3.11-arch1-2 (x86_64)\n'
                'Consult /var/lib/dkms/tropo-fixture/1.0/build/make.log for more information.\n'
                "==> WARNING: `dkms install --no-depmod tropo-fixture/1.0 -k 7.3.11-arch1-2' exited 10\n"
                '(3/3) Updating linux initcpios...\n'
                "==> Building image from preset: /etc/mkinitcpio.d/linux.preset: 'default'\n"
                "==> Using default configuration file: '/etc/mkinitcpio.conf'\n"
                '  -> -k /boot/vmlinuz-linux -g /boot/initramfs-linux.img\n'
                "==> Starting build: '7.3.11-arch1-2'\n"
                '  -> Running build hook: [base]\n'
                '  -> Running build hook: [systemd]\n'
                '  -> Running build hook: [autodetect]\n'
                '==> WARNING: cannot detect type of overlayfs root filesystem\n'
                '  -> Running build hook: [microcode]\n'
                '  -> Running build hook: [modconf]\n'
                '  -> Running build hook: [kms]\n'
                '  -> Running build hook: [keyboard]\n'
                '  -> Running build hook: [sd-vconsole]\n'
                '==> WARNING: sd-vconsole: "/etc/vconsole.conf" not found, will use default values\n'
                '  -> Running build hook: [block]\n'
                '  -> Running build hook: [filesystems]\n'
                '  -> Running build hook: [fsck]\n'
                '==> Generating module dependencies\n'
                "==> Creating zstd-compressed initcpio image: '/boot/initramfs-linux.img'\n"
                '  -> Early uncompressed CPIO image generation successful\n'
                '==> Initcpio image generation successful\n'
            ), (
                "[2026-12-28T08:33:39+0000] [PACMAN] Running 'pacman -U --noconfirm --noprogressbar /tmp/"
                "tropo-fixture-dkms-1-1-any.pkg.tar'\n"
                '[2026-12-28T08:33:39+0000] [ALPM] transaction started\n'
                '[2026-12-28T08:33:39+0000] [ALPM] installed tropo-fixture-dkms (1-1)\n'
                '[2026-12-28T08:33:39+0000] [ALPM] transaction completed\n'
                "[2026-12-28T08:33:39+0000] [ALPM] running '35-systemd-update.hook'...\n"
                "[2026-12-28T08:33:39+0000] [ALPM] running '70-dkms-install.hook'...\n"
                '[2026-12-28T08:33:39+0000] [ALPM-SCRIPTLET] ==> dkms install --no-depmod tropo-fixture/1'
                '.0 -k 7.3.11-arch1-2\n'
                '[2026-12-28T08:33:39+0000] [ALPM-SCRIPTLET] Deprecated feature: CLEAN (/usr/src/tropo-fi'
                'xture-1.0/dkms.conf)\n'
                '[2026-12-28T08:33:40+0000] [ALPM-SCRIPTLET] \n'
                '[2026-12-28T08:33:40+0000] [ALPM-SCRIPTLET] Error! Bad return status for module build on'
                ' kernel: 7.3.11-arch1-2 (x86_64)\n'
                '[2026-12-28T08:33:40+0000] [ALPM-SCRIPTLET] Consult /var/lib/dkms/tropo-fixture/1.0/buil'
                'd/make.log for more information.\n'
                '[2026-12-28T08:33:40+0000] [ALPM-SCRIPTLET] ==> WARNING: `dkms install --no-depmod tropo'
                "-fixture/1.0 -k 7.3.11-arch1-2' exited 10\n"
                "[2026-12-28T08:33:40+0000] [ALPM] running '90-mkinitcpio-install.hook'...\n"
                '[2026-12-28T08:33:40+0000] [ALPM-SCRIPTLET] ==> Building image from preset: /etc/mkinitc'
                "pio.d/linux.preset: 'default'\n"
                "[2026-12-28T08:33:40+0000] [ALPM-SCRIPTLET] ==> Using default configuration file: '/etc/"
                "mkinitcpio.conf'\n"
                '[2026-12-28T08:33:40+0000] [ALPM-SCRIPTLET]   -> -k /boot/vmlinuz-linux -g /boot/initram'
                'fs-linux.img\n'
                "[2026-12-28T08:33:40+0000] [ALPM-SCRIPTLET] ==> Starting build: '7.3.11-arch1-2'\n"
                '[2026-12-28T08:33:40+0000] [ALPM-SCRIPTLET]   -> Running build hook: [base]\n'
                '[2026-12-28T08:33:41+0000] [ALPM-SCRIPTLET]   -> Running build hook: [systemd]\n'
                '[2026-12-28T08:33:42+0000] [ALPM-SCRIPTLET]   -> Running build hook: [autodetect]\n'
                '[2026-12-28T08:33:42+0000] [ALPM-SCRIPTLET] ==> WARNING: cannot detect type of overlayfs'
                ' root filesystem\n'
                '[2026-12-28T08:33:42+0000] [ALPM-SCRIPTLET]   -> Running build hook: [microcode]\n'
                '[2026-12-28T08:33:42+0000] [ALPM-SCRIPTLET]   -> Running build hook: [modconf]\n'
                '[2026-12-28T08:33:42+0000] [ALPM-SCRIPTLET]   -> Running build hook: [kms]\n'
                '[2026-12-28T08:33:44+0000] [ALPM-SCRIPTLET]   -> Running build hook: [keyboard]\n'
                '[2026-12-28T08:33:44+0000] [ALPM-SCRIPTLET]   -> Running build hook: [sd-vconsole]\n'
                '[2026-12-28T08:33:44+0000] [ALPM-SCRIPTLET] ==> WARNING: sd-vconsole: "/etc/vconsole.con'
                'f" not found, will use default values\n'
                '[2026-12-28T08:33:44+0000] [ALPM-SCRIPTLET]   -> Running build hook: [block]\n'
                '[2026-12-28T08:33:45+0000] [ALPM-SCRIPTLET]   -> Running build hook: [filesystems]\n'
                '[2026-12-28T08:33:46+0000] [ALPM-SCRIPTLET]   -> Running build hook: [fsck]\n'
                '[2026-12-28T08:33:46+0000] [ALPM-SCRIPTLET] ==> Generating module dependencies\n'
                '[2026-12-28T08:33:46+0000] [ALPM-SCRIPTLET] ==> Creating zstd-compressed initcpio image:'
                " '/boot/initramfs-linux.img'\n"
                '[2026-12-28T08:33:47+0000] [ALPM-SCRIPTLET]   -> Early uncompressed CPIO image generatio'
                'n successful\n'
                '[2026-12-28T08:33:47+0000] [ALPM-SCRIPTLET] ==> Initcpio image generation successful\n'
            ), 'tropo-fixture/1.0: added\n', False),
            ('headers-missing', (
                'warning: linux-7.3.11.arch1-2 is up to date -- reinstalling\n'
                'resolving dependencies...\n'
                'looking for conflicting packages...\n'
                '\n'
                'Package (1)  Old Version     New Version     Net Change\n'
                '\n'
                'core/linux   7.3.11.arch1-2  7.3.11.arch1-2    0.00 MiB\n'
                '\n'
                'Total Installed Size:  151.80 MiB\n'
                'Net Upgrade Size:        0.00 MiB\n'
                '\n'
                ':: Proceed with installation? [Y/n] \n'
                'checking keyring...\n'
                'checking package integrity...\n'
                'loading package files...\n'
                'checking for file conflicts...\n'
                ':: Running pre-transaction hooks...\n'
                '(1/1) Remove upgraded DKMS modules\n'
                ':: Processing package changes...\n'
                'reinstalling linux...\n'
                ':: Running post-transaction hooks...\n'
                '(1/4) Arming ConditionNeedsUpdate...\n'
                '(2/4) Updating module dependencies...\n'
                '(3/4) Install DKMS modules\n'
                '==> ERROR: Missing 7.3.11-arch1-2 kernel headers for module tropo-fixture/1.0.\n'
                '(4/4) Updating linux initcpios...\n'
                "==> Building image from preset: /etc/mkinitcpio.d/linux.preset: 'default'\n"
                "==> Using default configuration file: '/etc/mkinitcpio.conf'\n"
                '  -> -k /boot/vmlinuz-linux -g /boot/initramfs-linux.img\n'
                "==> Starting build: '7.3.11-arch1-2'\n"
                '  -> Running build hook: [base]\n'
                '  -> Running build hook: [systemd]\n'
                '  -> Running build hook: [autodetect]\n'
                '==> WARNING: cannot detect type of overlayfs root filesystem\n'
                '  -> Running build hook: [microcode]\n'
                '  -> Running build hook: [modconf]\n'
                '  -> Running build hook: [kms]\n'
                '  -> Running build hook: [keyboard]\n'
                '  -> Running build hook: [sd-vconsole]\n'
                '==> WARNING: sd-vconsole: "/etc/vconsole.conf" not found, will use default values\n'
                '  -> Running build hook: [block]\n'
                '  -> Running build hook: [filesystems]\n'
                '  -> Running build hook: [fsck]\n'
                '==> Generating module dependencies\n'
                "==> Creating zstd-compressed initcpio image: '/boot/initramfs-linux.img'\n"
                '  -> Early uncompressed CPIO image generation successful\n'
                '==> Initcpio image generation successful\n'
            ), (
                "[2026-12-28T08:33:50+0000] [PACMAN] Running 'pacman -S --noconfirm --noprogressbar linux"
                "'\n"
                "[2026-12-28T08:33:50+0000] [ALPM] running '70-dkms-upgrade.hook'...\n"
                '[2026-12-28T08:33:50+0000] [ALPM] transaction started\n'
                '[2026-12-28T08:33:52+0000] [ALPM] reinstalled linux (7.3.11.arch1-2)\n'
                '[2026-12-28T08:33:52+0000] [ALPM] transaction completed\n'
                "[2026-12-28T08:33:53+0000] [ALPM] running '35-systemd-update.hook'...\n"
                "[2026-12-28T08:33:53+0000] [ALPM] running '60-depmod.hook'...\n"
                "[2026-12-28T08:33:54+0000] [ALPM] running '70-dkms-install.hook'...\n"
                '[2026-12-28T08:33:54+0000] [ALPM-SCRIPTLET] ==> ERROR: Missing 7.3.11-arch1-2 kernel hea'
                'ders for module tropo-fixture/1.0.\n'
                "[2026-12-28T08:33:54+0000] [ALPM] running '90-mkinitcpio-install.hook'...\n"
                '[2026-12-28T08:33:54+0000] [ALPM-SCRIPTLET] ==> Building image from preset: /etc/mkinitc'
                "pio.d/linux.preset: 'default'\n"
                "[2026-12-28T08:33:54+0000] [ALPM-SCRIPTLET] ==> Using default configuration file: '/etc/"
                "mkinitcpio.conf'\n"
                '[2026-12-28T08:33:54+0000] [ALPM-SCRIPTLET]   -> -k /boot/vmlinuz-linux -g /boot/initram'
                'fs-linux.img\n'
                "[2026-12-28T08:33:54+0000] [ALPM-SCRIPTLET] ==> Starting build: '7.3.11-arch1-2'\n"
                '[2026-12-28T08:33:54+0000] [ALPM-SCRIPTLET]   -> Running build hook: [base]\n'
                '[2026-12-28T08:33:55+0000] [ALPM-SCRIPTLET]   -> Running build hook: [systemd]\n'
                '[2026-12-28T08:33:56+0000] [ALPM-SCRIPTLET]   -> Running build hook: [autodetect]\n'
                '[2026-12-28T08:33:56+0000] [ALPM-SCRIPTLET] ==> WARNING: cannot detect type of overlayfs'
                ' root filesystem\n'
                '[2026-12-28T08:33:56+0000] [ALPM-SCRIPTLET]   -> Running build hook: [microcode]\n'
                '[2026-12-28T08:33:57+0000] [ALPM-SCRIPTLET]   -> Running build hook: [modconf]\n'
                '[2026-12-28T08:33:57+0000] [ALPM-SCRIPTLET]   -> Running build hook: [kms]\n'
                '[2026-12-28T08:33:58+0000] [ALPM-SCRIPTLET]   -> Running build hook: [keyboard]\n'
                '[2026-12-28T08:33:58+0000] [ALPM-SCRIPTLET]   -> Running build hook: [sd-vconsole]\n'
                '[2026-12-28T08:33:58+0000] [ALPM-SCRIPTLET] ==> WARNING: sd-vconsole: "/etc/vconsole.con'
                'f" not found, will use default values\n'
                '[2026-12-28T08:33:58+0000] [ALPM-SCRIPTLET]   -> Running build hook: [block]\n'
                '[2026-12-28T08:33:58+0000] [ALPM-SCRIPTLET]   -> Running build hook: [filesystems]\n'
                '[2026-12-28T08:33:59+0000] [ALPM-SCRIPTLET]   -> Running build hook: [fsck]\n'
                '[2026-12-28T08:34:00+0000] [ALPM-SCRIPTLET] ==> Generating module dependencies\n'
                '[2026-12-28T08:34:00+0000] [ALPM-SCRIPTLET] ==> Creating zstd-compressed initcpio image:'
                " '/boot/initramfs-linux.img'\n"
                '[2026-12-28T08:34:00+0000] [ALPM-SCRIPTLET]   -> Early uncompressed CPIO image generatio'
                'n successful\n'
                '[2026-12-28T08:34:00+0000] [ALPM-SCRIPTLET] ==> Initcpio image generation successful\n'
            ), 'tropo-fixture/1.0: added\n', False),
            ('build-good', (
                'loading packages...\n'
                'resolving dependencies...\n'
                'looking for conflicting packages...\n'
                '\n'
                'Package (1)         New Version  Net Change\n'
                '\n'
                'tropo-fixture-dkms  2-1            0.00 MiB\n'
                '\n'
                'Total Installed Size:  0.00 MiB\n'
                '\n'
                ':: Proceed with installation? [Y/n] \n'
                'checking keyring...\n'
                'checking package integrity...\n'
                'loading package files...\n'
                'checking for file conflicts...\n'
                ':: Processing package changes...\n'
                'installing tropo-fixture-dkms...\n'
                ':: Running post-transaction hooks...\n'
                '(1/3) Arming ConditionNeedsUpdate...\n'
                '(2/3) Install DKMS modules\n'
                '==> dkms install --no-depmod tropo-fixture/1.0 -k 7.3.11-arch1-2\n'
                'Deprecated feature: CLEAN (/usr/src/tropo-fixture-1.0/dkms.conf)\n'
                '==> depmod 7.3.11-arch1-2\n'
                '(3/3) Updating linux initcpios...\n'
                "==> Building image from preset: /etc/mkinitcpio.d/linux.preset: 'default'\n"
                "==> Using default configuration file: '/etc/mkinitcpio.conf'\n"
                '  -> -k /boot/vmlinuz-linux -g /boot/initramfs-linux.img\n'
                "==> Starting build: '7.3.11-arch1-2'\n"
                '  -> Running build hook: [base]\n'
                '  -> Running build hook: [systemd]\n'
                '  -> Running build hook: [autodetect]\n'
                '==> WARNING: cannot detect type of overlayfs root filesystem\n'
                '  -> Running build hook: [microcode]\n'
                '  -> Running build hook: [modconf]\n'
                '  -> Running build hook: [kms]\n'
                '  -> Running build hook: [keyboard]\n'
                '  -> Running build hook: [sd-vconsole]\n'
                '==> WARNING: sd-vconsole: "/etc/vconsole.conf" not found, will use default values\n'
                '  -> Running build hook: [block]\n'
                '  -> Running build hook: [filesystems]\n'
                '  -> Running build hook: [fsck]\n'
                '==> Generating module dependencies\n'
                "==> Creating zstd-compressed initcpio image: '/boot/initramfs-linux.img'\n"
                '  -> Early uncompressed CPIO image generation successful\n'
                '==> Initcpio image generation successful\n'
            ), (
                "[2026-12-28T08:34:13+0000] [PACMAN] Running 'pacman -U --noconfirm --noprogressbar /tmp/"
                "tropo-fixture-dkms-2-1-any.pkg.tar'\n"
                '[2026-12-28T08:34:13+0000] [ALPM] transaction started\n'
                '[2026-12-28T08:34:13+0000] [ALPM] installed tropo-fixture-dkms (2-1)\n'
                '[2026-12-28T08:34:13+0000] [ALPM] transaction completed\n'
                "[2026-12-28T08:34:13+0000] [ALPM] running '35-systemd-update.hook'...\n"
                "[2026-12-28T08:34:13+0000] [ALPM] running '70-dkms-install.hook'...\n"
                '[2026-12-28T08:34:13+0000] [ALPM-SCRIPTLET] ==> dkms install --no-depmod tropo-fixture/1'
                '.0 -k 7.3.11-arch1-2\n'
                '[2026-12-28T08:34:13+0000] [ALPM-SCRIPTLET] Deprecated feature: CLEAN (/usr/src/tropo-fi'
                'xture-1.0/dkms.conf)\n'
                '[2026-12-28T08:34:16+0000] [ALPM-SCRIPTLET] ==> depmod 7.3.11-arch1-2\n'
                "[2026-12-28T08:34:17+0000] [ALPM] running '90-mkinitcpio-install.hook'...\n"
                '[2026-12-28T08:34:17+0000] [ALPM-SCRIPTLET] ==> Building image from preset: /etc/mkinitc'
                "pio.d/linux.preset: 'default'\n"
                "[2026-12-28T08:34:17+0000] [ALPM-SCRIPTLET] ==> Using default configuration file: '/etc/"
                "mkinitcpio.conf'\n"
                '[2026-12-28T08:34:17+0000] [ALPM-SCRIPTLET]   -> -k /boot/vmlinuz-linux -g /boot/initram'
                'fs-linux.img\n'
                "[2026-12-28T08:34:17+0000] [ALPM-SCRIPTLET] ==> Starting build: '7.3.11-arch1-2'\n"
                '[2026-12-28T08:34:17+0000] [ALPM-SCRIPTLET]   -> Running build hook: [base]\n'
                '[2026-12-28T08:34:17+0000] [ALPM-SCRIPTLET]   -> Running build hook: [systemd]\n'
                '[2026-12-28T08:34:19+0000] [ALPM-SCRIPTLET]   -> Running build hook: [autodetect]\n'
                '[2026-12-28T08:34:19+0000] [ALPM-SCRIPTLET] ==> WARNING: cannot detect type of overlayfs'
                ' root filesystem\n'
                '[2026-12-28T08:34:19+0000] [ALPM-SCRIPTLET]   -> Running build hook: [microcode]\n'
                '[2026-12-28T08:34:19+0000] [ALPM-SCRIPTLET]   -> Running build hook: [modconf]\n'
                '[2026-12-28T08:34:19+0000] [ALPM-SCRIPTLET]   -> Running build hook: [kms]\n'
                '[2026-12-28T08:34:20+0000] [ALPM-SCRIPTLET]   -> Running build hook: [keyboard]\n'
                '[2026-12-28T08:34:20+0000] [ALPM-SCRIPTLET]   -> Running build hook: [sd-vconsole]\n'
                '[2026-12-28T08:34:20+0000] [ALPM-SCRIPTLET] ==> WARNING: sd-vconsole: "/etc/vconsole.con'
                'f" not found, will use default values\n'
                '[2026-12-28T08:34:21+0000] [ALPM-SCRIPTLET]   -> Running build hook: [block]\n'
                '[2026-12-28T08:34:22+0000] [ALPM-SCRIPTLET]   -> Running build hook: [filesystems]\n'
                '[2026-12-28T08:34:22+0000] [ALPM-SCRIPTLET]   -> Running build hook: [fsck]\n'
                '[2026-12-28T08:34:23+0000] [ALPM-SCRIPTLET] ==> Generating module dependencies\n'
                '[2026-12-28T08:34:23+0000] [ALPM-SCRIPTLET] ==> Creating zstd-compressed initcpio image:'
                " '/boot/initramfs-linux.img'\n"
                '[2026-12-28T08:34:23+0000] [ALPM-SCRIPTLET]   -> Early uncompressed CPIO image generatio'
                'n successful\n'
                '[2026-12-28T08:34:24+0000] [ALPM-SCRIPTLET] ==> Initcpio image generation successful\n'
            ), 'tropo-fixture/1.0, 7.3.11-arch1-2, x86_64: installed\n', True),
            ('progress', (
                'loading packages...\n'
                'resolving dependencies...\n'
                'looking for conflicting packages...\n'
                '\n'
                'Package (1)             New Version  Net Change\n'
                '\n'
                'tropo-fixture-progress  1-1            0.00 MiB\n'
                '\n'
                'Total Installed Size:  0.00 MiB\n'
                '\n'
                ':: Proceed with installation? [Y/n] \n'
                'checking keyring...\n'
                'checking package integrity...\n'
                'loading package files...\n'
                'checking for file conflicts...\n'
                ':: Processing package changes...\n'
                'installing tropo-fixture-progress...\n'
                ':: Running post-transaction hooks...\n'
                '(1/3) Arming ConditionNeedsUpdate...\n'
                '(2/3) Progress probe\n'
                '\n'
                '50%\n'
                '100%\n'
                '(3/3) Ordinary probe fails\n'
                'error: command failed to execute correctly\n'
            ), (
                "[2026-12-28T08:34:24+0000] [PACMAN] Running 'pacman -U --noconfirm --noprogressbar /tmp/"
                "tropo-fixture-progress-1-1-any.pkg.tar'\n"
                '[2026-12-28T08:34:24+0000] [ALPM] transaction started\n'
                '[2026-12-28T08:34:24+0000] [ALPM] installed tropo-fixture-progress (1-1)\n'
                '[2026-12-28T08:34:24+0000] [ALPM] transaction completed\n'
                "[2026-12-28T08:34:24+0000] [ALPM] running '35-systemd-update.hook'...\n"
                "[2026-12-28T08:34:24+0000] [ALPM] running '91-tropo-progress.hook'...\n"
                '[2026-12-28T08:34:24+0000] [ALPM-SCRIPTLET] \r'
                '50%\r'
                '100%\n'
                "[2026-12-28T08:34:24+0000] [ALPM] running '92-tropo-fail.hook'...\n"
            ), 'tropo-fixture/1.0, 7.3.11-arch1-2, x86_64: installed\n', True),
        )
        for name, output, log, status, safe in trials:
            with self.subTest(name=name), patch.object(upgrade.os, 'uname', return_value=Mock(machine='x86_64')):
                self.pac.return_value = Done(0, status)
                result = upgrade.hook_failures(output, log, verify_dkms=True)
                self.assertFalse(result.fatal)
                self.assertEqual(result.reboot_safe, safe)
                if not safe:
                    self.assertIn('tropo-fixture/1.0', result.warning)
                    self.assertIn('7.3.11-arch1-2', result.warning)
                    self.assertIn('Не перезагружай компьютер', result.warning)
                    command = 'dkms status' if name == 'headers-missing' else 'sudo tropo undo'
                    self.assertIn(command, result.warning)
                    self.assertNotRegex(result.warning, r'==>|WARNING|Missing|Error!|[\x60]')
                elif name == 'progress':
                    self.assertIn('Ordinary probe fails', result.warning)
                    self.assertNotIn('Не удалось сверить', result.warning)
                else:
                    self.assertEqual(result, upgrade.HookReport(False))

    def test_fake_header_and_error_in_child_are_data(self):
        from tropo import upgrade

        raw, log = self._hook_fixture([
            ('70-ordinary.hook', 'Some harmless hook',
             ['(2/2) Updating linux initcpios...', 'error: command failed to execute correctly'], False),
            ('90-mkinitcpio-install.hook', 'Updating linux initcpios', [], False),
        ])
        self.assertEqual(upgrade.hook_failures(raw, log), upgrade.HookReport(False))
        raw, log = self._hook_fixture([
            ('70-ordinary.hook', 'Some harmless hook', ['(2/2) Updating linux initcpios...'], True),
            ('90-mkinitcpio-install.hook', 'Updating linux initcpios', [], False),
        ])
        result = upgrade.hook_failures(raw, log)
        self.assertFalse(result.fatal)
        self.assertIn('Some harmless hook', result.warning)
        self.assertNotIn('Updating linux initcpios', result.warning)
        # Если журнал утрачен, нельзя выдавать ложный успех и предлагать перезагрузку.
        self.assertTrue(upgrade.hook_failures(raw, '').fatal)
        self.assertNotIn('Перезагрузи компьютер', upgrade.hook_failures(raw, '').warning)

    def test_unavailable_log_without_error_does_not_revert(self):
        from tropo import actions, journal, upgrade
        from tropo.base import Done

        raw, log = self._hook_fixture([('80-ca-certificates.hook', 'Rebuilding certificate stores', [], False)])
        for missing in ('', log.replace('80-ca-certificates.hook', 'other.hook').replace(
                '[ALPM] transaction completed', '[ALPM] transaction failed')):
            with self.subTest(log=missing):
                result = upgrade.hook_failures(raw, missing)
                self.assertFalse(result.fatal)
                self.assertIn('Не удалось сверить', result.warning)
        with (patch.object(actions, 'sh', side_effect=[Done(0, ''), Done(0, raw)]),
              patch.object(upgrade, 'hook_log_end', return_value='')):
            done = self.apply()
        self.assertTrue(done.ok)
        self.assertIn('Не удалось сверить', done.text)
        self.assertEqual(journal.get(done.id)['status'], 'done')
        self.snap.revert.assert_not_called()

    def test_unavailable_log_with_error_reverts(self):
        from tropo import actions, journal, upgrade
        from tropo.base import Done

        raw, _ = self._hook_fixture([('80-ca-certificates.hook', 'Rebuilding certificate stores', [], True)])
        with (patch.object(actions, 'sh', side_effect=[Done(0, ''), Done(0, raw)]),
              patch.object(upgrade, 'hook_log_end', return_value='')):
            done = self.apply()
        self.assertFalse(done.ok)
        self.assertIn('Не удалось определить', done.text)
        self.assertEqual(journal.get(done.id)['status'], 'reverted')
        self.snap.revert.assert_called_once_with(10, 11)

    def test_real_pacman_hook_output(self):
        # Не сочинённый вывод: https://github.com/drewpratt219/tropoklad-os/actions/runs/52228698144/job/161511265909
        # Rootless Arch container, настоящий pacman -U, оба кода 0. Dummy package запускает
        # настоящий mkinitcpio с отсутствующим модулем, DKMS без исходников и безобидный hook-имитатор.
        from tropo import actions, journal, upgrade
        from tropo.base import Done

        boot_out = (
            ':: Running post-transaction hooks...\n'
            '(1/4) Arming ConditionNeedsUpdate...\n'
            '(2/4) Updating linux initcpios...\n'
            "==> Starting build: '7.3.11-arch1-2'\n"
            '  -> Running build hook: [base]\n'
            "==> ERROR: module not found: 'tropo_fixture_missing_module'\n"
            '==> WARNING: No modules were added to the image. This is probably not what you want.\n'
            "==> Creating zstd-compressed initcpio image: '/tmp/tropo-probe.img'\n"
            '==> WARNING: errors were encountered during the build. The image may not be complete.\n'
            '(3/4) Rebuilding certificate stores...\n'
            'error: command failed to execute correctly\n'
            '(3/4) Harmless hook prints similar text...\n'
            '(3/4) Updating linux initcpios...\n'
            'error: command failed to execute correctly\n'
            '(4/4) Ordinary hook fails...\n'
            'error: command failed to execute correctly\n'
        )
        boot_log = (
            "[2026-12-28T05:04:36+0000] [PACMAN] Running 'pacman -U --noconfirm --noprogressbar /t"
            "mp/tropo-probe-boot-1-1-any.pkg.tar'\n"
            '[2026-12-28T05:04:36+0000] [ALPM] transaction started\n'
            '[2026-12-28T05:04:36+0000] [ALPM] installed tropo-probe-boot (1-1)\n'
            '[2026-12-28T05:04:37+0000] [ALPM] transaction completed\n'
            "[2026-12-28T05:04:37+0000] [ALPM] running '35-systemd-update.hook'...\n"
            "[2026-12-28T05:04:37+0000] [ALPM] running '91-tropo-probe-mk.hook'...\n"
            "[2026-12-28T05:04:37+0000] [ALPM-SCRIPTLET] ==> Starting build: '7.3.11-arch1-2'\n"
            '[2026-12-28T05:04:37+0000] [ALPM-SCRIPTLET]   -> Running build hook: [base]\n'
            "[2026-12-28T05:04:37+0000] [ALPM-SCRIPTLET] ==> ERROR: module not found: 'tropo_fixture_missing_module'\n"
            '[2026-12-28T05:04:37+0000] [ALPM-SCRIPTLET] ==> WARNING: No modules were added to the'
            ' image. This is probably not what you want.\n'
            "[2026-12-28T05:04:37+0000] [ALPM-SCRIPTLET] ==> Creating zstd-compressed initcpio image: '/tmp/tropo-probe.img'\n"
            '[2026-12-28T05:04:37+0000] [ALPM-SCRIPTLET] ==> WARNING: errors were encountered duri'
            'ng the build. The image may not be complete.\n'
            '[2026-12-28T05:04:37+0000] [ALPM-SCRIPTLET] (3/4) Rebuilding certificate stores...\n'
            "[2026-12-28T05:04:37+0000] [ALPM] running '92-tropo-probe-fake.hook'...\n"
            '[2026-12-28T05:04:37+0000] [ALPM-SCRIPTLET] (3/4) Updating linux initcpios...\n'
            '[2026-12-28T05:04:37+0000] [ALPM-SCRIPTLET] error: command failed to execute correctly\n'
            "[2026-12-28T05:04:37+0000] [ALPM] running '93-tropo-probe-ordinary.hook'...\n"
        )
        dkms_out = (
            ':: Running post-transaction hooks...\n'
            '(1/2) Arming ConditionNeedsUpdate...\n'
            '(2/2) Install DKMS modules...\n'
            '==> dkms install --no-depmod tropo-fixture/1.0 -k 7.3.11-arch1-2\n'
            '\n'
            'Error! Could not find module source directory.\n'
            'Directory: /usr/src/tropo-fixture-1.0 does not exist.\n'
            'error: command failed to execute correctly\n'
        )
        dkms_log = (
            "[2026-12-28T05:04:37+0000] [PACMAN] Running 'pacman -U --noconfirm --noprogressbar /t"
            "mp/tropo-probe-dkms-1-1-any.pkg.tar'\n"
            '[2026-12-28T05:04:37+0000] [ALPM] transaction started\n'
            '[2026-12-28T05:04:37+0000] [ALPM] installed tropo-probe-dkms (1-1)\n'
            '[2026-12-28T05:04:37+0000] [ALPM] transaction completed\n'
            "[2026-12-28T05:04:37+0000] [ALPM] running '35-systemd-update.hook'...\n"
            "[2026-12-28T05:04:37+0000] [ALPM] running '91-tropo-probe-dkms.hook'...\n"
            '[2026-12-28T05:04:37+0000] [ALPM-SCRIPTLET] ==> dkms install --no-depmod tropo-fixture/1.0 -k 7.3.11-arch1-2\n'
            '[2026-12-28T05:04:37+0000] [ALPM-SCRIPTLET] \n'
            '[2026-12-28T05:04:37+0000] [ALPM-SCRIPTLET] Error! Could not find module source directory.\n'
            '[2026-12-28T05:04:37+0000] [ALPM-SCRIPTLET] Directory: /usr/src/tropo-fixture-1.0 does not exist.\n'
        )

        boot = upgrade.hook_failures(boot_out, boot_log)
        self.assertTrue(boot.fatal)
        self.assertFalse(boot.reboot_safe)
        self.assertIn("module not found: 'tropo_fixture_missing_module'", boot.warning)
        self.assertIn('Тропо сам не правит загрузочные настройки', boot.warning)
        self.assertNotIn('write_config', boot.warning)
        self.assertIn('Ordinary hook fails', boot.warning)
        self.assertNotIn('Rebuilding certificate stores', boot.warning)
        self.assertNotIn('Harmless hook', boot.warning)
        self.assertNotIn('Перезагрузи компьютер', boot.warning)
        with (patch.object(actions, 'sh', side_effect=[Done(0, ''), Done(0, boot_out)]),
              patch.object(upgrade, 'hook_log_end', return_value=boot_log)):
            done = self.apply()
        self.assertFalse(done.ok)
        self.assertEqual(journal.get(done.id)['status'], 'reverted')
        self.snap.revert.assert_called_once_with(10, 11)
        self.assertIn('Вернул файлы как были', done.text)
        self.assertIn('tropo_fixture_missing_module', done.text)

        dkms = upgrade.hook_failures(dkms_out, dkms_log)
        self.assertFalse(dkms.fatal)
        self.assertFalse(dkms.reboot_safe)
        for word in ('tropo-fixture', '7.3.11-arch1-2', 'нет исходников',
                     'Не перезагружай компьютер', 'tropo undo'):
            self.assertIn(word, dkms.warning)
        self.snap.revert.reset_mock()
        with (patch.object(actions, 'sh', side_effect=[Done(0, ''), Done(0, dkms_out)]),
              patch.object(upgrade, 'hook_log_end', return_value=dkms_log),
              patch.object(upgrade, 'modules', side_effect=[True, False])):
            done = self.apply()
        self.assertTrue(done.ok)
        self.assertEqual(journal.get(done.id)['status'], 'done')
        self.assertNotIn('Перезагрузи компьютер', done.text)
        self.assertIn('tropo undo', done.text)
        self.snap.revert.assert_not_called()

    def test_log_cursor_ignores_old_entries_and_rotation(self):
        from tropo import upgrade
        from tropo.base import Done

        path = self.root / 'pacman.log'
        path.write_text('old\n')
        self.pac.return_value = Done(0, str(path) + '\n')
        start = upgrade.hook_log_start(('-Syyu', '--config', '/tmp/other.conf'))
        self.pac.assert_called_once_with('pacman-conf', '--config', '/tmp/other.conf', 'LogFile', errors=False)
        with path.open('a') as file:
            file.write('new\n')
        self.assertEqual(upgrade.hook_log_end(start), 'new\n')
        path.rename(self.root / 'old.log')
        path.write_text('rotated\n')
        self.assertEqual(upgrade.hook_log_end(start), '')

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
