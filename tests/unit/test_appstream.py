import gzip
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))


class AppStream(unittest.TestCase):
    def setUp(self):
        # Не при загрузке файла: соседние тесты сначала подставляют свои папки.
        from tropo import programs

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.catalog = Path(tmp.name)
        self.enterContext(patch.object(programs, 'CATALOG', self.catalog))
        self.repo = self.enterContext(patch.object(programs, 'sh'))
        self.repo.return_value.out = 'extra krita 6\nextra paint-tools 2\ncustom other 1'
        self.repo.return_value.ok = True
        self.add_app('org.kde.krita', 'krita')

    def add_app(self, ident, package):
        with gzip.open(self.catalog / f'{ident}.xml.gz', 'wt') as xml:
            xml.write(f'<components><component type="desktop-application"><id>{ident}</id>'
                      f'<pkgname>{package}</pkgname></component></components>')

    def check_window(self, expected, *args):
        script = ROOT / 'src/appstream.launcher'
        with patch.object(sys, 'argv', [str(script), *args]), patch.object(sys, 'path', sys.path.copy()):
            with patch('os.execl') as launch:
                runpy.run_path(str(script), run_name='__main__')
            window = '/usr/lib/tropo/window'
            launch.assert_called_once_with(window, window, 'main', '--appstream', expected)

    def test_exact_id(self):
        self.check_window('krita', 'appstream://org.kde.krita')
        self.add_app('net.example.Draw', 'paint-tools')
        self.check_window('paint-tools', 'appstream://net.example.draw')
        self.repo.assert_called_with('pacman', '-Sl', errors=False)
        self.repo.return_value.ok = False
        self.check_window('', 'appstream://org.kde.krita')

    def test_untrusted(self):
        url = 'appstream://org.kde.krita'
        for suffix in ('?a', '#a', '/path', '%20', '@host', ':80', ';id', ' a', '\n', '..abc', '.я', 'a' * 256):
            with self.subTest(suffix=suffix):
                self.check_window('', url + suffix)
        self.check_window('', url, 'extra')
        self.check_window('', 'https://org.kde.krita')
        self.check_window('', 'appstream://unknown.krita')
        self.add_app('org.test.bad', 'krita extra')
        self.check_window('', 'appstream://org.test.bad')
        self.repo.assert_not_called()
        self.add_app('org.test.other', 'other')
        self.check_window('', 'appstream://org.test.other')

    def test_registration(self):
        name = 'tropo-appstream.desktop'
        desktop = (ROOT / 'src/desktop' / name).read_text().splitlines()
        self.assertIn('Exec=/usr/lib/tropo/appstream %u', desktop)
        self.assertIn('MimeType=x-scheme-handler/appstream;', desktop)
        self.assertIn(f'x-scheme-handler/appstream={name};', (ROOT / 'src/look/mimeapps.list').read_text())
        self.assertNotIn('krunner_appstreamEnabled=false', (ROOT / 'src/look/krunnerrc').read_text())
