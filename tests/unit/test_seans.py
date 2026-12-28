"""Сам Тропо не закрывает сеанс человека: ни действие, ни откат не перезапускают окна, вход и шину.

systemd здесь поддельный и стоит под всеми модулями сразу. Он знает зависимости и помнит, чем закончился сеанс.
"""

import re
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest import mock

import test_tropo

from tropo import actions, agent, base, cli, codex, crew, daily, engine, health, journal, model, snap, tweaks
from tropo.actions import ALL, Refused
from tropo.known import Problem

LATER = "после перезагрузки"
LOGIND = "systemd-logind.service"
ORDINARY = ("systemd-resolved.service", "systemd-journald.service", "systemd-timesyncd.service", "NetworkManager.service",
            "bluetooth.service", "cups.service")
# Остановка каждой из них закрывает сеанс: сама или вместе с окном входа.
CLOSING = ("plasmalogin.service", "display-manager.service", "dbus.service", "dbus-broker.service", "dbus.socket",
           "user@1000.service", "user-runtime-dir@1000.service", "getty@tty1.service", "getty.target", "graphical.target",
           "multi-user.target", "rescue.target", "reboot.target", "home.mount", "moya-obertka.service")


class Systemd:
    """Службы, их связи и сеанс. Отвечает вместо subprocess.run, поэтому его видят все модули."""

    # Имя: работает ли, связи. Списано с systemctl show на живой системе, лишнее убрано.
    UNITS = {
        **dict.fromkeys(ORDINARY, (True, {"Requires": "sysinit.target"})),
        LOGIND: (True, {"Names": f"{LOGIND} dbus-org.freedesktop.login1.service", "Wants": "user.slice dbus.socket"}),
        "plasmalogin.service": (True, {"Names": "plasmalogin.service display-manager.service",
                                       "Conflicts": "getty@tty1.service shutdown.target"}),
        "sddm.service": (False, {"Conflicts": "getty@tty1.service shutdown.target"}),
        "dbus-broker.service": (True, {"Names": "dbus-broker.service dbus.service", "Requires": "dbus.socket"}),
        "dbus.socket": (True, {"RequiredBy": "dbus-broker.service polkit.service"}),
        "polkit.service": (True, {}),
        "user@1000.service": (True, {"BindsTo": "user-runtime-dir@1000.service"}),
        "user-runtime-dir@1000.service": (True, {"BoundBy": "user@1000.service", "RequiredBy": "session-1.scope"}),
        "session-1.scope": (True, {}),
        "getty@tty1.service": (False, {"ConflictedBy": "plasmalogin.service"}),
        "getty.target": (True, {"Wants": "getty@tty1.service"}),
        "sysinit.target": (True, {"Wants": "local-fs.target"}),
        "multi-user.target": (True, {"RequiredBy": "graphical.target", "Wants": "getty.target"}),
        "graphical.target": (True, {"ConsistsOf": "plasmalogin.service", "Requires": "multi-user.target"}),
        "rescue.target": (False, {"Requires": "sysinit.target rescue.service", "ConflictedBy": "graphical.target"}),
        "rescue.service": (False, {}),
        "reboot.target": (False, {"Requires": "systemd-reboot.service"}),
        "systemd-reboot.service": (False, {"Requires": "shutdown.target"}),
        "shutdown.target": (False, {"ConflictedBy": f"plasmalogin.service {LOGIND} dbus.socket"}),
        "home.mount": (True, {"RequiredBy": "session-1.scope"}),
        # Чужая служба, о которой в списке ни слова: окно входа зависит от неё.
        "moya-obertka.service": (True, {"BoundBy": "plasmalogin.service"}),
        "moya.service": (False, {}),
        "audio.service": (True, {}),
    }
    ENDS = {LOGIND, "dbus-org.freedesktop.login1.service", *CLOSING}

    def __init__(self):
        self.alive = {name: up for name, (up, _) in self.UNITS.items()}
        self.on = {name: up for name, (up, _) in self.UNITS.items()}
        self.calls, self.closed = [], []

    def real(self, name):
        return next((n for n, (_, links) in self.UNITS.items() if name in (n, *links.get("Names", "").split())), None)

    def __call__(self, cmd, **_):
        code, out = 0, ""
        if cmd[0] == "systemctl":
            words = [w for w in cmd[1:] if not w.startswith("-")]
            code, out = self.systemctl(cmd, words[0], words[1:])
        elif cmd[0] == "ip":
            out = "default via router"
        return subprocess.CompletedProcess(cmd, code, out)

    def systemctl(self, cmd, verb, units):
        if verb == "show":
            asked = cmd[cmd.index("-p") + 1].split(",")
            return 0, "\n".join(self.show(u, asked) for u in units if self.real(u) or ("." in u and "," not in u))
        self.calls.append(" ".join(cmd[1:]))
        name = self.real(units[0]) if units else None
        if verb == "cat":
            return int(name is None), ""
        if verb == "is-active":
            up = self.alive.get(name, False)
            return 0 if up else 3, "active" if up else "inactive"
        if verb == "is-enabled":
            return int(not self.on.get(name, False)), "enabled" if self.on.get(name) else "disabled"
        if verb in ("restart", "stop", "start") or "--now" in cmd:
            for unit in units:
                up = self.alive.get(self.real(unit), False)
                if unit in self.ENDS and (verb in ("restart", "stop", "disable") or not up):
                    self.closed.append(f"{verb} {unit}")
                self.alive[self.real(unit)] = verb not in ("stop", "disable")
        if verb in ("enable", "disable"):
            self.on[name] = verb == "enable"
        return 0, ""

    def show(self, unit, asked):
        name = self.real(unit)
        links = {"Names": name or unit, "Result": "success", "Type": "simple", **(self.UNITS[name][1] if name else {})}
        links["ActiveState"] = "active" if self.alive.get(name) else "inactive"
        return "".join(f"{key}={links.get(key, '')}\n" for key in asked)


