"""Однозначные имена действий; ни одна команда из ответа модели не выполняется."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))


class PulseAlias(unittest.TestCase):
    def setUp(self):
        from tropo import actions
        from tropo.base import Done, Refused
        self.actions, self.Done, self.Refused = actions, Done, Refused
        self.packages = Done(0, "pipewire-pulse\n")
        self.system_exists = False
        self.states = {}
        self.socket = "disabled"
        self.calls = []
        self.mock = patch.object(actions, "sh", side_effect=self.sh)
        self.mock.start()
        self.addCleanup(self.mock.stop)

    def sh(self, *cmd, **kwargs):
        self.calls.append(cmd)
        if cmd == ("pacman", "-Qq"):
            return self.packages
        if cmd == ("systemctl", "cat", "pulseaudio.service"):
            return self.Done(0, "") if self.system_exists else self.Done(1, "")
        if "show" in cmd:
            return self.states.get(("--user" in cmd, cmd[-1]), self.Done(1, "not-found\n"))
        if "is-enabled" in cmd and cmd[-1] == "pipewire-pulse.socket":
            self.assertIn("--user", cmd)
            return self.Done(1, self.socket)
        raise AssertionError(cmd)

    def check(self, unit="pulseaudio"):
        return self.actions.ALL["enable_unit"].check({"unit": unit})

    def test_exact_or_unambiguous_session_socket(self):
        self.assertEqual(self.check(), {"unit": "pipewire-pulse.socket"})
        self.assertEqual(self.check("pipewire-pulse.socket"), {"unit": "pipewire-pulse.socket"})
        self.assertEqual(len([c for c in self.calls if "show" in c]), 4)
        self.assertFalse(any("enable" in c for c in self.calls))

    def test_real_exact_system_unit_is_not_redirected(self):
        self.system_exists = True
        self.assertEqual(self.check(), {"unit": "pulseaudio.service"})
        self.assertEqual(self.check("pulseaudio.service"), {"unit": "pulseaudio.service"})

    def test_no_alias_for_explicit_other_unit(self):
        self.assertRaises(self.Refused, self.check, "pulseaudio.service")

    def test_conflicting_package_or_unavailable_database(self):
        for result in (self.Done(0, "pipewire-pulse\npulseaudio\n"),
                       self.Done(0, "pulseaudio\n"), self.Done(1, "pipewire-pulse\n")):
            with self.subTest(result=result):
                self.packages = result
                self.assertRaises(self.Refused, self.check)

    def test_alternative_service_or_unknown_session(self):
        for key in ((False, "pulseaudio.service"), (False, "pulseaudio.socket"),
                    (True, "pulseaudio.service"), (True, "pulseaudio.socket")):
            for state in (self.Done(0, "loaded"), self.Done(1, "masked"), self.Done(1, ""), self.Done(124, "not-found")):
                with self.subTest(key=key, state=state):
                    self.states = {key: state}
                    self.assertRaises(self.Refused, self.check)

    def test_target_must_pass_original_enable_check(self):
        self.socket = "not-found"
        self.assertRaises(self.Refused, self.check)


class RestoreScope(unittest.TestCase):
    def test_missing_unit_is_a_file_only_restore(self):
        from tropo import actions
        from tropo.base import Refused
        # Даже если путь похож на конфиг службы, без unit проверка не угадывает её имя.
        path = "/etc/cups/cupsd.conf"
        with patch.object(actions.snap, "find_file", return_value=(1, Path("/snapshot"))) as find:
            self.assertEqual(actions.check_restore({"path": path}), {"path": path})
            self.assertRaises(Refused, actions.check_restore, {"unit": "cups"})
        find.assert_called_once_with(path)

    def test_protected_path_not_relaxed(self):
        from tropo import actions
        from tropo.base import Refused
        with patch.object(actions.snap, "find_file") as find:
            self.assertRaises(Refused, actions.check_restore, {"path": "/etc/shadow"})
        find.assert_not_called()


class ActionDescriptions(unittest.TestCase):
    def test_relative_volume_is_not_an_absolute_level(self):
        from tropo import actions
        act = actions.ALL["run_command"]
        self.assertIn("10%+ increases by 10 percentage points", act.help)
        self.assertIn("10% sets the absolute level", act.help)
        self.assertFalse(act.auto)

    def test_restore_help_requires_unit_for_service_repair(self):
        from tropo import actions
        self.assertIn("BOTH the exact file path and its unit", actions.ALL["restore_file"].help)


if __name__ == "__main__":
    unittest.main()
