import io
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

from report import build_rows, interpretation, observed_events
from strip_bootstrap import strip


class ReportTests(unittest.TestCase):
    def test_unknown_key(self):
        message, _ = interpretation("error: signature from X is unknown trust")
        self.assertIn("ключ", message.lower())

    def test_conflict_file(self):
        message, _ = interpretation("error: file exists in filesystem")
        self.assertIn("файл", message.lower())

    def test_replacement(self):
        message, _ = interpretation(":: Replace old with extra/new? [Y/n]")
        self.assertIn("нет", message)

    def test_events_dedup(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "update.log"
            p.write_text("regular line\nwarning: important\nwarning: important\n:: Replace old with new? [Y/n]\n")
            self.assertEqual(len(observed_events(p)), 2)

    def test_bootstrap_metadata_and_rootfs(self):
        source = io.BytesIO()
        with tarfile.open(fileobj=source, mode="w") as archive:
            for name, payload in (
                ("root.x86_64/etc/example", b"config\n"),
                ("pkglist.x86_64.txt", b"pacman\n"),
                ("version", b"2026.11.01\n"),
            ):
                entry = tarfile.TarInfo(name)
                entry.size = len(payload)
                archive.addfile(entry, io.BytesIO(payload))
        script = Path(__file__).with_name("strip_bootstrap.py")
        result = subprocess.run(
            [sys.executable, str(script)], input=source.getvalue(),
            check=True, capture_output=True,
        )
        with tarfile.open(fileobj=io.BytesIO(result.stdout)) as archive:
            self.assertEqual(archive.getnames(), ["etc/example"])
            self.assertEqual(archive.extractfile("etc/example").read(), b"config\n")

    def test_bootstrap_rejects_other_external_paths(self):
        for path in ("other", "../root.x86_64", "root.x86_64/../other"):
            with self.assertRaises(ValueError):
                strip(path)

    def test_container_warnings_and_systemd_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "update.log"
            p.write_text("Failed to connect to audit log, ignoring: Invalid argument\n"
                         ":: This is a systemd feature update. You may want to have a look at\n"
                         "Skipped: Current root is not booted.\n"
                         "error: command failed to execute correctly\n")
            self.assertEqual(len(observed_events(p)), 4)
            self.assertIn("контейнер", interpretation("Failed to connect to audit log, ignoring: Invalid argument")[1])
            self.assertIn("hook", interpretation("error: command failed to execute correctly")[1])

    def test_incomplete_is_not_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            rows = build_rows(Path(tmp))
            self.assertEqual(len(rows), 2)
            self.assertTrue(all("не завершена" in row[1] for row in rows))


if __name__ == "__main__":
    unittest.main()
