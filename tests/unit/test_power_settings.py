import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from tropo import session
from tropo.base import Done, Refused, TropoError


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
        self.sh.side_effect = [Done(0, json.dumps([row("sleep:handle-lid-switch-other"), row("shutdown:idle")])), Done(0, "[]")]
        self.assertIsNone(session.power_owner("lid"))
        self.sh.assert_any_call("systemd-inhibit", "--list", "--json=short", "--no-pager",
                                timeout=10, errors=False, max_bytes=session.DIAGNOSTIC_LIMIT)

    def test_empty_json_and_empty_confirmed_list(self):
        self.sh.return_value = Done(0, "[]")
        self.assertIsNone(session.power_owner("power"))
        self.sh.side_effect = [Done(0, ""), Done(0, '{"type":"a(ssssuu)","data":[[]]}'), Done(0, "[]")]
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
        replies = iter([Done(0, json.dumps([row()])), Done(0, json.dumps(sessions)),
                        Done(0, "u 123"), Done(0, 's "Battery"')])

        def reply(*args, **kwargs):
            if args[:2] == ("loginctl", "show-session"):
                fields = args[3:]
                return Done(0, props if fields == ("-p", "Active", "-p", "Remote", "-p", "Type",
                                                   "-p", "User", "-p", "Class", "-p", "Seat") else "")
            return next(replies)

        self.sh.side_effect = reply
        self.assertEqual(session.power_owner("lid"), session.PowerOwner("alice", 1000, 123, "4"))
        for call in self.sh.call_args_list[-2:]:
            self.assertEqual(call.kwargs["env"], {"TROPO_PERSON": "alice"})
            self.assertEqual(call.args[0], str(session.LIB / "as-person"))

    def test_missing_powerdevil_in_live_plasma_is_not_logind(self):
        sessions = [{"uid": 1000, "user": "alice", "session": "4", "seat": "seat0"}]
        self.sh.side_effect = [Done(0, "[]"), Done(0, json.dumps(sessions)),
                               Done(0, "Type=wayland\nClass=user\nDesktop=KDE")]
        with self.assertRaisesRegex(Refused, "Plasma"):
            session.power_owner("lid")

    def test_console_without_plasma_allows_logind(self):
        sessions = [{"uid": 1000, "user": "alice", "session": "4", "seat": "seat0"}]
        self.sh.side_effect = [Done(0, "[]"), Done(0, json.dumps(sessions)), Done(0, "Type=tty\nClass=user")]
        self.assertIsNone(session.power_owner("lid"))
        self.assertEqual(self.sh.call_args.args, ("loginctl", "show-session", "4", "-p", "Type", "-p", "Class", "-p", "Desktop"))

    def test_unknown_graphical_session_or_no_session_response_refuses(self):
        sessions = [{"uid": 1000, "user": "alice", "session": "4", "seat": "seat0"}]
        for reply in (Done(0, "Type=wayland\nClass=user"), Done(0, ""), Done(1, "")):
            with self.subTest(reply=reply):
                self.sh.side_effect = [Done(0, "[]"), Done(0, json.dumps(sessions)), reply]
                with self.assertRaises(Refused):
                    session.power_owner("lid")

    def test_empty_loginctl_table_only_if_confirmed_by_bus(self):
        self.sh.side_effect = [Done(0, "[]"), Done(0, ""), Done(0, '{"type":"a(susso)","data":[[]]}')]
        self.assertIsNone(session.power_owner("lid"))
        self.sh.side_effect = [Done(0, "[]"), Done(0, ""), Done(1, "")]
        with self.assertRaises(Refused):
            session.power_owner("lid")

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
        self.effective_overrides = {}
        self.failure = None
        self.enterContext(patch.object(session, "as_power_person", side_effect=self.kconfig))

    def kconfig(self, owner, cmd, *args):
        self.assertEqual(owner, self.owner)
        if cmd == "/usr/lib/qt6/bin/qtpaths6":
            return Done(0, str(self.home) + "\n")
        path = args[args.index("--file") + 1]
        self.assertIn(path, ("powerdevilrc", str(self.home / "powerdevilrc")))
        profile = args[args.index("--group") + 1]
        key = args[args.index("--key") + 1]
        self.assertIn(key, ("LidAction", "PowerButtonAction"))
        if cmd == "kreadconfig6":
            missing = args[args.index("--default") + 1]
            value = self.db.get((profile, key), missing)
            if path == "powerdevilrc":
                value = self.effective_overrides.get((profile, key), value)
            return Done(0, value + "\n")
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
        self.assertIn("Питание, вкладка «От батареи», действие при закрытии крышки", note)
        self.assertFalse(note.endswith("."))
        self.assertNotIn("Battery/LidAction", note)
        self.assertEqual(self.db, {("AC", "LidAction"): "1", ("LowBattery", "LidAction"): "2",
                                   ("Battery", "LidAction"): "8"})
        self.assertEqual(self.refresh.call_count, 2)

    def test_changed_effective_choice_does_not_get_overwritten(self):
        self.look.power_apply(1, self.owner, "lid", "ignore")
        self.effective_overrides["AC", "LidAction"] = "8"
        note = self.look.restore(1)
        self.assertIn("ручной выбор сохранён", note)
        self.assertEqual(self.db["AC", "LidAction"], "0")
        self.assertEqual(self.effective_overrides["AC", "LidAction"], "8")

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

    def test_undo_partial_failure_and_refresh_can_retry_without_overwriting_returned_key(self):
        self.look.power_apply(1, self.owner, "lid", "ignore")
        self.failure = ("Battery", "LidAction", None)
        with self.assertRaisesRegex(TropoError, "не удалось вернуть настройку"):
            self.look.restore(1)
        self.assertEqual(self.db["LowBattery", "LidAction"], "2")
        # Значение уже восстановилось, затем человек выбрал прежнее наше значение заново.
        self.db["LowBattery", "LidAction"] = "0"
        self.failure = None
        self.refresh.side_effect = Refused("PowerDevil не ответил.")
        with self.assertRaisesRegex(TropoError, "PowerDevil не ответил"):
            self.look.restore(1)
        self.assertEqual(self.db, {("AC", "LidAction"): "1", ("LowBattery", "LidAction"): "0"})
        self.assertTrue(self.look._power_load(1)[0]["restore_pending"])
        self.refresh.side_effect = None
        self.writes.clear()
        self.look.restore(1)
        self.assertFalse(self.look._power_load(1)[0]["restore_pending"])
        self.assertEqual(self.writes, [])
        self.assertEqual(self.refresh.call_count, 3)

    def test_undo_requires_readback(self):
        self.look.power_apply(1, self.owner, "lid", "ignore")
        with patch.object(self.look, "power_write", return_value=None), self.assertRaisesRegex(TropoError, "Не подтвердилось"):
            self.look.restore(1)
        self.assertTrue(self.look._power_load(1)[0]["entries"][-1]["armed"])
        self.look.restore(1)
        self.assertEqual(self.db, {("AC", "LidAction"): "1", ("LowBattery", "LidAction"): "2"})

    def test_undo_wrong_person_refused(self):
        self.look.power_apply(1, self.owner, "lid", "ignore")
        self.get_owner.return_value = session.PowerOwner("bob", 1001, 456, "8")
        self.writes.clear()
        # The path is not even queried for a foreign user.
        with self.assertRaisesRegex(TropoError, "другому сеансу"):
            self.look.restore(1)
        self.assertEqual(self.writes, [])


