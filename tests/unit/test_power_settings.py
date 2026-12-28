import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from tropo import session
from tropo.base import Done, Refused


def row(what="handle-lid-switch:handle-power-key", uid=1000, pid=123, mode="block"):
    return {"uid": uid, "pid": pid, "mode": mode, "what": what, "who": "PowerDevil", "comm": "org_kde_powerdev"}


class PowerSession(unittest.TestCase):
    def setUp(self):
        self.sh = self.enterContext(patch.object(session, "sh"))
        self.env = self.enterContext(patch.dict(session.os.environ, {"PKEXEC_UID": "1000"}))
        self.proc = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(session, "PROC", self.proc))
        (self.proc / "123").mkdir()
        (self.proc / "123/exe").symlink_to(session.POWERDEVIL_EXE)
        self.enterContext(patch.object(session.pwd, "getpwuid", return_value=Mock(pw_name="alice")))

    def test_only_exact_low_level_token(self):
        self.sh.return_value = Done(0, json.dumps([row("sleep:handle-lid-switch-other"), row("shutdown:idle")]))
        self.assertIsNone(session.power_owner("lid"))
        self.sh.assert_called_once_with("systemd-inhibit", "--list", "--json=short", "--no-pager",
                                        timeout=10, errors=False, max_bytes=session.DIAGNOSTIC_LIMIT)

    def test_empty_json_and_empty_confirmed_list(self):
        self.sh.return_value = Done(0, "[]")
        self.assertIsNone(session.power_owner("power"))
        self.sh.side_effect = [Done(0, ""), Done(0, '{"type":"a(ssssuu)","data":[[]]}')]
        self.assertIsNone(session.power_owner("power"))

    def test_no_answer_not_no_holder(self):
        for replies in ([Done(1, "")], [Done(0, "") , Done(1, "")],
                        [Done(0, "PowerDevil")], [Done(0, "{}")], [Done(0, '[{"what":42}]')]):
            with self.subTest(replies=replies):
                self.sh.side_effect = replies
                with self.assertRaises(Refused):
                    session.power_owner("lid")

    def test_powerdevil_pid_and_active_session(self):
        sessions = [{"uid": 1000, "user": "alice", "session": "4", "seat": "seat0"}]
        props = "Active=yes\nRemote=no\nType=wayland\nUser=1000\nClass=user\nSeat=seat0"
        self.sh.side_effect = [Done(0, json.dumps([row()])), Done(0, json.dumps(sessions)), Done(0, props),
                               Done(0, "u 123"), Done(0, 's "Battery"')]
        self.assertEqual(session.power_owner("lid"), session.PowerOwner("alice", 1000, 123, "4"))
        for call in self.sh.call_args_list[-2:]:
            self.assertEqual(call.kwargs["env"], {"TROPO_PERSON": "alice"})
            self.assertEqual(call.args[0], str(session.LIB / "as-person"))

    def test_foreign_holder_ambiguity_and_wrong_uid(self):
        for rows in ([row(pid=124)], [row(), row(pid=124)], [row(uid=1001)], [row(mode="delay")]):
            with self.subTest(rows=rows):
                self.sh.side_effect = None
                self.sh.return_value = Done(0, json.dumps(rows))
                with self.assertRaises(Refused):
                    session.power_owner("power")

    def test_wrong_bus_pid_or_no_reply(self):
        sessions = [{"uid": 1000, "user": "alice", "session": "4", "seat": "seat0"}]
        props = "Active=yes\nRemote=no\nType=wayland\nUser=1000\nClass=user\nSeat=seat0"
        for reply in (Done(0, "u 124"), Done(1, "")):
            with self.subTest(reply=reply):
                self.sh.side_effect = [Done(0, json.dumps([row()])), Done(0, json.dumps(sessions)),
                                       Done(0, props), reply]
                with self.assertRaises(Refused):
                    session.power_owner("lid")

    def test_lid_runtime_and_external_monitor(self):
        owner = session.PowerOwner("alice", 1000, 123, "4")
        self.sh.side_effect = [Done(0, "i 1"), Done(0, "b false")]
        self.assertEqual(session.power_lid(owner), (1, False))
        self.sh.side_effect = [Done(0, "i 0"), Done(0, "b true")]
        self.assertEqual(session.power_lid(owner), (0, True))
        self.sh.side_effect = [Done(0, "maybe"), Done(0, "b true")]
        with self.assertRaises(Refused):
            session.power_lid(owner)


