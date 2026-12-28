import subprocess
import tempfile
import unittest
from pathlib import Path


class InstallLocale(unittest.TestCase):
    def test_first_initramfs(self):
        script = (Path(__file__).resolve().parents[2] / 'install/tropo-install').read_text()
        self.assertEqual(script.count('$MNT/etc/locale.conf'), 1)
        start = script.index('mkdir -p $MNT/etc/mkinitcpio.conf.d')
        end = script.index('\n', script.index('\npacstrap ', start) + 1)
        with tempfile.TemporaryDirectory() as root:
            setup = 'MNT=$1\npacstrap() { cat "$MNT/etc/locale.conf" "$MNT/etc/vconsole.conf"; }\n'
            out = subprocess.check_output(['bash', '-ec', setup + script[start:end], 'test', root], text=True)
            self.assertIn('LANG=ru_RU.UTF-8', out.splitlines())
            self.assertIn('KEYMAP=ruwin_alt_sh-UTF-8', out.splitlines())