class PowerActions(unittest.TestCase):
    def setUp(self):
        from tropo import actions, look

        self.actions = actions
        self.look = look
        self.owner = session.PowerOwner("alice", 1000, 123, "4")
        self.get_owner = self.enterContext(patch.object(session, "power_owner", return_value=self.owner))

    def test_plasma_routes_to_person_not_logind(self):
        args = self.actions.check_power({"event": "lid", "behavior": "ignore"})
        self.assertNotIn("unit", args)
        with (self.look.power_transaction(9), patch.object(self.look, "power_apply", return_value=(True, "проверил")) as p,
              patch.object(self.actions, "_power_logind") as fallback):
            result = self.actions._power(args)
        self.assertTrue(result.ok)
        self.assertFalse(result.saved_only)
        p.assert_called_once_with(9, self.owner, "lid", "ignore")
        fallback.assert_not_called()

    def test_no_owner_logind_and_switch_refused(self):
        self.get_owner.return_value = None
        a = self.actions.check_power({"event": "power", "behavior": "ignore"})
        self.assertEqual(a["unit"], session.LOGIND)
        with patch.object(self.actions, "_power_logind", return_value=self.actions.Result(True, "записал")) as fallback:
            self.assertTrue(self.actions._power(a).ok)
            self.get_owner.return_value = self.owner
            self.assertFalse(self.actions._power(a).ok)
        fallback.assert_called_once_with(a)

    def test_foreign_or_missing_response_no_fallback_to_logind(self):
        self.get_owner.side_effect = Refused("не смог проверить")
        with patch.object(self.actions, "_power_logind") as fallback, self.assertRaises(Refused):
            self.actions.check_power({"event": "lid", "behavior": "sleep"})
        fallback.assert_not_called()

    def test_old_logind_write_cannot_silently_change_ineffective_file(self):
        a = {"path": "/etc/systemd/logind.conf.d/tropo.conf", "content": "[Login]\nHandleLidSwitch=ignore\n"}
        with patch.object(self.actions, "write_atomic") as write, self.assertRaisesRegex(Refused, "PowerDevil"):
            self.actions._write(a)
        write.assert_not_called()
        self.assertFalse(self.actions._file(a))
        self.get_owner.return_value = None
        with patch.object(self.actions, "write_atomic") as write, self.assertRaisesRegex(Refused, "power_behavior"):
            self.actions._write(a)
        write.assert_not_called()
        self.get_owner.side_effect = Refused("не знаю держателя")
        with patch.object(self.actions, "write_atomic") as write, self.assertRaises(Refused):
            self.actions._write(a)
        write.assert_not_called()

    def test_logind_reads_effective_values_not_just_written_file(self):
        self.get_owner.return_value = None
        a = self.actions.check_power({"event": "lid", "behavior": "ignore"})
        reads = {"Docked": "false", "HandleLidSwitch": "ignore", "HandleLidSwitchExternalPower": "ignore"}
        with (patch.object(session, "logind_power_value", side_effect=lambda key: reads[key]),
              patch.object(self.actions, "Path") as path, patch.object(self.actions, "check_write", side_effect=lambda x: x),
              patch.object(self.actions, "_write", return_value=self.actions.Result(True, "")) as write):
            path.return_value.exists.return_value = False
            got = self.actions._power(a)
            self.assertTrue(got.ok)
            self.assertIn("Отмена вернёт этот файл таким, каким он был до меня.", got.out)
            self.assertIn("HandleLidSwitchExternalPower=ignore", write.call_args.args[0]["content"])
            reads["HandleLidSwitch"] = "suspend"
            self.assertFalse(self.actions._power(a).ok)

    def test_logind_button_saved_only(self):
        self.get_owner.return_value = None
        a = self.actions.check_power({"event": "power", "behavior": "sleep"})
        with (patch.object(session, "logind_power_value", return_value="suspend"),
              patch.object(self.actions, "Path") as path, patch.object(self.actions, "check_write", side_effect=lambda x: x),
              patch.object(self.actions, "_write", return_value=self.actions.Result(True, ""))):
            path.return_value.exists.return_value = False
            got = self.actions._power(a)
        self.assertTrue(got.ok)
        self.assertTrue(got.saved_only)
        self.assertIn("Отмена вернёт этот файл таким, каким он был до меня.", got.out)
        self.assertFalse(self.actions._power_proof(a))

    def test_lid_proof_uses_real_handler_button_cannot_be_proven(self):
        with patch.object(self.look, "power_proven", return_value=True) as proved:
            self.assertTrue(self.actions._power_proof({"event": "lid", "behavior": "sleep"}))
            self.assertFalse(self.actions._power_proof({"event": "power", "behavior": "sleep"}))
        proved.assert_called_once_with(self.owner, "lid", "sleep")