class PowerLook(unittest.TestCase):
    def setUp(self):
        from tropo import look

        self.look = look
        self.owner = session.PowerOwner("alice", 1000, 123, "4")
        self.get_owner = self.enterContext(patch.object(session, "power_owner", return_value=self.owner))
        self.runtime_lid = self.enterContext(patch.object(session, "power_lid", return_value=(0, True)))
        self.refresh = self.enterContext(patch.object(session, "power_refresh"))
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(look, "SAVED", self.home / "journal"))
        self.db = {("AC", "LidAction"): "1", ("LowBattery", "LidAction"): "2"}
        self.writes = []
        self.failure = None
        self.enterContext(patch.object(session, "as_power_person", side_effect=self.kconfig))

    def kconfig(self, owner, cmd, *args):
        self.assertEqual(owner, self.owner)
        if cmd == "qtpaths6":
            return Done(0, str(self.home) + "\n")
        path = args[args.index("--file") + 1]
        self.assertIn(path, ("powerdevilrc", str(self.home / "powerdevilrc")))
        profile = args[args.index("--group") + 1]
        key = args[args.index("--key") + 1]
        self.assertIn(key, ("LidAction", "PowerButtonAction"))
        if cmd == "kreadconfig6":
            missing = args[args.index("--default") + 1]
            return Done(0, self.db.get((profile, key), missing) + "\n")
        self.assertEqual(cmd, "kwriteconfig6")
        value = None if "--delete" in args else args[-1]
        if self.failure == (profile, key, value):
            return Done(2, "")
        self.writes.append((profile, key, value))
        if value is None:
            self.db.pop((profile, key), None)
        else:
            self.db[profile, key] = value
        return Done(0, "")

    def test_three_profiles_and_undo_preserves_manual_choice(self):
        ok, text = self.look.power_apply(1, self.owner, "lid", "ignore")
        self.assertTrue(ok)
        self.assertIn("при низком заряде", text)
        self.assertEqual(self.writes, [(p, "LidAction", "0") for p in self.look.POWER_PROFILES])
        self.assertEqual(self.refresh.call_count, 1)
        self.db["Battery", "LidAction"] = "8"
        note = self.look.restore(1)
        self.assertIn("ручной выбор сохранён", note)
        self.assertEqual(self.db, {("AC", "LidAction"): "1", ("LowBattery", "LidAction"): "2",
                                   ("Battery", "LidAction"): "8"})
        self.assertEqual(self.refresh.call_count, 2)

    def test_button_only_saved_and_absent_keys_removed(self):
        ok, text = self.look.power_apply(1, self.owner, "power", "sleep")
        self.assertFalse(ok)
        self.assertIn("проверь сам", text)
        self.assertEqual(self.writes, [(p, "PowerButtonAction", "1") for p in self.look.POWER_PROFILES])
        self.runtime_lid.assert_not_called()
        self.assertEqual(self.look.restore(1), "")
        self.assertFalse(any(key == "PowerButtonAction" for _, key in self.db))
        self.assertEqual(self.writes[-3:], [(p, "PowerButtonAction", None) for p in reversed(self.look.POWER_PROFILES)])

    def test_partial_write_reverts_only_armed_profiles(self):
        self.failure = ("Battery", "LidAction", "0")
        before = self.db.copy()
        with self.assertRaises(Refused):
            self.look.power_apply(1, self.owner, "lid", "ignore")
        self.assertEqual(self.db, before)
        self.assertEqual(self.writes, [("AC", "LidAction", "0"), ("AC", "LidAction", "1")])
        self.assertFalse(self.look._power_load(1)[0]["entries"][2]["armed"])

    def test_refresh_failure_restores_config_and_reports_not_verified(self):
        before = self.db.copy()
        self.refresh.side_effect = Refused("PowerDevil не ответил.")
        with self.assertRaisesRegex(Refused, "PowerDevil не ответил"):
            self.look.power_apply(1, self.owner, "lid", "ignore")
        self.assertEqual(self.db, before)

    def test_no_response_before_write(self):
        self.get_owner.side_effect = Refused("не удалось узнать")
        with self.assertRaises(Refused):
            self.look.power_apply(1, self.owner, "lid", "ignore")
        self.assertEqual(self.writes, [])

    def test_runtime_external_monitor_not_success(self):
        before = self.db.copy()
        self.runtime_lid.side_effect = [(0, True), (1, False)]
        with self.assertRaisesRegex(Refused, "внешнем мониторе"):
            self.look.power_apply(1, self.owner, "lid", "sleep")
        self.assertEqual(self.db, before)

    def test_undo_wrong_person_refused(self):
        self.look.power_apply(1, self.owner, "lid", "ignore")
        self.get_owner.return_value = session.PowerOwner("bob", 1001, 456, "8")
        self.writes.clear()
        # The path is not even queried for a foreign user.
        note = self.look.restore(1)
        self.assertIn("другому сеансу", note)
        self.assertEqual(self.writes, [])


if __name__ == "__main__":
    unittest.main()