class Seans(test_tropo.Base):
    def setUp(self):
        super().setUp()
        self.systemd = Systemd()
        for module in (actions, agent, daily, engine, health, snap, tweaks):
            self.patch(module, "sh", base.sh)
        self.patch(base.subprocess, "run", self.systemd)
        self.patch(health, "probe", lambda: self.health.pop(0) if self.health else health.Health())
        self.health, self.reverted, self.said = [], [], []
        for name in ("pre", "single"):
            self.patch(snap, name, lambda _: 10)
        self.patch(snap, "post", lambda *_: 11)
        self.patch(snap, "exists", lambda _: True)
        self.patch(snap, "revert", lambda *pair: self.reverted.append(pair))
        self.patch(snap, "settings_changed", lambda *_: set())
        self.patch(actions, "download", lambda _: None)
        self.file = Path(self.enterContext(tempfile.TemporaryDirectory())) / "lid.conf"
        old = self.file.with_name("old.conf")
        old.write_text("HandleLidSwitch=suspend\n")
        self.patch(snap, "find_file", lambda _: (3, old))
        # Правила путей проверяет test_zakryto. Здесь пишем во временную папку вместо /etc.
        self.enterContext(mock.patch.dict(ALL, {n: replace(ALL[n], check=dict) for n in ("write_config", "restore_file")}))
        self.screen = agent.Screen(say=self.said.append, ask=lambda _: True)

    def tearDown(self):
        self.assertEqual(self.systemd.closed, [], "сеанс человека закрылся")

    def steps(self, name, unit):
        args = {"path": str(self.file), "unit": unit}
        return [(name, {**args, "content": "HandleLidSwitch=ignore\n"} if name == "write_config" else args)]

    def touched(self):
        """Чем трогали службы, без вопросов о них."""
        return [c for c in self.systemd.calls if c.split()[0] in ("restart", "reload", "start", "stop", "enable", "disable")]

    # ---------- перезапуск

    def test_ordinary_services_restart_as_before(self):
        for unit in ORDINARY:
            with self.subTest(unit):
                self.systemd.calls.clear()
                self.assertTrue(engine.apply([("restart_unit", {"unit": unit})], "", "", "тест").ok)
                self.assertEqual(self.touched(), [f"restart {unit}"])

    def test_restart_is_refused_when_it_closes_the_session(self):
        for unit in CLOSING:
            with self.subTest(unit), self.assertRaisesRegex(Refused, "Сохрани работу и перезагрузи компьютер"):
                ALL["restart_unit"].check({"unit": unit})
        with self.assertRaises(Refused):
            engine.apply([("restart_unit", {"unit": "display-manager"})], "", "", "тест")
        with self.assertRaises(Refused):
            engine.offer([("restart_unit", {"unit": "dbus-broker"})], "", "", "тест")
        self.assertEqual(self.touched(), [])

    def test_logind_only_rereads_its_settings(self):
        for unit in (LOGIND, "dbus-org.freedesktop.login1.service"):
            with self.subTest(unit):
                self.systemd.calls.clear()
                self.assertTrue(engine.apply([("restart_unit", {"unit": unit})], "", "", "тест").ok)
                self.assertEqual(self.touched(), [f"reload {unit}"])
        self.assertEqual(actions.describe("restart_unit", {"unit": "systemd-logind"}), f"перечитать настройки {LOGIND}")
        self.systemd.alive[LOGIND] = False     # упала: перечитывать нечему, а запуск никого не закрывает
        with mock.patch.object(Systemd, "ENDS", set(CLOSING)):
            self.assertTrue(engine.apply([("restart_unit", {"unit": LOGIND})], "", "", "тест").ok)
        self.assertEqual(self.touched()[-1], f"start {LOGIND}")

    def test_night_agent_cannot_restart_the_login_screen(self):
        """restart_unit без человека разрешён: без отказа Тропо перезапустил бы окно входа ночью."""
        finish = {"why": "", "action": "finish", "args": {"summary": "не вышло"}}
        answers = iter([{"why": "упало", "action": "restart_unit", "args": {"unit": "plasmalogin"}}, finish, finish])
        heard = []
        self.patch(model, "ask_json", lambda talk, _: heard.append(talk[-1]["content"]) or next(answers))
        r = agent.run("почини вход", agent.Screen(say=self.said.append), "агент", allowed=crew.ALLOWED["fixer"],
                      automatic=crew.REVERSIBLE)
        self.assertEqual((r.changes, r.offers), ([], []))
        self.assertIn("перезагрузи компьютер", heard[1])

    # ---------- настройка и её служба

    def test_lid_setting_works_at_once(self):
        r = agent.repair(Problem("крышка", steps=tuple(self.steps("write_config", LOGIND))), "крышка", self.screen, "человек")
        self.assertEqual(self.touched(), [f"reload {LOGIND}"])
        self.assertTrue(r.solved)
        self.assertIn("Сделано, проверил", r.summary)
        self.assertEqual(self.file.read_text(), "HandleLidSwitch=ignore\n")

    def test_setting_that_waits_for_reboot_is_kept_and_not_called_working(self):
        for name, text in (("write_config", "HandleLidSwitch=ignore\n"), ("restore_file", "HandleLidSwitch=suspend\n")):
            for unit in ("plasmalogin.service", "dbus-broker.service", "user@1000.service", "graphical.target"):
                with self.subTest(f"{name} {unit}"):
                    self.file.unlink(missing_ok=True)
                    r = agent.repair(Problem("вход", steps=tuple(self.steps(name, unit))), "вход", self.screen, "человек")
                    self.assertEqual((self.touched(), self.reverted), ([], []))
                    self.assertEqual(self.file.read_text(), text)
                    self.assertEqual(journal.get(r.changes[0])["status"], "done")
                    self.assertFalse(r.solved)
                    self.assertIn(f"Подействует {LATER}", r.summary)
                    self.assertNotRegex(r.summary, "Сделано|проверил|Не удалось")

    def test_words_of_the_model_do_not_hide_it(self):
        args = dict(self.steps("write_config", "plasmalogin.service")[0][1])
        answers = iter([{"why": "надо", "action": "write_config", "args": args},
                        {"why": "", "action": "finish", "args": {"summary": "Готово, всё работает."}}])
        self.patch(model, "ask_json", lambda *_: next(answers))
        r = agent.run("вход", self.screen, "человек")
        self.assertIn(f"Подействует {LATER}", r.summary)
        self.assertTrue(any("записал" in said and LATER in said for said in self.said), self.said)

    def test_yes_tells_when_it_works(self):
        self.patch(cli, "root", mock.Mock())
        reply = self.patch(cli, "_crew_reply", mock.Mock())
        self.patch(cli, "lines_screen", lambda _: mock.Mock(ask=lambda text: "HandleLidSwitch=ignore" in text))
        cid = engine.offer(self.steps("write_config", "plasmalogin.service"), "", "", "агент")
        cli.cmd_yes(mock.Mock(id=cid, lines=True))
        self.assertIn(LATER, reply.call_args.args[1])
        self.assertNotIn("Сделал, проверил", reply.call_args.args[1])

    def test_crew_tells_when_it_works(self):
        """До перезагрузки бригада пишет «записано», после неё проверяет по-настоящему."""
        by = "crew/11/fixer/aa"
        done = engine.apply(self.steps("write_config", "plasmalogin.service"), "", "", by)
        plan = {"tasks": [{"role": "fixer", "goal": "вход"}], "mark": "aa", "before": health.baseline(health.Health())}
        text, issues = crew._result(1, plan, health.Health())
        self.assertIn(f"записано, подействует {LATER}", text)
        self.assertEqual((issues, plan["false"]), ([], []))
        self.long_ago(done.id)
        self.assertIn("сделано, проверил", crew._result(1, plan, health.Health())[0])

    def test_tweak_tells_when_it_works(self):
        steps = tuple(self.steps("write_config", "plasmalogin.service"))
        self.patch(tweaks, "pending", lambda: [tweaks.Tweak("vhod", "Вход", "Так лучше.", "", 1, steps)])
        self.assertIn(LATER, daily._improve(True))

    # ---------- включить и выключить

    def test_login_screen_is_enabled_for_the_next_boot(self):
        self.systemd.alive["plasmalogin.service"] = self.systemd.on["plasmalogin.service"] = False
        self.systemd.alive["getty@tty1.service"] = True
        done = engine.apply([("enable_unit", {"unit": "plasmalogin"})], "", "", "тест")
        self.assertEqual(self.touched(), ["enable plasmalogin.service"])
        self.assertTrue(done.ok)
        self.assertIn(LATER, done.text)

    def test_enabling_what_never_boots_is_not_a_success(self):
        """У rescue.service нет [Install]: systemctl отвечает «готово», но при загрузке она не запустится."""
        self.systemd.UNITS = {**Systemd.UNITS, "user@1001.service": (False, {})}
        with mock.patch.object(actions, "enable_status", lambda _: "static"):
            self.assertFalse(engine.apply([("enable_unit", {"unit": "user@1001.service"})], "", "", "тест").ok)
        self.assertEqual(self.touched(), ["enable user@1001.service"])

    def test_enabling_a_target_that_ends_the_session_is_refused(self):
        for unit in ("rescue.target", "reboot.target"):
            with self.subTest(unit), self.assertRaisesRegex(Refused, "перезагрузи"):
                ALL["enable_unit"].check({"unit": unit})

    def test_ordinary_service_is_enabled_and_started(self):
        for unit in ("moya.service", "plasmalogin.service"):       # окно входа уже работает: запуск ничего не меняет
            self.assertTrue(engine.apply([("enable_unit", {"unit": unit})], "", "", "тест").ok)
        self.assertEqual(self.touched(), ["enable --now moya.service", "enable --now plasmalogin.service"])

    def test_nothing_that_holds_the_session_is_switched_off(self):
        for unit in (LOGIND, "dbus-org.freedesktop.login1.service", *CLOSING):
            with self.subTest(unit), self.assertRaises(Refused):
                ALL["disable_unit"].check({"unit": unit})

    # ---------- откат

    def test_failed_change_goes_back_without_closing_the_session(self):
        for unit, want in ((LOGIND, [f"reload {LOGIND}"] * 2), ("plasmalogin.service", []), ("graphical.target", [])):
            with self.subTest(unit):
                self.systemd.calls.clear()
                self.health = [health.Health(), health.Health(failed=frozenset(("cups.service",)))]
                self.assertFalse(engine.apply(self.steps("write_config", unit), "", "", "тест").ok)
                self.assertEqual(self.touched(), want)
        self.assertEqual(self.reverted, [(10, 11)] * 3)

    def test_codex_change_goes_back_without_closing_the_session(self):
        self.patch(codex, "work", lambda *_: (False, "Не вышло: не знаю"))
        self.patch(engine.look, "save", lambda *_: None)
        for unit in (LOGIND, "plasmalogin.service"):
            self.assertFalse(engine.apply([("codex", {"task": "вход", "unit": unit})], "", "", "Codex").ok)
        self.assertEqual(self.touched(), [f"reload {LOGIND}"])

    def test_undo_of_an_old_change_does_not_close_the_session(self):
        """В журнале остались изменения прежних версий: там эти службы перезапускали."""
        for unit in (LOGIND, "plasmalogin.service", "graphical.target"):
            for was in (True, False):          # False: службу подняло само изменение, прежний откат её гасил
                with self.subTest(f"{unit} {was}"):
                    cid = journal.add("человек", "", "", self.steps("write_config", unit), 10, "started")
                    journal.finish(cid, "done", 11, units={unit: was})
                    engine.undo(cid)
                    self.assertEqual(journal.get(cid)["status"], "undone")

    def test_undo_after_reboot_tells_when_it_works(self):
        done = engine.apply(self.steps("write_config", "plasmalogin.service"), "", "", "тест")
        self.assertNotIn(LATER, engine.undo(done.id))              # не успело подействовать: отмена полная
        self.assertEqual(journal.get(done.id)["note"], "")
        done = engine.apply(self.steps("write_config", "plasmalogin.service"), "", "", "тест")
        self.long_ago(done.id)
        self.assertIn(LATER, engine.undo(done.id))

    def long_ago(self, cid):
        """Изменение сделано до того, как включили компьютер."""
        with closing(sqlite3.connect(journal.DB)) as con, con:
            con.execute("update changes set at=1 where id=?", (cid,))

    def test_revive_after_update_leaves_the_session(self):
        """Упавшую за обновление консоль не поднимаем: она остановила бы окно входа."""
        after = health.Health(failed=frozenset(("getty@tty1.service", "audio.service")))
        engine._revive(health.Health(), after)
        self.assertEqual(self.touched(), ["start audio.service"])

    # ---------- команды

    def test_commands(self):
        for command in ("systemctl restart systemd-logind", "sudo systemctl try-restart sddm.service", "systemctl restart dbus",
                        "echo x > /etc/x && systemctl restart 'graphical.target'", "systemctl disable --now display-manager",
                        "systemctl isolate multi-user.target", "systemctl start rescue.target", "loginctl terminate-user 1000",
                        "systemctl --user restart plasma-kwin_wayland", "systemctl restart cups moya-obertka",
                        "killall kwin_wayland"):
            with self.subTest(command), self.assertRaisesRegex(Refused, "перезагрузи компьютер"):
                ALL["run_command"].check({"command": command})
        with self.assertRaisesRegex(Refused, f"systemctl reload {re.escape(LOGIND)}"):
            ALL["run_command"].check({"command": "systemctl restart systemd-logind"})
        for command in ("systemctl restart cups", "systemctl reload systemd-logind",
                        "systemctl status sddm; systemctl restart cups", "systemctl --user restart plasma-plasmashell",
                        "systemctl enable --now moya", "loginctl list-sessions", "journalctl -u systemd-logind",
                        "systemctl enable getty@tty3"):
            with self.subTest(command):
                self.assertEqual(ALL["run_command"].check({"command": command}), {"command": command})

    def test_codex_is_told(self):
        said = " ".join(codex.RULES.split())
        for words in ("plasmalogin", "dbus-broker", "user-runtime-dir", "systemctl reload systemd-logind"):
            self.assertIn(words, said)


class Silent(test_tropo.Base):
    def test_names_are_enough_when_systemd_is_silent(self):
        self.patch(base.subprocess, "run", lambda cmd, **_: subprocess.CompletedProcess(cmd, int("show" in cmd), ""))
        for unit in ("plasmalogin", "dbus", "user@1000", "getty@tty1"):
            with self.subTest(unit), self.assertRaises(Refused):
                ALL["restart_unit"].check({"unit": unit})
        self.assertEqual(ALL["restart_unit"].check({"unit": "cups"}), {"unit": "cups.service"})


if __name__ == "__main__":
    unittest.main()