class PowerEngine(unittest.TestCase):
    def setUp(self):
        from tropo import actions, engine, health, journal, look

        self.actions, self.engine, self.journal, self.look = actions, engine, journal, look
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(journal, STATE=self.root, DB=self.root / "journal.db"))
        self.enterContext(patch.multiple(engine, STATE=self.root, SETTLE=0))
        self.enterContext(patch.object(look, "SAVED", self.root / "looks"))
        self.snap = self.enterContext(patch.object(engine, "snap"))
        self.snap.booted.return_value = False
        self.snap.pre.return_value = 10
        self.snap.post.return_value = 11
        self.enterContext(patch.object(engine, "recover_self"))
        self.enterContext(patch.object(health, "probe", return_value=health.Health(free_gb=3)))
        self.enterContext(patch.object(actions, "download"))
        self.owner = session.PowerOwner("alice", 1000, 123, "4")
        self.get_owner = self.enterContext(patch.object(session, "power_owner", return_value=self.owner))

    def _interrupted_power(self, status):
        cid = self.journal.add("человек", "крышка", "", [("power_behavior", {"event": "lid", "behavior": "ignore"})],
                               10, status)
        self.journal.finish(cid, status, 11)
        path = self.root / "powerdevilrc"
        entries = [{"profile": p, "before": "32" if p == "AC" else None, "after": "0", "armed": p == "AC"}
                   for p in self.look.POWER_PROFILES]
        self.look._power_save(cid, [{"event": "lid", "person": "alice", "uid": 1000,
                                     "path": str(path), "entries": entries}])
        self.db = {"AC": "0"}
        self.enterContext(patch.object(self.look, "_power_path", return_value=path))
        self.enterContext(patch.object(self.look, "power_read", side_effect=lambda o, p, profile, k: self.db.get(profile)))
        self.enterContext(patch.object(self.look, "power_write",
                                       side_effect=lambda o, p, profile, k, v: self.db.update({profile: v})))
        self.enterContext(patch.object(session, "power_refresh"))
        self.revert = self.enterContext(patch.object(self.engine, "_revert", return_value="Вернул файлы как были."))
        self.enterContext(patch.object(session, "booted", return_value=0))
        return cid

    def test_cut_between_profiles_waits_for_powerdevil_then_recovers(self):
        cid = self._interrupted_power("started")
        self.get_owner.return_value = None
        with patch.object(self.engine.upgrade, "idle"), self.assertRaisesRegex(TropoError, "PowerDevil"):
            self.engine.recover_boot()
        self.assertEqual(self.journal.get(cid)["status"], "started")
        self.assertEqual(self.db, {"AC": "0"})
        self.get_owner.return_value = self.owner
        self.assertFalse(self.engine.recover(cid))
        self.assertEqual(self.journal.get(cid)["status"], "reverted")
        self.assertEqual(self.db, {"AC": "32"})
        self.assertEqual(self.revert.call_count, 1)

    def test_manual_undo_with_stopped_powerdevil_can_retry(self):
        cid = self._interrupted_power("done")
        self.get_owner.return_value = None
        with self.assertRaisesRegex(TropoError, "PowerDevil"):
            self.engine.undo(cid)
        self.assertEqual(self.journal.get(cid)["status"], "done")
        self.assertEqual(self.db, {"AC": "0"})
        self.get_owner.return_value = self.owner
        self.engine.undo(cid)
        self.assertEqual(self.journal.get(cid)["status"], "undone")
        self.assertEqual(self.db, {"AC": "32"})
        self.assertEqual(self.revert.call_count, 1)

    def test_engine_passes_transaction_id_saved_only_and_text(self):
        captured = []
        def apply_power(cid, owner, event, behavior):
            captured.append(cid)
            self.assertEqual(self.journal.get(cid)["status"], "started")
            self.assertEqual(cid, self.look.power_cid())
            return False, "Записал, проверь сам."
        with patch.object(self.look, "power_apply", side_effect=apply_power):
            outcome = self.engine.apply([("power_behavior", {"event": "power", "behavior": "ignore"})],
                                        "кнопка", "", "человек")
        self.assertEqual(captured, [outcome.id])
        self.assertTrue(outcome.ok)
        self.assertTrue(outcome.saved_only)
        self.assertFalse(outcome.later)
        self.assertEqual(self.journal.get(outcome.id)["status"], "done")
        with self.assertRaises(Refused):
            self.look.power_cid()
        with patch.object(self.look, "restore", return_value=" Ручной выбор оставил."):
            self.assertIn("Ручной выбор", self.engine._look_back(outcome.id))
        with patch.object(self.look, "restore", side_effect=Refused("не могу")):
            self.assertIn("вернуть не вышло", self.engine._look_back(outcome.id))

    def test_agent_step_saved_only_never_says_done(self):
        from tropo import agent

        messages = []
        report = agent.Report("кнопка")
        outcome = self.engine.Outcome(9, True, "Записал настройку кнопки питания, проверь сам.", saved_only=True)
        with patch.object(self.engine, "apply", return_value=outcome):
            result = agent._step("power_behavior", {"event": "power", "behavior": "ignore"}, "", report,
                                 agent.Screen(say=messages.append, ask=lambda _: True), "человек")
        self.assertIn("Saved only", result)
        self.assertIn("проверь сам", result)
        self.assertNotIn("сделал", " ".join(messages))
        self.assertEqual(report.changes, [9])
        self.assertEqual(report.did, [])

    def test_agent_step_power_success_shows_undo_explanation(self):
        from tropo import agent

        messages = []
        report = agent.Report("крышка")
        note = "Отмена вернёт этот файл таким, каким он был до меня."
        outcome = self.engine.Outcome(9, True, note)
        with patch.object(self.engine, "apply", return_value=outcome):
            result = agent._step("power_behavior", {"event": "lid", "behavior": "ignore"}, "", report,
                                 agent.Screen(say=messages.append, ask=lambda _: True), "человек")
        self.assertIn(note, result)
        self.assertIn(note, messages)
        self.assertEqual(report.changes, [9])


if __name__ == "__main__":
    unittest.main()
