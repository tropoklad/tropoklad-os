"""Проверки логики агента без Арча: python3 -m unittest discover tests/unit"""

import fcntl
import io
import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
import urllib.error
from contextlib import closing, redirect_stdout
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
TMP = Path(tempfile.mkdtemp(prefix="tropo-test-"))
os.environ.update(TROPO_ETC=str(TMP / "etc"), TROPO_STATE=str(TMP / "state"), TROPO_FINDS=str(TMP / "finds"),
                  TROPO_CLUB=str(TMP / "club"),
                  TROPO_SHARE=str(REPO / "src/share"), TROPO_LIB=str(TMP / "lib"))
sys.path.insert(0, str(REPO / "src"))

from tropo import (  # noqa: E402
    actions,
    agent,
    base,
    cli,
    club,
    codex,
    daily,
    engine,
    finds,
    health,
    journal,
    keys,
    known,
    model,
    pc,
    projects,
    snap,
    tweaks,
    upgrade,
)
from tropo.actions import ALL, Refused, Result  # noqa: E402
from tropo.base import Done, TropoError  # noqa: E402


class Fake:
    """Подменяет запуск программ: помнит вызовы и отвечает заданным."""

    def __init__(self, **answers):
        self.calls, self.answers = [], {k.replace("_", " "): v for k, v in answers.items()}

    def __call__(self, *cmd, **_):
        self.calls.append(" ".join(cmd))
        for k, v in self.answers.items():
            if " ".join(cmd).startswith(k):
                return v
        return Done(0, "")


class Base(unittest.TestCase):
    def setUp(self):
        for p in (journal.DB, finds.DB, base.ETC / "agent.toml"):
            p.unlink(missing_ok=True)
        self.fake = Fake()
        for m in (actions, agent, daily, engine, health, known, projects, snap, tweaks):
            self.patch(m, "sh", self.fake)
        self.patch(engine, "SETTLE", 0)

    def patch(self, obj, name, value):
        p = mock.patch.object(obj, name, value)
        self.addCleanup(p.stop)
        return p.start()


class Config(Base):
    def test_set_option_keeps_comments(self):
        base.write_atomic(base.ETC / "agent.toml", (REPO / "src/etc/agent.toml").read_text())
        base.set_option("agent", "mode", "auto")
        text = (base.ETC / "agent.toml").read_text()
        self.assertEqual(base.load_config()["agent"]["mode"], "auto")
        self.assertIn('mode = "auto"  # auto: чинит сам', text)
        self.assertEqual(text.count("\n"), (REPO / "src/etc/agent.toml").read_text().count("\n"))

    def test_shipped_config_equals_defaults(self):
        base.write_atomic(base.ETC / "agent.toml", (REPO / "src/etc/agent.toml").read_text())
        got = base.load_config()
        self.assertEqual(got["agent"], base.DEFAULTS["agent"])
        self.assertEqual({k: got["model"][k] for k in ("provider", "name", "url")},
                         {k: base.DEFAULTS["model"][k] for k in ("provider", "name", "url")})

    def test_bad_mode(self):
        base.write_atomic(base.ETC / "agent.toml", '[agent]\nmode = "yolo"\n')
        with self.assertRaises(TropoError):
            base.load_config()


class Limits(Base):
    def test_running_pacman_is_left_alone(self):
        for command in ("rm -f /var/lib/pacman/db.lck", "sudo rm /var/lib/pacman/db.lck && pacman -Syu", "pkill -9 pacman",
                        "killall pacman", "kill $(pidof pacman)", "kill -9 `pgrep -x pacman`", "fuser -k /usr/bin/pacman",
                        "timeout 60 pacman -Syu --noconfirm"):
            with self.subTest(command), self.assertRaisesRegex(Refused, "pacman"):
                actions.check_command({"command": command})
        for command in ("pacman -Qk", "pgrep pacman", "kill 512; pacman -Q", "pkill -x plasmashell", "ls /var/lib/pacman"):
            with self.subTest(command):
                self.assertEqual(actions.check_command({"command": command}), {"command": command})

    def test_closed_files(self):
        for p in ("/etc/shadow", "/etc/sudoers.d/x", "/etc/../etc/shadow", "/etc/tropo/agent.toml", "/root/x",
                  "/etc/systemd/system/tropo-daily.service", "/etc/ssh/sshd_config", "/etc/pam.d/su", "relative",
                  "/etc/NetworkManager/system-connections/wifi", "/etc/app/secret.conf", "/etc/profile.d/x.sh",
                  "/etc/fstab", "/home/kolya/.bashrc", "/etc/mkinitcpio.conf.d/tropo.conf", "/etc/default/grub"):
            with self.subTest(p), self.assertRaises(Refused):
                ALL["write_config"].check({"path": p, "content": "x"})

    def test_symlink_does_not_help(self):
        link = TMP / "link.conf"
        link.unlink(missing_ok=True)
        link.symlink_to("/etc/shadow")
        with mock.patch.object(actions, "OPEN_DIRS", (str(TMP),)), self.assertRaises(Refused):
            actions._path({"path": str(link)})

    def test_names_cannot_smuggle_options(self):
        for name, args in (("restart_unit", {"unit": "--force"}), ("install_package", {"package": "-Rdd"}),
                           ("install_package", {"package": "a b"}), ("find_package", {"query": "-S x"}),
                           ("restart_unit", {"unit": "a.service; reboot"})):
            with self.subTest(args), self.assertRaises(Refused):
                ALL[name].check(args)

    def test_vital_things_stay(self):
        with self.assertRaises(Refused):
            ALL["remove_package"].check({"package": "snapper"})
        with self.assertRaises(Refused):
            ALL["disable_unit"].check({"unit": "systemd-logind"})

    def test_auto_list_is_short(self):
        """Новое действие без присмотра человека добавляется осознанно: поправь и этот список."""
        self.assertEqual({a.name for a in ALL.values() if a.auto}, {
            "restart_unit", "restore_file", "install_package", "reinstall_package", "clean_package_cache"})
        self.assertFalse([a.name for a in ALL.values() if a.auto and not a.change])


class Network(Base):
    wire, home = "ca5bcecf-6220-3e90-a87b-8ddf8e5d0d3a", "11111111-2222-3333-4444-555555555555"

    def setUp(self):
        super().setUp()
        self.ran = []

        def sh(*cmd, **_):
            self.ran.append(cmd)
            if cmd[0] == "systemctl":
                return Done(0, "active\n" if cmd[1] == "is-active" else "disabled\n")
            if "con" in cmd and "mod" not in cmd:
                return Done(0, f"{self.wire}:802-3-ethernet:no:\n{self.home}:802-11-wireless:yes:wlan0\nx:loopback:no:lo\n")
            return Done(0, "full\n" if "connectivity" in cmd else "")
        self.patch(actions, "sh", sh)

    def test_look(self):
        """Агент видит, что подключение само не поднимется. Названий сетей не спрашиваем: ответ уходит чужому сервису."""
        out = ALL["network"].run({}).out
        self.assertIn("при включении компьютера disabled", out)
        self.assertIn(f"провод, net={self.wire}: не подключено, подключается само: НЕТ", out)
        self.assertIn(f"Wi-Fi, net={self.home}: подключено, подключается само: да", out)
        asked = [c for c in self.ran if "con" in c]
        self.assertEqual({c[c.index("-f") + 1] for c in asked}, {"UUID,TYPE,AUTOCONNECT,DEVICE"})

    def test_verdict(self):
        """Сейчас интернет есть, а после перезагрузки не будет. Вывод делает код: нейросеть его пропускала."""
        out = ALL["network"].run({}).out
        self.assertIn("после перезагрузки интернета НЕ будет", out)
        self.assertIn("enable_unit(unit=NetworkManager.service)", out)
        self.assertNotIn("network_by_itself", out.split("ВЫВОД")[1], "подключённая сеть поднимается сама")

    def test_only_known_nets(self):
        act = ALL["network_by_itself"]
        self.assertFalse(act.auto)
        for net in ("", "провод", "; reboot", "00000000-2222-3333-4444-555555555555"):
            with self.subTest(net), self.assertRaises(Refused):
                act.check({"net": net})
        self.assertTrue(act.run(act.check({"net": self.wire.upper()})).ok)
        self.assertEqual(self.ran[-1], ("nmcli", "con", "mod", self.wire, "connection.autoconnect", "yes"))


class Changes(Base):
    def setUp(self):
        super().setUp()
        self.log = []
        self.nums = iter(range(10, 99))
        for name in ("pre", "single"):
            self.patch(snap, name, lambda t, n=name: self.log.append(n) or next(self.nums))
        self.patch(snap, "post", lambda b, t: self.log.append("post") or next(self.nums))
        self.patch(snap, "revert", lambda a, b: self.log.append(f"revert {a}..{b}"))
        self.health = [health.Health(), health.Health()]
        self.patch(health, "probe", lambda: self.health.pop(0))
        self.result = Result(True, "ok")
        act = ALL["restart_unit"]
        self.patch(actions, "ALL", ALL)
        fake = type(act)(act.name, act.help, act.params, act.check, lambda a: self.log.append("run") or self.result,
                         act.say, True, True)
        p = mock.patch.dict(ALL, {"restart_unit": fake})
        p.start()
        self.addCleanup(p.stop)

    def go(self):
        return engine.apply([("restart_unit", {"unit": "x"})], "цель", "почему", "тест")

    def test_only_one_changes_the_system(self):
        code = "import fcntl, sys; f = open(sys.argv[1], 'a'); fcntl.flock(f, 2); print('ok', flush=True); sys.stdin.read()"
        base.STATE.mkdir(parents=True, exist_ok=True)
        other = subprocess.Popen([sys.executable, "-c", code, base.STATE / "engine.lock"],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(other.stdout.close)
        other.stdout.readline()
        self.patch(engine, "WAIT", 0.3)
        for change in (self.go, lambda: engine.undo(None), lambda: engine.back_to(0), lambda: engine.accept(1)):
            with self.assertRaisesRegex(TropoError, "другой мастер"):
                change()
        self.assertEqual((self.log, journal.recent()), ([], []))    # ни снимка, ни записи
        self.patch(engine, "WAIT", 30)
        self.patch(engine.time, "sleep", lambda _: other.poll() is None and other.kill())
        self.assertTrue(self.go().ok)          # того убили на полпути, замок свободен
        other.wait()
        other.stdin.close()

    def test_lock_is_free_after_failure(self):
        with self.assertRaises(ValueError), engine.alone():
            raise ValueError
        self.assertTrue(self.go().ok)
        num = engine.offer([("restart_unit", {"unit": "x"})], "цель", "почему", "тест")
        self.health = [health.Health(), health.Health()]
        self.assertTrue(engine.accept(num).ok)                      # внутри accept замок уже свой

    def test_order(self):
        r = self.go()
        self.assertTrue(r.ok)
        self.assertEqual(self.log, ["pre", "run", "post"])
        self.assertEqual(journal.get(r.id)["status"], "done")

    def test_snapshot_labels(self):
        """В снимке подпись латиницей, человеку показываем русскую."""
        self.go()
        said = []
        self.patch(snap, "pre", lambda t: said.append(t) or 50)
        self.health = [health.Health(), health.Health()]
        self.go()
        self.assertEqual(said, ["before restart_unit x.service"])
        self.assertEqual(cli.about("50", said[0]), "перед изменением 2: перезапустить x.service")
        self.assertEqual(cli.about("7", "clean install"), "чистая установка")
        self.assertEqual(cli.about("8", "pacman -S vlc"), "pacman -S vlc")

    def test_no_snapshot_no_change(self):
        with mock.patch.object(snap, "pre", side_effect=TropoError("нет места")), self.assertRaises(TropoError):
            self.go()
        self.assertNotIn("run", self.log)

    def test_worse_health_is_reverted(self):
        self.health = [health.Health(), health.Health(failed=frozenset({"net.service"}))]
        r = self.go()
        self.assertFalse(r.ok)
        self.assertEqual(self.log, ["pre", "run", "post", "revert 10..11"])
        self.assertIn("net.service", journal.get(r.id)["note"])

    def test_failed_action_is_reverted(self):
        self.result = Result(False, "boom")
        self.assertFalse(self.go().ok)
        self.assertEqual(self.log[-1], "revert 10..11")

    def test_interrupted_action_is_reverted(self):
        """Ctrl+C посреди изменения: возвращаем как было, а не бросаем запись «не закончено»."""
        with mock.patch.dict(ALL, {"restart_unit": self.interrupted()}):
            r = self.go()
        self.assertEqual((r.ok, self.log[-1], journal.get(r.id)["status"]), (False, "revert 10..11", "reverted"))

    def test_power_lost(self):
        """Питание пропало посреди установки: при загрузке возвращаем сами и снимаем замок pacman."""
        lock = TMP / "db.lck"
        self.patch(upgrade, "LOCK", lock)
        self.patch(upgrade, "PROC", TMP / "noproc")
        (TMP / "noproc").mkdir(exist_ok=True)
        self.patch(cli.health, "failed_units", lambda: [])
        for steps, back in (([("restart_unit", {"unit": "x"})], True), ([("codex", {"task": "почини"})], False)):
            with self.subTest(steps):
                lock.touch()
                cid = journal.add("тест", "поставить vlc", "", steps, 10, "started")
                upgrade.mark("unfinished").touch()
                with mock.patch.object(sys, "stdout", io.StringIO()) as out:
                    cli.main([])
                self.assertIn(f"sudo tropo undo {cid}", out.getvalue())
                upgrade.after_boot()
                self.assertEqual(journal.get(cid)["status"], "reverted" if back else "started")    # Codex смотрит человек
                self.assertEqual(lock.exists(), not back)
                self.assertFalse(upgrade.mark("unfinished").exists())

    def test_power_lost_and_booted_into_snapshot(self):
        """Ядра после рывка нет, человек выбрал снимок в меню: отсюда помогает только полный откат, его и советуем."""
        self.patch(cli.health, "failed_units", lambda: [])
        self.patch(snap, "booted", lambda: True)
        cid = journal.add("тест", "обновить", "", [("restart_unit", {"unit": "x"})], 10, "started")
        upgrade.mark("unfinished").touch()
        upgrade.after_boot()
        self.assertEqual((journal.get(cid)["status"], upgrade.mark("unfinished").exists(), self.log), ("started", True, []))
        with mock.patch.object(sys, "stdout", io.StringIO()) as out:
            cli.main([])
        self.assertIn("sudo tropo rollback 10", out.getvalue())
        self.assertNotIn("tropo undo", out.getvalue())

    def test_power_lost_during_undo(self):
        """Питание пропало посреди отмены: при загрузке доделываем её, а не оставляем половину файлов."""
        self.health = self.health[:1] * 6
        self.patch(cli.health, "failed_units", lambda: [])
        cid = self.go().id
        with mock.patch.object(snap, "revert", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            engine.undo(cid)
        self.assertEqual((upgrade.mark("unfinished").read_text(), journal.get(cid)["status"]), (str(cid), "done"))
        self.log.clear()
        upgrade.after_boot()
        self.assertEqual((self.log[-1], journal.get(cid)["status"]), ("revert 10..11", "undone"))
        self.assertFalse(upgrade.mark("unfinished").exists())
        # Человек сделал что-то ещё: старая метка не должна отменить чужое.
        cid = self.go().id
        upgrade.mark("unfinished").write_text(str(cid))
        self.assertTrue(self.go().ok)
        upgrade.after_boot()
        self.assertEqual(journal.get(cid)["status"], "done")

    def test_mark_is_gone_after_change(self):
        with mock.patch.object(snap, "post", side_effect=lambda *_: self.assertTrue(upgrade.mark("unfinished").exists()) or 11):
            self.assertTrue(self.go().ok)
        self.assertFalse(upgrade.mark("unfinished").exists())

    def interrupted(self):
        def run(_):
            raise KeyboardInterrupt
        act = ALL["restart_unit"]
        return type(act)(act.name, act.help, act.params, act.check, run, act.say, True, True)

    def test_second_ctrl_c_after_codex_is_harmless(self):
        for s in (signal.SIGHUP, signal.SIGINT):
            self.addCleanup(signal.signal, s, signal.getsignal(s))
        self.patch(codex, "_box", lambda *_: [])
        self.patch(codex, "SAID", TMP / "said")

        def run(*_, **__):
            codex.SAID.write_text("Поправил.")
            return mock.Mock(returncode=0)
        with mock.patch.object(codex.subprocess, "run", run):
            self.assertEqual(codex._live("почини", ""), (True, "Поправил."))
        os.kill(os.getpid(), signal.SIGINT)
        time.sleep(0.01)

    def test_undo_once(self):
        self.go()
        self.assertIn("x.service", engine.undo(None))
        self.assertIn("systemctl restart x.service", self.fake.calls)
        self.assertEqual(self.log[-2:], ["single", "revert 10..11"])
        with self.assertRaises(TropoError):
            engine.undo(None)

    def test_codex_is_one_step_with_one_undo(self):
        """Codex работает целиком внутри engine.apply, его слову не верим, без сети его не зовём."""
        self.patch(actions, "ALL", ALL)
        for m in (engine, agent):
            self.patch(m, "ALL", ALL)
        self.patch(codex, "work", lambda task, unit: (self.log.append("codex"), (True, "Поправил."))[1])
        ready = self.patch(codex, "ready", mock.Mock(return_value=True))
        online = self.patch(codex, "online", mock.Mock(return_value=True))
        quiet = agent.Screen(say=lambda _: None)
        r = agent.strong("почини", quiet, "Codex")
        self.assertEqual((r.solved, r.summary, self.log), (True, "Поправил.", ["pre", "codex", "post"]))
        self.assertEqual(journal.get(r.changes[0])["why"], "Поправил.")
        self.log.clear()
        self.health = [health.Health(), health.Health()]
        r = agent.strong("почини", quiet, "Codex", left=lambda: "down")
        self.assertEqual((r.solved, r.changes, self.log[-1][:6]), (False, [], "revert"))
        online.return_value = False
        self.assertIsNone(agent.strong("почини", quiet, "Codex"))
        self.assertFalse(agent.strong("почини", agent.Screen(say=lambda _: None, ask=lambda _: False), "Codex").solved)
        ready.return_value = False
        self.assertIsNone(agent.strong("почини", quiet, "Codex"))

    def test_local_model_never_sees_codex(self):
        seen = []
        self.patch(model, "ask_json", lambda talk, schema: seen.append(str(talk) + str(schema)) or {
            "why": "", "action": "finish", "args": {"summary": "ок"}})
        agent.run("цель", agent.Screen(say=lambda _: None, ask=lambda _: True), "человек")
        self.assertNotIn("codex", seen[0].lower())

    def test_codex_key(self):
        """Негодный ключ не принимаем, а прежний от этого не страдает."""
        good = "k" * 20
        for url, name, key in (("http://a.b", "m", good), ("https://a.b", "m", "k k"), ("https://a.b", "m\n[x]", good)):
            with self.assertRaises(TropoError):
                codex.connect(url, name, key)
        talk = self.patch(codex, "_talk", mock.Mock(return_value=(True, "OK")))
        codex.connect("https://a.b/v1", "m-1", "k" * 20)
        self.assertEqual(codex.about(), {"url": "https://a.b/v1", "model": "m-1"})
        self.assertEqual(codex.KEY.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("k" * 20, codex.CONFIG.read_text())
        talk.return_value = (False, "401")
        with self.assertRaises(TropoError):
            codex.connect("https://c.d/v1", "m-2", "z" * 20)
        self.assertEqual((codex.about()["url"], "k" * 20 in codex.KEY.read_text()), ("https://a.b/v1", True))
        codex.forget()
        self.assertFalse(codex.KEY.exists())

    def test_service_cannot_echo_the_key(self):
        """Сервис повторил негодный ключ в ответе: ни на экран, ни в журнал он не попадает."""
        key = "sk-" + "k" * 20
        fake = TMP / "codex-says"
        for said in ("echo '{\"type\": \"error\", \"message\": \"401 bad key %s\"}'", "echo 'panic: %s' >&2"):
            fake.write_text(f"#!/bin/sh\n{said % key}\nexit 1\n")
            fake.chmod(0o755)
            self.patch(codex, "_box", lambda *_: [])
            self.patch(codex, "PROGRAM", str(fake))
            with self.subTest(said), self.assertRaises(TropoError) as e:
                codex.connect("https://a.b/v1", "", key)
            self.assertIn("…", str(e.exception))
            self.assertNotIn(key, str(e.exception))
            self.assertFalse(codex.KEY.exists())

    def test_codex_command_gets_the_key(self):
        """Обычный codex берёт тот же ключ, чужие настройки целы, своё подключение человека не трогаем."""
        home = TMP / "person/.codex"
        home.mkdir(parents=True)
        mine = '[tui]\nanimations = false\n'
        (home / "config.toml").write_text(mine)
        (home / ".env").write_text("OTHER=1\n")
        for key in ("k" * 20, "z" * 20):       # второй раз: ключ сменили, строки не двоятся
            self.assertTrue(codex.take(home, "https://a.b/v1", "m-1", key))
            conf = tomllib.loads((home / "config.toml").read_text())
            self.assertEqual((conf["model"], conf["model_provider"], conf["tui"]), ("m-1", "own", {"animations": False}))
            self.assertEqual((home / ".env").read_text(), f"OTHER=1\n{codex.VAR}={key}\n")
        self.assertEqual({(home / n).stat().st_mode & 0o777 for n in ("config.toml", ".env")}, {0o600})
        codex.drop(home)
        self.assertEqual(((home / "config.toml").read_text().strip(), (home / ".env").read_text()), (mine.strip(), "OTHER=1\n"))
        (home / "auth.json").write_text("{}")
        self.assertFalse(codex.take(home, "https://a.b/v1", "m-1", "k" * 20))
        self.assertNotIn(codex.VAR, (home / ".env").read_text())

    def test_back_to_step(self):
        """Вернуться к шагу: всё, что после него, отменяется с конца, сам шаг остаётся."""
        ids = []
        for _ in range(3):
            self.health = [health.Health(), health.Health()]
            ids.append(self.go().id)
        self.log.clear()
        self.assertEqual(len(engine.back_to(ids[0])), 2)
        self.assertEqual([x for x in self.log if x.startswith("revert")], ["revert 14..15", "revert 12..13"])
        self.assertEqual([journal.get(i)["status"] for i in ids], ["done", "undone", "undone"])
        self.assertEqual(engine.back_to(ids[0]), [])

    def test_window_hears_and_answers(self):
        """Окно получает каждое событие строкой JSON, а молчание человека это «нет»."""
        for typed, want in (("да\n", True), ("нет\n", False), ("", False)):
            out = io.StringIO()
            with mock.patch("sys.stdin", io.StringIO(typed)), mock.patch("sys.stdout", out):
                screen = cli.lines_screen(True)
                screen.say("  смотрю")
                self.assertEqual(screen.ask("\n  Хочу"), want)
            self.assertEqual([json.loads(x) for x in out.getvalue().splitlines()], [{"say": "смотрю"}, {"ask": "Хочу"}])
        self.assertIsNone(cli.lines_screen(False).ask)

    def test_agent_without_human_only_offers(self):
        """Запрещённого без человека нет в меню, а в конце его можно только предложить."""
        asked = []
        answers = iter([{"why": "надо", "action": "disable_unit", "args": {"unit": "cups"}},
                        {"why": "", "action": "finish", "args": {"summary": "не вышло"}},
                        {"why": "", "action": "finish", "args": {"summary": "не вышло"}},
                        {"why": "надо", "action": "disable_unit", "args": {"unit": "cups"}}])
        self.patch(model, "ask_json", lambda _, schema: asked.append(schema) or next(answers))
        r = agent.run("цель", agent.Screen(say=lambda _: None), "агент", left=lambda: "down")
        self.assertEqual((r.changes, len(r.offers), r.summary, r.solved), ([], 1, "не вышло", False))
        self.assertEqual(self.log, [])
        self.assertEqual(journal.get(r.offers[0])["status"], "offered")
        self.assertNotIn("disable_unit", asked[0]["properties"]["action"]["enum"])

    def test_weak_model_only_looks_and_answers(self):
        """repair = false: ни действий, ни предложений, ни кнопки «Делай», даже если нейросеть всё равно их просит."""
        stop = agent.Screen(say=lambda _: None, ask=lambda _: self.fail("спросил"))
        for screen, allowed in ((stop, None),
                                (agent.Screen(say=lambda _: None), None),
                                (agent.Screen(say=lambda _: None), frozenset(("install_package", "find_package")))):
            with self.subTest(allowed=allowed, ask=screen.ask):
                asked = []
                answers = iter([{"why": "надо", "action": "install_package", "args": {"package": "gnome-nettool"}},
                                {"why": "", "action": "finish", "args": {"summary": "занят процессор"}}])
                self.patch(model, "only_talks", lambda: True)
                self.patch(model, "ask_json", lambda _, schema, got=answers, log=asked: log.append(schema) or next(got))
                r = agent.run("почему тормозит", screen, "человек", allowed=allowed)
                self.assertEqual((r.changes, r.offers, self.log), ([], [], []))
                self.assertEqual(r.summary, f"занят процессор {agent.WEAK}")
                self.assertTrue(r.answered)
                names = {n for schema in asked for n in schema["properties"]["action"]["enum"]} & set(actions.ALL)
                self.assertFalse([n for n in names if actions.ALL[n].change])

    def test_key_runs_out_and_weak_model_takes_over(self):
        """Начал сильный сервис, продолжила слабая местная: с этого ответа менять уже нельзя."""
        self.patch(model, "only_talks", lambda: False)
        turns = iter([(False, {"why": "", "action": "failed_units", "args": {}}),
                      (True, {"why": "надо", "action": "restart_unit", "args": {"unit": "x"}}),
                      (True, {"why": "", "action": "finish", "args": {"summary": "не знаю"}})])

        def ask(*_):
            model._spoke["weak"], got = next(turns)
            return got

        self.addCleanup(model._spoke.update, weak=False)
        self.patch(model, "ask_json", ask)
        r = agent.run("цель", agent.Screen(say=lambda _: None, ask=lambda _: self.fail("спросил")), "человек")
        self.assertEqual((r.changes, r.offers, self.log), ([], [], []))
        self.assertIn(agent.WEAK, r.summary)

    def test_weak_model_does_not_stop_known_repairs(self):
        self.patch(model, "only_talks", lambda: True)
        self.patch(model, "ask_json", lambda *_: self.fail("нейросеть не нужна"))
        problem = known.Problem("служба печати выключена", "печать", (("enable_unit", {"unit": "cups.socket"}),))
        self.patch(known, "scan", lambda *_: [problem])
        self.patch(engine, "apply", lambda *_, **__: engine.Outcome(5, True, ""))
        self.patch(actions, "proven", lambda _: True)
        r = agent.request("почини принтер", agent.Screen(say=lambda _: None, ask=lambda _: True))
        self.assertEqual((r.changes, r.solved), ([5], True))

    def test_who_is_weak(self):
        for name, provider, want in (("qwen3.5:0.8b", "ollama", True), ("qwen3.5:4b", "ollama", False),
                                     ("своя", "ollama", False), ("qwen3.5:0.8b", "openai", False)):
            conf = {"model": {"provider": provider, "name": name, "url": ""}}
            with self.subTest(name=name, provider=provider), mock.patch.object(model, "load_config", return_value=conf):
                self.assertEqual(model.only_talks(), want)

    def test_download_shows_progress(self):
        """Ollama говорит о частях по очереди. Доля считается от всего размера, иначе первая же мелочь дала бы 100%."""
        self.addCleanup(model.CHOSEN.unlink, missing_ok=True)
        self.addCleanup(model.LOADING.unlink, missing_ok=True)
        seen = []
        rows = [{"status": "pulling manifest"}] + [
            {"digest": d, "total": t, "completed": c} for d, t, c in
            (("a", 1000000000, 0), ("a", 1000000000, 650000000), ("a", 1000000000, 1000000000), ("b", 300000000, 300000000))]
        rows.append({"status": "success"})

        class Answer(list):
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def __iter__(self):
                for row in rows:
                    yield json.dumps(row).encode()
                    seen.append(model.progress())

        self.patch(model, "_post", lambda *_: Answer())
        model.pull("qwen3.5:0.8b", lambda _: None)
        self.assertEqual(seen, ["", "0% из 1,3 ГБ", "50% из 1,3 ГБ", "76% из 1,3 ГБ", "99% из 1,3 ГБ"])
        self.assertEqual((model.progress(), model.LOADING.exists()), ("", False))

    def test_ask_mode_offers_a_fix_and_touches_nothing(self):
        answers = iter([{"why": "", "action": "finish", "args": {"summary": "причина"}},
                        {"why": "надо", "action": "restart_unit", "args": {"unit": "x"}}])
        self.patch(model, "ask_json", lambda *_: next(answers))
        r = agent.run("цель", agent.Screen(say=lambda _: None), "агент", look_only=True, left=lambda: "down", unit="x")
        self.assertEqual((len(r.offers), r.changes, self.log), (1, [], []))
        self.assertTrue(engine.accept(r.offers[0]).ok)

    def test_agent_acts_and_human_can_refuse(self):
        script = [{"why": "надо", "action": "restart_unit", "args": {"unit": "x"}},
                  {"why": "", "action": "finish", "args": {"summary": "ок"}}]
        for reply, ran in ((None, True), (lambda _: True, True), (lambda _: False, False)):
            with self.subTest(ran=ran):
                self.log.clear()
                self.health = [health.Health(), health.Health()]
                answers = iter([dict(x) for x in script])
                self.patch(model, "ask_json", lambda *_, a=answers: next(a))
                r = agent.run("цель", agent.Screen(say=lambda _: None, ask=reply), "агент")
                self.assertEqual("run" in self.log, ran)
                self.assertEqual(bool(r.changes), ran)

    def test_last_step_sums_up(self):
        """Шаги кончились: агент подводит итог сам, а при человеке шагов вдвое больше."""
        for ask, steps in ((None, 3), (lambda _: True, 6)):
            asked = []

            def answer(talk, _, asked=asked):
                asked.append(talk[-1]["content"])
                if "last step" in asked[-1]:
                    return {"why": "", "action": "finish", "args": {"summary": "сделал половину"}}
                return {"why": "", "action": "unit_log", "args": {"unit": f"x{len(asked)}"}}
            self.patch(model, "ask_json", answer)
            self.patch(agent, "load_config", lambda: {"agent": {"max_steps": 3}})
            with self.subTest(steps):
                r = agent.run("цель", agent.Screen(say=lambda _: None, ask=ask), "человек")
                self.assertEqual((r.summary, len(asked)), ("сделал половину", steps))
                self.assertEqual(sum("last step" in x for x in asked), 1)

    def test_put_back_is_said(self):
        """Шаг вернулся назад, а нейросеть хвастается: итог дописывает правду сам. Вышло со второго раза, молчим."""
        for results, tail in (([False], " Не прижилось, вернул назад: "), ([False, True], "")):
            with self.subTest(results):
                done = iter([mock.Mock(ok=ok, id=n, text="") for n, ok in enumerate(results)])
                units = ["x", "x.service"][:len(results)]
                turns = iter([*({"why": "", "action": "restart_unit", "args": {"unit": u}} for u in units),
                              {"why": "", "action": "finish", "args": {"summary": "Включил."}}])
                self.patch(model, "ask_json", mock.Mock(side_effect=turns))
                self.patch(agent.engine, "apply", mock.Mock(side_effect=done))
                r = agent.run("цель", agent.Screen(say=lambda _: None, ask=lambda _: True), "человек")
                self.assertEqual(r.summary.startswith("Включил." + tail), True, r.summary)
                self.assertEqual(bool(r.back), bool(tail))

    def test_word_of_model_is_not_proof(self):
        """Нейросеть говорит «готово», а служба лежит: просим доделать и не верим второму разу."""
        for lies, solved in ((["down", "", ""], True), (["down", "down", "down"], False)):
            with self.subTest(solved=solved):
                state = iter(lies)
                heard = []
                self.patch(model, "ask_json", lambda talk, _, h=heard: h.append(talk[-1]["content"]) or {
                    "why": "", "action": "finish", "args": {"summary": "починил"}})
                r = agent.run("цель", agent.Screen(say=lambda _: None), "агент", left=lambda s=state: next(s))
                self.assertEqual(r.solved, solved)
                self.assertTrue([h for h in heard if "Not finished yet. down" in h])

    def test_look_only_never_changes(self):
        answers = iter([{"why": "", "action": "restart_unit", "args": {"unit": "x"}},
                        {"why": "", "action": "finish", "args": {"summary": "ок"}}])
        self.patch(model, "ask_json", lambda *_: next(answers))
        agent.run("цель", agent.Screen(say=lambda _: None), "агент", look_only=True)
        self.assertEqual(self.log, [])

    def test_snapshots_from_inside_a_snapshot(self):
        """Живая проба 27.12: вошли в снимок из меню загрузки, snapper там не отвечает, описания пропадали."""
        from tropo import cli, snap
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        notes, asked = home / "snapshots", mock.Mock(return_value=False)
        for num, at, text in ((10, "2026-12-27 08:31:37", "before undo 1"), (2, "2026-12-27 08:22:50", "clean install"),
                              (3, "когда-то", "испорчен"), (4, "2026-12-27 08:30:00", "")):
            (notes / str(num)).mkdir(parents=True)
            (notes / str(num) / "info.xml").write_text(
                f"<?xml version='1.0'?><snapshot><type>single</type><num>{num}</num><date>{at}</date>"
                f"<description>{text}</description></snapshot>")
        (notes / "5").mkdir()
        (notes / "5/info.xml").write_text("<snapsh")
        self.patch(snap, "SNAPSHOTS", notes)
        self.patch(snap, "sh", lambda *a, **k: Done(1, "IO Error (query default id failed, subvolume is not a btrfs subvolume)."))
        self.patch(cli, "root", mock.Mock())
        self.assertEqual([(s["num"], s["text"]) for s in snap.listing()],
                         [("2", "clean install"), ("4", ""), ("10", "before undo 1")])
        self.assertRegex(snap.listing()[0]["date"], r"^2026-12-2\d \d\d:\d\d:50$")
        self.patch(cli, "yes", asked)
        for num, words in ((2, "к снимку 2 (чистая установка)."), (10, "к снимку 10 (перед отменой изменения 1)."),
                           (4, "к снимку 4.")):
            cli.cmd_rollback(mock.Mock(snapshot=num, yes=False, lines=False))
            self.assertIn(words, asked.call_args[0][0])
        self.patch(snap, "SNAPSHOTS", home / "нет")
        self.assertEqual(snap.listing(), [])

    def test_rollback_marks_journal(self):
        r = self.go()
        journal.set_tweak("zram", "done", r.id)
        journal.rolled_back(10)
        self.assertEqual(journal.get(r.id)["status"], "undone")
        self.assertEqual(journal.tweak_status(), {"zram": "undone"})


    def test_new_unit_is_stopped_before_files_go(self):
        self.fake.answers["systemctl is-active"] = Done(3, "inactive")
        self.go()
        self.fake.calls.clear()
        self.patch(snap, "revert", lambda *_: self.fake.calls.append("revert"))
        self.patch(snap, "exists", lambda _: True)
        engine.undo(None)
        self.assertLess(self.fake.calls.index("systemctl stop x.service"), self.fake.calls.index("revert"))
        self.assertNotIn("systemctl restart x.service", self.fake.calls)


class Rollback(Base):
    def test_unbootable_snapshot_is_refused(self):
        self.patch(snap, "SNAPSHOTS", TMP / "snaps")
        root = TMP / "snaps/5/snapshot"
        (root / "boot/grub").mkdir(parents=True, exist_ok=True)
        (root / "etc").mkdir(exist_ok=True)
        for f in snap.NEEDED[1:]:
            (root / f).touch()
        with self.assertRaisesRegex(TropoError, "grub.cfg"):
            snap.rollback(5)
        self.assertEqual(self.fake.calls, [])

    def test_system_is_never_without_root(self):
        """Снимок и система меняются именами разом. Не вышло: система на месте, копия убрана."""
        top = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.patch(snap, "TOP", top)
        self.patch(snap, "SNAPSHOTS", top / "none")
        self.patch(snap, "NEEDED", ())
        self.patch(snap, "exists", lambda _: True)
        self.patch(snap, "device", lambda: "/dev/x")

        def sh(*args, **_):
            if args[:3] == ("btrfs", "subvolume", "snapshot"):
                Path(args[4]).mkdir()
                (Path(args[4]) / "snapshot").touch()
            if args[:3] == ("btrfs", "subvolume", "delete"):
                (Path(args[3]) / "snapshot").unlink()
                Path(args[3]).rmdir()
            return Done(0, "")

        self.patch(snap, "sh", sh)
        (top / "@").mkdir()
        (top / "@/now").touch()
        with mock.patch.object(snap, "swap", side_effect=OSError(22, "нельзя")), self.assertRaisesRegex(TropoError, "как было"):
            snap.rollback(5)
        self.assertEqual([str(p.relative_to(top)) for p in top.rglob("*")], ["@", "@/now"])
        old = snap.rollback(5)
        self.assertTrue((top / "@/snapshot").exists() and (top / old / "now").exists())
        with self.assertRaises(OSError):
            snap.swap(top / "@", top / "нет такого")


class WayBack(Base):
    """Большое обновление оборвалось, ядра в /boot нет: меню само ведёт в снимок, оттуда система возвращается сама."""

    MENU = """set default="0"
menuentry 'Tropoklad OS Linux' --class os $menuentry_id_option 'gnulinux-simple-1' {
\tload_video
\tinsmod btrfs
\tsearch --no-floppy --fs-uuid --set=root 1-2
\techo\t'Loading Linux linux ...'
\tlinux\t/@/boot/vmlinuz-linux root=UUID=1-2 rw rootflags=subvol=@  loglevel=3 quiet
\tinitrd\t/@/boot/amd-ucode.img /@/boot/initramfs-linux.img
}
submenu 'Advanced' {
\tmenuentry 'x' {
\t}
}
"""

    def setUp(self):
        super().setUp()
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.patch(snap, "GRUB", self.dir / "boot/grub")
        self.patch(snap, "SNAPSHOTS", self.dir / "snapshots")
        self.patch(snap, "TOP", self.dir / "top")
        self.patch(snap.os, "sync", lambda: None)
        self.patch(snap.forget_way, "__defaults__", (self.dir,))
        for root in (self.dir / "snapshots/7/snapshot", self.dir):
            (root / "boot/grub").mkdir(parents=True)
            (root / "etc").mkdir()
            (root / "boot/grub/grub.cfg").write_text(self.MENU)
            for name in ("boot/vmlinuz-linux", "boot/initramfs-linux.img", "boot/amd-ucode.img", "etc/fstab"):
                (root / name).touch()
        self.cfg = self.dir / "boot/grub/custom.cfg"

    def test_entry_is_the_usual_one_from_the_snapshot(self):
        self.assertTrue(snap.way_back(7))
        text = self.cfg.read_text()
        self.assertIn("\tlinux\t/@snapshots/7/snapshot/boot/vmlinuz-linux root=UUID=1-2 rw "
                      "rootflags=subvol=@snapshots/7/snapshot  loglevel=3 quiet "
                      "systemd.unit=multi-user.target tropo.back=7\n", text)
        self.assertIn("\tinitrd\t/@snapshots/7/snapshot/boot/amd-ucode.img "
                      "/@snapshots/7/snapshot/boot/initramfs-linux.img\n}\n"
                      "set default=tropo-back\n", text)
        self.assertNotIn("/@/", text)
        self.assertTrue(snap.way_back(7))                           # второй раз не удваиваем
        self.assertEqual(self.cfg.read_text(), text)
        self.assertTrue(snap.forget_way())
        self.assertFalse(self.cfg.exists())
        self.assertTrue(snap.forget_way())

    def test_own_menu_of_the_person_stays(self):
        self.cfg.write_text("menuentry 'Windows' {\n\tchainloader +1\n}\n")
        mine = self.cfg.read_text()
        snap.way_back(7)
        self.assertTrue(self.cfg.read_text().startswith(mine))
        snap.forget_way()
        self.assertEqual(self.cfg.read_text(), mine)

    def test_strange_menu_gets_no_entry(self):
        """Не уверены, что пункт загрузится: лучше никакого, чем сломанный и по умолчанию."""
        for menu in ("", self.MENU.replace("subvol=@ ", "subvol=root "), self.MENU.replace("/@/boot", "/boot"),
                     self.MENU.replace("amd-ucode", "intel-ucode")):
            with self.subTest(menu):
                (self.dir / "boot/grub/grub.cfg").write_text(menu)
                self.assertFalse(snap.way_back(7))
                self.assertFalse(self.cfg.exists())
        (self.dir / "boot/grub/grub.cfg").unlink()
        self.assertFalse(snap.way_back(7))

    def lost(self, *, undoing=""):
        """Питание пропало, компьютер включили, меню привело в снимок 7."""
        self.patch(snap, "booted", lambda: True)
        self.patch(snap, "came_back", lambda: 7)
        self.patch(upgrade, "sh", self.fake)
        self.patch(upgrade, "SCREEN", self.dir / "tty")
        self.patch(upgrade.time, "sleep", lambda _: None)
        self.fake.answers["findmnt"] = Done(0, "/dev/vda3[/@snapshots]\n")
        top = self.dir / "top"

        def btrfs(*cmd, **_):
            if cmd[:3] == ("btrfs", "subvolume", "snapshot"):       # в снимок пункт меню мог попасть вместе с системой
                (Path(cmd[4]) / "boot/grub").mkdir(parents=True)
                (Path(cmd[4]) / "boot/grub/custom.cfg").write_text("# tropo: way back\nx\n# tropo: end\n")
                (Path(cmd[4]) / "snapshot").touch()
            return self.fake(*cmd)
        self.patch(snap, "sh", btrfs)
        (top / "@/boot/grub").mkdir(parents=True)
        (top / "@/boot/grub/custom.cfg").write_text("# tropo: way back\nx\n# tropo: end\n")
        upgrade.begin(undoing)
        with redirect_stdout(io.StringIO()):
            upgrade.after_boot()
        return top

    def test_system_comes_back_by_itself(self):
        cid = journal.add("тест", "обновить", "", [("update_system", {})], 7, "started")
        top = self.lost()
        self.assertEqual(journal.get(cid)["status"], "reverted")
        self.assertFalse(upgrade.mark("unfinished").exists())
        self.assertEqual(self.fake.calls[-1], "systemctl reboot")
        self.assertFalse((top / "@/boot/grub/custom.cfg").exists())             # иначе ходили бы по кругу
        old, = (p for p in top.iterdir() if p.name != "@")
        self.assertRegex(old.name, "^@old-")
        self.assertTrue((top / "@/snapshot").exists() and not (old / "snapshot").exists())
        self.assertIn("Питание пропало", (self.dir / "tty").read_text())
        self.patch(cli.upgrade, "warning", lambda: None)
        with redirect_stdout(io.StringIO()) as out:
            cli.main(["brief"])
        self.assertIn("Прервалось, система осталась прежней: обновить", out.getvalue())

    def test_interrupted_undo_starts_again(self):
        cid = journal.add("тест", "обновить", "", [("update_system", {})], 5, "done")
        self.lost(undoing=cid)
        self.assertEqual((journal.get(cid)["status"], upgrade.mark("unfinished").read_text()), ("done", str(cid)))
        self.assertEqual(self.fake.calls[-1], "systemctl reboot")

    def test_nothing_to_return(self):
        """Обновление закончилось, а пункт меню остался: систему не трогаем, убираем пункт и грузимся как обычно."""
        cid = journal.add("тест", "обновить", "", [("update_system", {})], 7, "done")
        top = self.lost()
        self.assertEqual(journal.get(cid)["status"], "done")
        self.assertFalse((top / "@/boot/grub/custom.cfg").exists())
        self.assertFalse([p for p in top.iterdir() if p.name.startswith("@old-")])
        self.assertEqual(self.fake.calls[-1], "systemctl reboot")

    def test_failed_return_does_not_loop(self):
        journal.add("тест", "обновить", "", [("update_system", {})], 7, "started")
        self.patch(snap, "rollback", mock.Mock(side_effect=TropoError("нет места")))
        self.lost()
        self.assertNotIn("systemctl reboot", self.fake.calls)
        self.assertEqual(self.fake.calls[-1], "systemctl start --no-block graphical.target")
        self.assertIn("нет места", (self.dir / "tty").read_text())

    def test_changes_in_a_snapshot_are_refused(self):
        self.patch(snap, "booted", lambda: True)
        cid = journal.add("тест", "x", "", [("restart_unit", {"unit": "x"})], 7, "started")
        for change in (lambda: engine.apply([("restart_unit", {"unit": "x"})], "", "", "тест"), lambda: engine.undo(cid),
                       lambda: engine.recover(cid)):
            with self.assertRaisesRegex(TropoError, "загружен в снимок"):
                change()
        self.assertEqual(journal.get(cid)["status"], "started")

    def test_entry_lives_exactly_as_long_as_the_danger(self):
        """Есть, пока ставятся пакеты, пока возвращаются файлы и пока не записано, чем кончилось. Убери раньше записи:
        после рывка загрузилось бы новое ядро, а файлы вернулись бы старые, без модулей к нему."""
        seen = []
        look = lambda what: seen.append((what, self.cfg.exists()))  # noqa: E731
        for name, num in (("pre", 7), ("single", 7), ("post", 8)):
            self.patch(snap, name, lambda *_, n=name, num=num: look(n) or num)
        self.patch(snap, "revert", lambda *_: look("revert"))
        finish = journal.finish

        def record(cid, status, *a, **kw):
            if status == "done":
                look("done")
            finish(cid, status, *a, **kw)
        self.patch(journal, "finish", record)
        self.patch(health, "probe", health.Health)
        self.patch(upgrade, "mark", lambda name="": self.dir / (name or "after"))
        act = ALL["update_self"]
        for ok in (True, False):
            run = lambda _, ok=ok: look("run") or Result(ok, "")  # noqa: E731
            fake = type(act)(act.name, act.help, act.params, act.check, run, act.say, True, True)
            with mock.patch.dict(ALL, {"update_self": fake}):
                done = engine.apply([("update_self", {})], "", "", "тест")
            self.assertEqual((done.ok, self.cfg.exists()), (ok, False))
            if ok:
                engine.undo(done.id)
                self.assertFalse(self.cfg.exists())
        self.assertEqual(seen, [("pre", False), ("run", True), ("post", True), ("done", True),
                                ("single", False), ("revert", True),
                                ("pre", False), ("run", True), ("post", True), ("revert", True)])


class Health(Base):
    def test_worse(self):
        a = health.Health(failed=frozenset({"old"}), free_gb=20)
        self.assertEqual(health.worse(a, a), [])
        b = health.Health(failed=frozenset({"old", "new"}), network=False, dns=False, packages_ok=False, free_gb=.1)
        self.assertEqual(len(health.worse(a, b)), 4)

    def test_silent_systemd_is_not_a_failed_unit(self):
        """systemd перечитывал себя и промолчал: хорошее изменение из-за этого не откатываем."""
        silent, late = Done(1, "Failed to connect to bus: Connection refused\n"), Done(124, "\nsystemctl: не уложилась в 60 с")
        naps, fell = self.patch(health.time, "sleep", mock.Mock()), Done(0, "a.service loaded failed failed A\n")
        for answers, want in (([silent, Done(0, "")], []), ([late, silent, fell], ["a.service"]),
                              ([silent] * 3, ["systemd"])):
            with self.subTest(want=want):
                self.patch(health, "sh", mock.Mock(side_effect=answers))
                self.assertEqual(health.failed_units(), want)
        self.assertLessEqual(sum(c.args[0] for c in naps.call_args_list), 15)


class Model(Base):
    def test_waiting_until_model_is_here(self):
        self.patch(model, "CHOSEN", TMP / "chosen")
        self.assertTrue(model.waiting())
        base.write_atomic(model.CHOSEN, "qwen3.5:4b\n")
        self.assertFalse(model.waiting())
        model.CHOSEN.unlink()
        base.write_atomic(base.ETC / "agent.toml", '[model]\nname = "своя"\n')
        self.assertFalse(model.waiting())

    def test_nothing_is_downloaded_without_consent(self):
        """Мобильный интернет: гигабайты без спроса не простят. Качаем, только когда человек увидел размер и согласился."""
        self.patch(model, "CHOSEN", TMP / "chosen")
        self.patch(model, "AGREED", TMP / "agreed")
        self.patch(model, "memory_gb", lambda: (4, 0))
        self.patch(cli, "root", lambda: None)
        pull = mock.Mock()
        self.patch(model, "pull", pull)
        start = mock.Mock(return_value=Done(0, ""))
        self.patch(base, "sh", start)

        def run(*words, answer=""):
            self.patch(sys, "stdin", io.StringIO(answer))
            with redirect_stdout(io.StringIO()) as out:
                cli.main(["model", *words])
            return out.getvalue()
        self.assertEqual((model.offer(), model.waiting(), model.loading()), ("1,3 ГБ", True, False))
        for answer in ("н\n", "\n", ""):
            said = run("auto", answer=answer)
            self.assertIn("1,3 ГБ", said)
            self.assertIn("Не качаю", said)
        pull.assert_not_called()
        self.assertFalse(model.AGREED.exists())
        run("auto", "--background")                                 # кнопка в окне: размер написан на ней
        start.assert_called_once_with("systemctl", "start", "--no-block", "tropo-setup.service")
        pull.assert_not_called()
        self.assertEqual((model.offer(), model.loading()), ("", True))
        model.AGREED.unlink()
        run("auto", answer="д\n")
        self.assertEqual(pull.call_args.args[0], "qwen3.5:0.8b")
        self.assertTrue(model.AGREED.exists())                      # прервётся: служба продолжит после перезагрузки

    def test_service_waits_for_consent(self):
        src = REPO / "src"
        unit = (src / "systemd/tropo-setup.service").read_text()
        self.assertIn("ConditionPathExists=/var/lib/tropo/model-agreed\n", unit)
        self.assertEqual(str(model.AGREED).removeprefix(str(base.STATE)), "/model-agreed")
        for row in tomllib.loads((src / "share/models.toml").read_text())["model"]:
            self.assertGreater(row["gb"], 1, row["name"])

    def test_pick(self):
        for ram, vram, want in ((62, 17.2, "qwen3.5:9b"), (64, 25.7, "qwen3.8:27b"), (16.5, 0, "qwen3.5:4b"),
                                (7.8, 0, "qwen3.5:2b"), (6.2, 0, "qwen3.5:0.8b"), (4, 0, "qwen3.5:0.8b"), (8, 8.6, "qwen3.5:9b")):
            with self.subTest(ram=ram, vram=vram):
                self.assertEqual(model.pick(ram, vram)["name"], want)

    def test_json_from_chatter(self):
        self.assertEqual(model._json('<think>{"a": 0}</think> Вот: {"a": {"b": 1}} готово'), {"a": {"b": 1}})
        self.assertIsNone(model._json("нет {тут ничего"))

    def test_asks_again(self):
        replies = iter(["не знаю", '{"why": "w"}', '{"why": "w", "action": "finish", "args": {}}'])
        self.patch(model, "chat", lambda *_: next(replies))
        self.assertEqual(model.ask_json([], agent._schema(["x"]))["action"], "finish")


class Pc(Base):
    card = '{} "VGA compatible controller [0300]" "{}" "{}" -r01 "" ""\n'
    nvidia = card.format("01:00.0", "NVIDIA Corporation [10de]", "AD103 [GeForce RTX 4080] [2704]")
    intel = card.format("00:02.0", "Intel Corporation [8086]", "CometLake-U GT2 [UHD Graphics] [9b41]")
    virtio = card.format("00:01.0", "Red Hat, Inc. [1af4]", "Virtio 1.0 GPU [1050]")

    def about(self, cpu="", cards="", ram=16.0, vram=0.0):
        (TMP / "cpuinfo").write_text(cpu)
        self.patch(pc, "CPUINFO", TMP / "cpuinfo")
        self.patch(pc, "sh", Fake(lspci=cards if isinstance(cards, Done) else Done(0, cards)))
        self.patch(model, "memory_gb", lambda: (ram, vram))
        got = pc.about()
        return {p["id"]: (p["said"], p.get("more", "")) for p in got["parts"]}, {p["id"]: p for p in got["able"]}

    def test_processor(self):
        core = "processor\t: {0}\nmodel name\t: {1}\nphysical id\t: 0\ncore id\t\t: {2}\n\n"
        for raw, want in (("11th Gen Intel(R) Core(TM) i5-1135G7 @ 2.40GHz", "Intel Core i5-1135G7"),
                          ("Intel(R) Core(TM) i5-8250U CPU @ 1.60GHz", "Intel Core i5-8250U"),
                          ("AMD Ryzen 9 5950X 16-Core Processor", "AMD Ryzen 9 5950X"),
                          ("AMD Ryzen 7 5800H with Radeon Graphics", "AMD Ryzen 7 5800H"),
                          ("QEMU Virtual CPU version 2.5+", "QEMU Virtual CPU version 2.5+")):
            with self.subTest(raw):
                parts, _ = self.about("".join(core.format(i, raw, i // 2) for i in range(4)))
                self.assertEqual(parts["cpu"], (want, "2 ядра, 4 потока"))

    def test_strange_processor(self):
        """Имени нет или ядро его не знает: так и говорим, а не падаем."""
        for text, more in (("", ""), ("processor\t: 0\nmodel name\t: unknown\n", "1 поток"),
                           ("processor\t: 0\nmodel name\t:\nflags\t\t: fpu\n", "1 поток"), ("\x00мусор", "")):
            with self.subTest(text):
                self.assertEqual(self.about(text)[0]["cpu"], (pc.UNKNOWN, more))

    def test_video_card(self):
        for cards, vram, want in (
                ("", 0, ("нет", "")), (Done(127, "lspci: нет такой программы"), 0, (pc.UNKNOWN, "")),
                (self.nvidia, 17.17, ("NVIDIA GeForce RTX 4080", "своя память 16 ГБ")),
                (self.nvidia, 0, ("NVIDIA GeForce RTX 4080", f"сколько у неё памяти, {pc.UNKNOWN}")),
                (self.intel, 0, ("Intel UHD Graphics", "встроенная, своей памяти нет")),
                (self.intel + self.nvidia, 17.17,
                 ("Intel UHD Graphics, NVIDIA GeForce RTX 4080", "своя память 16 ГБ у самой большой")),
                (self.virtio, 0, ("ненастоящая", "это виртуальная машина"))):
            with self.subTest(want):
                self.assertEqual(self.about(cards=cards, vram=vram)[0]["gpu"], want)

    def test_what_will_work(self):
        """Модель выбирает model.pick, а Codex годится всегда."""
        for ram, vram, where, good in ((64, 17.2, "на видеокарте", True), (16.5, 0, "на процессоре", True),
                                       (4, 0, "на процессоре", False)):
            with self.subTest(ram=ram, vram=vram):
                _, able = self.about(ram=ram, vram=vram)
                self.assertIn(model.pick(ram, vram)["name"], able["local"]["said"])
                self.assertIn(where, able["local"]["said"])
                self.assertEqual((able["local"]["good"], able["codex"]["good"]), (good, True))

    def test_command(self):
        """Окно читает то же, что видит человек. Прав root не просим."""
        self.about("processor\t: 0\n")
        self.patch(cli, "root", mock.Mock(side_effect=AssertionError))
        out = {}
        for args in (["pc"], ["pc", "--json"]):
            with mock.patch("sys.stdout", io.StringIO()) as said:
                self.assertEqual(cli.main(args), 0)
            out[len(args)] = said.getvalue()
        for part in json.loads(out[2])["parts"]:
            self.assertIn(part["said"], out[1])


class Proven(unittest.TestCase):
    def ask(self, steps, answers):
        from tropo import actions
        with mock.patch.object(actions, "sh", side_effect=lambda *c, **_: Done(*answers.get(c[1], (0, "")))):
            return actions.proven(steps)

    def test_package(self):
        steps = [("install_package", {"package": "htop"})]
        self.assertTrue(self.ask(steps, {}))
        self.assertFalse(self.ask(steps, {"-Q": (1, "error: package 'htop' was not found")}))

    def test_unit(self):
        steps = [("enable_unit", {"unit": "cups.service"})]
        for state, enabled, right in (("ActiveState=active", 0, True), ("ActiveState=active", 1, False),
                                      ("ActiveState=failed\nResult=exit-code", 0, False),
                                      ("ActiveState=inactive\nResult=success\nType=notify\nTriggeredBy=cups.socket", 0, True),
                                      ("ActiveState=inactive\nResult=success\nType=notify\nTriggeredBy=", 0, False)):
            with self.subTest(state):
                self.assertIs(self.ask(steps, {"show": (0, state), "is-enabled": (enabled, "")}), right)

    def test_nothing_to_check(self):
        self.assertIsNone(self.ask([("update_system", {})], {}))


class Words(unittest.TestCase):
    def test_service_in_plain_words(self):
        from tropo.actions import describe, service
        cups = {"unit": "cups.service"}
        self.assertEqual(describe("enable_unit", cups), "включить службу печати (cups.service)")
        self.assertEqual(describe("disable_unit", {"unit": "cups.socket"}, tech=False), "выключить службу печати")
        self.assertEqual(describe("restart_unit", {"unit": "my.service"}), "перезапустить my.service")
        self.assertEqual(describe("unit_log", cups, tech=False), "журнал службы печати")
        self.assertEqual(describe("restore_file", {"path": "/etc/a", **cups}), "вернуть прежний /etc/a из снимка")
        self.assertEqual((service("NetworkManager"), service("bluetooth.target"), service("")), ("сети", "", ""))


class Masked(unittest.TestCase):
    def enable(self, *answers):
        from tropo import actions
        from tropo.base import Done
        with mock.patch.object(actions, "sh", side_effect=[Done(*x) for x in answers]) as sh:
            return actions.ALL["enable_unit"].run({"unit": "cups.service"}), [c.args[1:] for c in sh.call_args_list]

    def test_enable_unmasks_only_named(self):
        got, calls = self.enable(
            (1, "Failed to enable unit: Unit /etc/systemd/system/cups.service is masked\n"), (0, ""),
            (1, "Failed to enable unit: Unit /etc/systemd/system/cups.socket is masked\n"), (0, ""), (0, ""))
        self.assertTrue(got.ok)
        self.assertEqual([c for c in calls if c[0] == "unmask"], [("unmask", "cups.service"), ("unmask", "cups.socket")])

    def test_other_failure_stays(self):
        got, calls = self.enable((1, "Unit cups.service not found."))
        self.assertFalse(got.ok)
        self.assertEqual(len(calls), 1)


class Window(unittest.TestCase):
    """Сценарий окна по-настоящему, только вместо pkexec заглушка: она помнит, что ей передали."""
    key = "TK-ABCD-EFGH-JKLM-NP23"

    def setUp(self):
        self.run_dir = Path(tempfile.mkdtemp(dir=TMP))
        self.dir = self.run_dir / "tropo-window"
        self.dir.mkdir()
        fake = self.run_dir / "pkexec"
        fake.write_text('#!/bin/bash\necho "$@" > "$XDG_RUNTIME_DIR/args"\nread -r key\n'
                        'printf %s "$key" > "$XDG_RUNTIME_DIR/got"\necho \'{"end": "ок"}\'\necho беда >&2\nexit 1\n')
        fake.chmod(0o755)
        self.env = {**os.environ, "XDG_RUNTIME_DIR": str(self.run_dir), "PATH": f"{self.run_dir}:{os.environ['PATH']}"}

    def window(self, *args):
        return subprocess.run([REPO / "src/lib/window", *args], env=self.env, capture_output=True, text=True, check=False)

    def test_crew_stdin(self):
        payload = json.dumps('- "почини"\nсеть', ensure_ascii=False)
        (self.dir / "request").write_text(payload + "\n")
        self.assertEqual(self.window("start", "crew", "--lines").returncode, 0)
        for _ in range(100):
            if '"over"' in self.window("read").stdout:
                break
            time.sleep(0.05)
        self.assertEqual((self.run_dir / "args").read_text(), "/usr/bin/tropo crew --lines\n")
        self.assertEqual((self.run_dir / "got").read_text(), payload)
        self.assertFalse((self.dir / "request").exists())

    def test_wish_is_not_in_the_command(self):
        payload = json.dumps("поставь obs, мой пароль qwerty-77", ensure_ascii=False)
        (self.dir / "key-5-1").write_text(payload + "\n")
        self.assertEqual(self.window("start", "key-5-1", "do", "--lines").returncode, 0)
        for _ in range(100):
            if '"over"' in self.window("read").stdout:
                break
            time.sleep(0.05)
        self.assertEqual((self.run_dir / "args").read_text(), "/usr/bin/tropo do --lines\n")
        self.assertEqual((self.run_dir / "got").read_text(), payload)
        # Терминал для обычного Codex: команда, которую увидят журнал и соседи, тоже без просьбы.
        konsole = self.run_dir / "konsole"
        konsole.write_text('#!/bin/bash\necho "$@" > "$XDG_RUNTIME_DIR/shown"\nshift 2\nexec "$@" </dev/null\n')
        konsole.chmod(0o755)
        (self.dir / "key-5-2").write_text(payload)
        self.window("terminal", "key-5-2", "do")
        self.assertEqual((self.run_dir / "args").read_text(), f"/usr/bin/tropo do --request-file {self.dir}/key-5-2\n")
        self.assertNotIn("qwerty", (self.run_dir / "shown").read_text())
        self.assertFalse((self.dir / "key-5-2").exists())       # человек передумал: просьбы больше нет нигде

    def test_closed_terminal_leaves_no_wish(self):
        """Спросили пароль, а человек закрыл терминал. Настоящие процессы и настоящий сигнал."""
        for name in ("pkexec", "sudo"):
            tool = self.run_dir / name
            tool.write_text('#!/bin/bash\necho "${@: -1}" > "$XDG_RUNTIME_DIR/asked"\nexec sleep 30\n')
            tool.chmod(0o755)
        (self.dir / "key-7-1").write_text(json.dumps("мой пароль"))
        inside = (f"import os, sys; sys.path.insert(0, {str(REPO / 'src')!r}); from tropo import cli; "
                  "os.geteuid = lambda: 1000; sys.exit(cli.main(['do', 'мой пароль']))")
        for command in ([REPO / "src/lib/window", "request", "key-7-1", "do"], [sys.executable, "-c", inside]):
            with self.subTest(command[1]):
                asked = self.run_dir / "asked"
                asked.unlink(missing_ok=True)
                run = subprocess.Popen(command, env=self.env, start_new_session=True, stderr=subprocess.DEVNULL)
                self.addCleanup(run.wait)
                for _ in range(200):
                    if asked.is_file() and asked.read_text().strip():
                        break
                    time.sleep(0.05)
                file = Path(asked.read_text().strip())
                self.assertTrue(file.is_file())
                os.killpg(run.pid, signal.SIGHUP)
                self.assertNotEqual(run.wait(10), 0)
                self.assertFalse(file.exists())

    def test_key_goes_only_to_tropo(self):
        (self.dir / "key").write_text(self.key + "\n")
        self.assertEqual(self.window("start", "club").returncode, 0)
        for _ in range(100):
            if '"over"' in (said := self.window("read").stdout):
                break
            time.sleep(0.05)
        self.assertEqual([json.loads(x) for x in said.splitlines() if x[:1] == "{"][:3],
                         [{"running": True}, {"end": "ок"}, {"fail": 1}])
        self.assertEqual((self.run_dir / "got").read_text(), self.key)
        self.assertEqual((self.run_dir / "args").read_text(), "/usr/bin/tropo club\n")
        self.assertFalse((self.dir / "key").exists())
        self.assertEqual([p.name for p in self.dir.iterdir() if p.is_file() and self.key in p.read_text()], [])

    def test_pantry_input_is_private_to_one_window(self):
        payload = json.dumps({"key": self.key, "url": "https://example.org"})
        other = self.dir / "key-2-123"
        other.write_text("other")
        (self.dir / "key-1-123").write_text(payload + "\n")
        self.assertEqual(self.window("start", "key-1-123", "keys", "add", "--lines").returncode, 0)
        for _ in range(100):
            if '"over"' in (said := self.window("read").stdout):
                break
            time.sleep(0.05)
        self.assertEqual((self.run_dir / "args").read_text(), "/usr/bin/tropo keys add --lines\n")
        self.assertEqual((self.run_dir / "got").read_text(), payload)
        self.assertNotIn(self.key, said)
        self.assertFalse((self.dir / "key-1-123").exists())
        self.assertEqual(other.read_text(), "other")
        with (self.dir / "lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(self.window("start", other.name, "keys", "add", "--lines").returncode, 1)
        self.assertFalse(other.exists())

    def test_second_click_raises_the_window(self):
        """Окно уже открыто: второй щелчок поднимает его. Закрылось или KWin молчит: открывается новое."""
        opened = self.run_dir / "opened"
        for name, text in (("qml6", f'echo "$2" >> {opened}'), ("busctl", f"""echo "$*" >> {self.run_dir}/kwin
case "$*" in
*getWindowInfo*) echo '{{"data":[{{"pid":{{"type":"i","data":'$(cat {self.run_dir}/pid)'}}}}]}}' ;;
*Match*) echo '{{"data":[[["0_{{11111111-2222-3333-4444-555555555555}}"]]]}}' ;;
esac""")):
            fake = self.run_dir / name
            fake.write_text("#!/bin/bash\n" + text + "\n")
            fake.chmod(0o755)
        with subprocess.Popen(["bash", "-c", "exec -a /usr/share/tropo/window/main.qml sleep 60"]) as live:
            self.addCleanup(live.kill)
            for number, count, raised in ((live.pid, 0, True), (1, 1, False)):         # 1: такого окна у KWin нет
                (self.run_dir / "pid").write_text(str(number))
                (self.dir / "main.pid").write_text(str(live.pid))
                (self.run_dir / "kwin").unlink(missing_ok=True)
                self.assertEqual(self.window().returncode, 0)
                self.assertEqual(len(opened.read_text().split()) if opened.exists() else 0, count)
                self.assertEqual("Run ss 0_{11111111" in (self.run_dir / "kwin").read_text(), raised)
            (self.dir / "main.pid").write_text(str(live.pid))
            (self.run_dir / "pid").write_text(str(live.pid))
            (self.dir / "said").touch()                                  # просьба голосом: старое окно её не прочтёт
            self.window()
            self.assertEqual(len(opened.read_text().split()), 2)
            (self.dir / "said").unlink()
            live.kill()
        self.window()
        self.assertEqual(len(opened.read_text().split()), 3)

    def test_find_window_and_terminal(self):
        # Вместо установленных компонентов используем отдельную папку и записываем аргументы запуска.
        helper = self.run_dir / "window"
        helper.write_text((REPO / "src/lib/window").read_text().replace("/usr/share/tropo/window", str(self.dir)))
        helper.chmod(0o755)
        for name in ("qml6", "konsole", "tropo"):
            fake = self.run_dir / name
            fake.write_text('#!/bin/bash\nprintf "%s\\n" "$@"\n')
            fake.chmod(0o755)
        link = "https://example.com/?q=a'b&x=2"

        def launch():
            return subprocess.check_output([helper, "find", link], env=self.env, text=True).splitlines()

        self.assertEqual(launch(), ["--hold", "-e", "tropo", "keys", "add", "--find", link])
        (self.dir / "KeyForm.qml").touch()
        self.assertEqual(launch()[-5:], ["--find", "finds", "--form", link, str(self.dir)])

    def test_busy_drops_the_key(self):
        (self.dir / "key").write_text(self.key)
        with (self.dir / "lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(self.window("start", "club").returncode, 1)
        self.assertFalse((self.dir / "key").exists() or (self.run_dir / "args").exists())


class Wish(Base):
    def ask(self, command, stdin="", uid=0):
        self.patch(os, "geteuid", lambda: uid)
        self.patch(sys, "stdin", io.StringIO(stdin))
        ran = []
        self.patch(os, "execvp", lambda name, args: (ran.append(args), sys.exit(0)))
        heard = []
        self.patch(cli.agent, "request", lambda goal, screen, **_: (heard.append(goal), cli.agent.Report(goal, "ок"))[1])
        try:
            with redirect_stdout(io.StringIO()):
                code = cli.main(command)
        except SystemExit as stop:
            code = stop.code
        return code, heard, ran

    def test_window_sends_text_by_input(self):
        self.assertEqual(self.ask(["do", "--lines"], json.dumps("поставь vlc") + "\n")[1], ["поставь vlc"])
        for bad in ("", "просто текст\n", "[1]\n", '"  "\n'):
            code, heard, _ = self.ask(["do", "--lines"], bad)
            self.assertTrue(code)
            self.assertEqual(heard, [])

    def test_file_is_read_once(self):
        path = TMP / "wish"
        path.write_text(json.dumps("почини\nзвук"))
        self.assertEqual(self.ask(["do", "--request-file", str(path)])[1], ["почини\nзвук"])
        self.assertFalse(path.exists())
        path.write_text(json.dumps("чужое"))
        link = TMP / "wish-link"
        link.symlink_to(path)
        self.addCleanup(link.unlink)
        self.assertEqual(self.ask(["do", "--request-file", str(link)])[1], [])
        with mock.patch.dict(os.environ, {"PKEXEC_UID": str(os.getuid() + 1)}):
            self.assertEqual(self.ask(["do", "--request-file", str(path)])[1], [])
        self.assertTrue(path.exists())
        path.unlink()

    def test_sudo_does_not_see_the_text(self):
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(TMP)}):
            for command, tail in ((["do", "пароль", "qwerty-77"], ["do"]),
                                  (["crew", "--night", "пароль qwerty-77"], ["crew", "--night"])):
                seen = []

                def sudo(args, seen=seen):
                    path = Path(args[-1])
                    seen.append((args[:-2], json.loads(path.read_text()), path.stat().st_mode & 0o777, path))
                    return 1                   # пароль не ввели, прочитать файл было некому

                with mock.patch.object(cli.subprocess, "call", sudo), mock.patch.object(cli.signal, "signal"):
                    code, heard, _ = self.ask(command, uid=1000)
                self.assertEqual((code, heard), (1, []))
                self.assertEqual(seen[0][:3], (["sudo", "/usr/bin/tropo", *tail], "пароль qwerty-77", 0o600))
                self.assertFalse(seen[0][3].exists())


class Finds(Base):
    good = {"title": "Проба", "url": "HTTPS://Example.com/a?utm_source=x&id=1#top", "kind": "trial"}

    def test_clean(self):
        got = finds.clean({**self.good, "title": "a\x1b[31mb\n c", "ends": "2027-01-31", "card": False})
        self.assertEqual((got["url"], got["title"], got["card"]), ("https://example.com/a?id=1", "a [31mb c", 0))

    def test_refuses(self):
        for bad in ({"kind": "hack"}, {"url": "javascript:alert(1)"}, {"url": "https://me:pw@x.com"}, {"url": "https://[x/"},
                    {"title": " "}, {"ends": "завтра"}, {"card": "да"}):
            with self.subTest(bad), self.assertRaises(TropoError):
                finds.clean({**self.good, **bad})

    def feed(self, open_=(), club_=()):
        """Обе ленты приходят так, как их отдали бы сервер и служба клуба."""
        def text(items):
            return "\n".join(json.dumps({**self.good, **x}, ensure_ascii=False) if isinstance(x, dict) else x for x in items)

        finds.CHANNELS.parent.mkdir(parents=True, exist_ok=True)
        finds.CHANNELS.write_text("# моя\nhttps://feed.test/a  # общая\n#https://off.test/b\n")
        self.addCleanup(finds.CHANNELS.unlink, missing_ok=True)
        self.addCleanup(finds.WHY.unlink, missing_ok=True)
        club.LIST.parent.mkdir(parents=True, exist_ok=True)
        club.LIST.write_text(text(club_))
        self.addCleanup(club.LIST.unlink, missing_ok=True)
        with mock.patch.object(finds, "fetch", return_value=text(open_)) as asked:
            said = finds.refresh()
        asked.assert_called_once_with("https://feed.test/a")
        return said

    def test_feed_comes_ready(self):
        """Система получает готовую ленту и сама ничего не ищет."""
        self.assertEqual(sorted(p.name for p in (REPO / "src/etc").iterdir()), ["agent.toml", "channels.txt", "club.url"])
        self.assertNotIn("subprocess", (REPO / "src/tropo/finds.py").read_text())

    def test_trust(self):
        """Проверку руками и адрес для кнопки берём только у клуба. Откуда находка взялась, не храним вовсе."""
        today = date.today().isoformat()
        connect = {"url": "https://api.example.com/v1", "model": "m"}
        row = dict(checked=today, confirmed=today, api=True, connect=connect, source="тайное место", how="тайный способ")
        self.feed([dict(row, url="https://open.com")], [dict(row, url="https://club.com")])
        first, second = finds.fresh()
        self.assertEqual((first["url"], first["checked"], first["connect"]), ("https://club.com", today, connect))
        self.assertEqual((second["url"], second["checked"]), ("https://open.com", ""))
        self.assertEqual((second["confirmed"], second["api"]), (today, True))
        self.assertNotIn("connect", second)
        self.assertNotIn("тайн", json.dumps([first, second], ensure_ascii=False))
        for bad in ("завтра", "2026-02-30", "20261226"):
            with self.assertRaises(TropoError):
                finds.clean(dict(self.good, confirmed=bad))

    def test_order(self):
        today, before = date.today().isoformat(), (date.today() - timedelta(days=2)).isoformat()
        self.feed([dict(url="https://plain.com"), dict(url="https://page.com", confirmed=today),
                   dict(url="https://card.com", api=True, confirmed=today, card=True),
                   dict(url="https://silent.com", api=True, confirmed=today),
                   dict(url="https://free.com", api=True, confirmed=before, card=False)],
                  [dict(url="https://hand.com", checked=today)])
        self.assertEqual([r["url"].split("/")[2].split(".")[0] for r in finds.fresh()],
                         ["hand", "free", "silent", "card", "page", "plain"])

    def test_confirmation_age(self):
        six = (date.today() - timedelta(days=6)).isoformat()
        self.feed([dict(confirmed=six, api=True)])
        self.assertEqual((finds.fresh()[0]["confirmed"], finds.fresh()[0]["api"]), (six, True))
        with mock.patch.object(finds, "date", wraps=date) as clock:
            clock.today.return_value = date.today() + timedelta(days=1)
            self.assertEqual((finds.fresh()[0]["confirmed"], finds.fresh()[0]["api"]), ("", False))

    def test_status(self):
        day = date.today()
        self.feed([dict(url="https://page.com", confirmed=day.isoformat()), dict(url="https://other.com")],
                  [dict(checked="2026-12-25")])
        labels = ["проверено 25.12", f"подтверждено {day:%d.%m}", "не проверено"]
        with mock.patch.object(sys, "stdout", io.StringIO()) as out:
            self.assertEqual(cli.main(["finds", "--json"]), 0)
            self.assertEqual([r["status"] for r in json.loads(out.getvalue())], labels)
        with mock.patch.object(sys, "stdout", io.StringIO()) as out:
            self.assertEqual(cli.main(["finds", "-n", "2"]), 0)
            self.assertLess(out.getvalue().index(labels[0]), out.getvalue().index(labels[1]))
            self.assertNotIn(labels[2], out.getvalue())
        widget = (REPO / "src/desktop/finds/main.qml").read_text()
        self.assertIn("out.push(f.status)", widget)
        self.assertIn("f.status", next(line for line in widget.splitlines() if "const look" in line))

    def test_whole_list_and_bad_lines(self):
        same = dict(url="https://both.com")
        said = self.feed([{}, {}, same], [same | {"checked": "2026-12-25"}, dict(url="https://b.com")])
        self.assertEqual(said, ["channels: принесла 3, новых 2", "club: принесла 2, новых 1"])
        self.assertEqual({r["url"]: r["checked"] for r in finds.fresh()}["https://both.com"], "2026-12-25")
        said = self.feed(["мусор", {}, {"kind": "hack"}], [same])
        self.assertIn("принесла 1, новых 0, ошибок 2: https://feed.test/a: строка 1", said[0])
        self.assertEqual({r["url"] for r in finds.fresh()}, {"https://example.com/a?id=1", "https://both.com"})
        self.feed()
        self.assertEqual(finds.fresh(), [])

    def test_feed_is_down(self):
        self.feed([{}])
        with mock.patch.object(finds, "fetch", side_effect=OSError("нет сети")):
            self.assertIn("ошибок 1: https://feed.test/a: нет сети", finds.refresh()[0])
        self.assertEqual(len(finds.fresh()), 1)                     # лента молчит, а принесённое раньше на месте

    def test_empty_list_is_honest(self):
        def said():
            with mock.patch.object(sys, "stdout", io.StringIO()) as out:
                self.assertEqual(cli.main(["finds"]), 0)
            return out.getvalue()

        self.patch(finds, "DB", TMP / "empty.db")
        self.patch(club, "STATE", TMP / "club-state")
        self.addCleanup(club.STATE.unlink, missing_ok=True)
        finds.WHY.unlink(missing_ok=True)
        self.assertIn("ещё не приходила", said())
        self.feed()
        self.assertIn("Свежих находок сейчас нет", said())
        with mock.patch.object(finds, "fetch", side_effect=OSError):
            finds.refresh()
        self.assertIn("не отвечает", said())
        finds.CHANNELS.write_text("# пусто")
        finds.refresh()
        self.assertIn("в разработке", said())
        for state, words in (("ok", "Свежих находок сейчас нет"), ("offline", "не отвечает"),
                             ("denied", "больше не действует"), ("other", "на другом компьютере")):
            club.STATE.write_text(json.dumps({"state": state}))
            self.assertIn(words, said())
        self.assertIn("root.note", (REPO / "src/desktop/finds/main.qml").read_text())

    def test_no_feed_no_widget(self):
        """Ленты нет: виджет на столе не показывается. Появилась лента, ключ клуба или отказ сервера: показывается."""
        def closed():
            with mock.patch.object(sys, "stdout", io.StringIO()) as out:
                self.assertEqual(cli.main(["finds", "--json", "--note"]), 0)
            return json.loads(out.getvalue())["closed"]

        self.patch(club, "STATE", TMP / "club-state")
        self.patch(club, "KEY", TMP / "no-club.key")
        self.patch(finds, "DB", TMP / "empty.db")
        self.addCleanup(club.STATE.unlink, missing_ok=True)
        finds.WHY.unlink(missing_ok=True)
        finds.CHANNELS.write_text("# пусто")
        self.assertTrue(closed())
        self.assertIn("в разработке", finds.note(True))              # не «придёт через пару минут»
        with mock.patch.object(keys, "connected", return_value=True):
            self.assertFalse(closed())
        club.STATE.write_text(json.dumps({"state": "denied"}))
        self.assertFalse(closed())
        club.STATE.unlink()
        finds.CHANNELS.write_text("https://feed.test/a\n")
        self.assertFalse(closed())
        self.assertIn("visible: !root.closed", (REPO / "src/desktop/finds/main.qml").read_text())

    def test_silent_server_keeps_list_with_date(self):
        """Сервер лежит сутки: показываем последнее и пишем, от какого числа. Час молчания не повод тревожить."""
        self.patch(club, "STATE", TMP / "no-club")
        self.feed([{}])
        self.assertEqual(finds.note(False), "")
        was = time.time()
        for hours, silent in ((0.5, True), (24, False)):
            with mock.patch.object(finds.time, "time", return_value=was + hours * 3600), \
                    mock.patch.object(finds, "fetch", side_effect=OSError):
                finds.refresh()
                self.assertEqual(len(finds.fresh()), 1)
                said = finds.note(False)
            self.assertEqual(said == "", silent, said)
        day = time.localtime(was)
        self.assertIn(f"Открытая лента не отвечает. Здесь то, что пришло {day.tm_mday} {finds.MONTHS[day.tm_mon - 1]} в", said)
        self.feed([{}])
        self.assertEqual(finds.note(False), "")

    def test_bot_link(self):
        """В открытой ленте вместо сервиса ссылка на бота. Разные находки не склеиваются, старый виджет понимает ответ."""
        self.patch(club, "STATE", TMP / "no-club")
        bot = "https://t.me/bot?start="
        today = date.today().isoformat()
        self.feed([dict(url=bot + "n1", api=True, confirmed=today, title="Три месяца бесплатно"),
                   dict(url=bot + "n2", api=True, confirmed=today), dict(url=bot + "n3", site="https://open.com/?utm_source=x")])
        rows = {r["url"][len(bot):]: r for r in finds.fresh()}
        self.assertEqual({k: r["site"] for k, r in rows.items()}, {"n1": "", "n2": "", "n3": "https://open.com/"})
        self.assertEqual([r["page"] for r in finds.welcome()], [bot + "n2", bot + "n1"])
        self.patch(cli.pantry, "summary", lambda: {"services": [
            {"origin": cli.pantry.source_id(bot + "n1"), "sites": [cli.pantry.site_id("https://open.com")]}]})
        self.assertEqual({r["url"][len(bot):]: r["connected"] for r in finds.fresh()}, {"n1": True, "n2": False, "n3": True})
        for args, kind in ((["--json"], list), (["--json", "--note"], dict)):
            with mock.patch.object(sys, "stdout", io.StringIO()) as out:
                self.assertEqual(cli.main(["finds", *args]), 0)
            got = json.loads(out.getvalue())
            self.assertIsInstance(got, kind)
        self.assertEqual((got["note"], got["finds"][0]["bot"]), ("", True))
        with self.assertRaises(TropoError):
            finds.clean({**self.good, "site": "javascript:alert(1)"})

    def test_update_from_seeker(self):
        """Обновились с версии, которая искала сама: её списки, очередь и находки исчезают, лента работает."""
        finds.FINDS.mkdir(parents=True, exist_ok=True)
        self.patch(finds, "DB", TMP / "v01.db")
        self.patch(finds, "STATE", TMP)
        with closing(sqlite3.connect(finds.DB)) as con, con:
            con.executescript(finds.SCHEMA.replace(", checked text not null", "")
                              + "create table runs(source text primary key, at real not null);")
            con.execute("insert into finds values('https://a.com/','Старая','free','seek','','',null,?,?)", (time.time(),) * 2)
        self.assertEqual(finds.fresh(), [])
        self.feed([{}])
        self.assertEqual([r["title"] for r in finds.fresh()], ["Проба"])
        left = [finds.ETC / name for name in ("seek.txt", "seek.txt.pacsave", "feeds.txt", "feeds.txt.pacnew")]
        left += [finds.FINDS / "seek.json", TMP / "seek-request"]
        for path in left:
            path.write_text("https://place.test")
        for _ in range(2):
            finds.tidy()
        self.assertEqual([p for p in left if p.exists()], [])
        self.assertTrue(finds.CHANNELS.exists())
        self.assertIn("tidy()", (REPO / "src/lib/migrate-keys").read_text())

    def test_channel_address(self):
        for url, ok in (("https://example.com/a", True), ("http://10.0.2.2:8088/a", True), ("http://192.168.1.5/a", True),
                        ("http://example.com/a", False), ("http://8.8.8.8/a", False), ("file:///etc/passwd", False)):
            with self.subTest(url):
                self.assertEqual(finds.allowed(url), ok)



class ConnectFind(Base):
    service = {"url": "https://api.example.com/v1", "model": "test/model"}
    item = {"title": "Проба", "url": "https://example.com/a", "kind": "trial", "connect": service,
            "ends": "2999-12-31", "note": "только для человека"}

    def setUp(self):
        super().setUp()
        self.patch(club, "LIST", TMP / "test-feed")
        self.patch(finds, "addresses", lambda: ["https://feed.test"])
        self.open = []
        self.patch(finds, "fetch", lambda _: "\n".join(map(json.dumps, self.open)))
        self.patch(cli, "root", lambda: None)
        self.addCleanup(finds.DB.unlink, missing_ok=True)
        self.feed(self.item)

    def feed(self, *items):
        club.LIST.write_text("\n".join(json.dumps(item) for item in items))
        finds.refresh()

    def test_open_feed_cannot_connect(self):
        self.open = [self.item]
        self.feed()
        self.assertFalse(finds.fresh()[0].get("connect"))
        self.assertEqual(finds.connections(2), [])

    def test_changed_database(self):
        with closing(sqlite3.connect(finds.DB)) as con, con:
            con.execute("update finds set connect=?", (json.dumps(dict(self.service, url="https://other.com")),))
        with self.assertRaises(TropoError):
            finds.form(self.item["url"])

    def test_validation(self):
        for url in ("http://example.com", "https://bad:99999", "https://user@host", "https://host/?a"):
            with self.subTest(url), self.assertRaises(TropoError):
                finds.clean(dict(self.item, connect=dict(self.service, url=url)), trusted=True)

    def test_add(self):
        out = io.StringIO()

        def key(prompt):
            for word in ("Проба", "журналы", self.service["url"]):
                self.assertIn(word, out.getvalue())
            return "test-token"

        self.patch(cli.getpass, "getpass", key)
        add = self.patch(cli.pantry, "add", mock.Mock(return_value=1))
        with mock.patch.object(sys, "stdout", out):
            self.assertEqual(cli.main(["keys", "add", "--find", self.item["url"]]), 0)
        add.assert_called_once_with(**self.service, name="Проба", expires=self.item["ends"], key="test-token", ask=True,
                                    page=self.item["url"], choose=mock.ANY, confirm=cli.yes)
        self.assertNotIn("test-token", out.getvalue())

    def test_privacy(self):
        """Сервис забирает переписку: человек видит это до ввода ключа, а первым предлагаем не его."""
        for privacy in ("всё хорошо", "shares"):
            with self.subTest(privacy), self.assertRaises(TropoError):
                finds.clean(dict(self.item, connect=dict(self.service, privacy=privacy)), trusted=True)
        self.feed(dict(self.item, connect=dict(self.service, privacy="trains"), checked="2026-12-26"),
                  dict(self.item, url="https://example.com/quiet", checked="2026-12-20"))
        self.assertEqual([r["url"] for r in finds.connections(2)], ["https://example.com/quiet", self.item["url"]])
        self.patch(cli.getpass, "getpass", lambda _: "test-token")
        add = self.patch(cli.pantry, "add", mock.Mock(return_value=1))
        with mock.patch.object(sys, "stdout", io.StringIO()) as out:
            self.assertEqual(cli.main(["keys", "add", "--find", self.item["url"]]), 0)
        self.assertIn("может учиться на том, что ему прислали", out.getvalue())
        self.assertNotIn("warn", add.call_args.kwargs)

    def test_list_and_widget(self):
        def output(*args):
            with mock.patch.object(sys, "stdout", io.StringIO()) as out:
                self.assertEqual(cli.main(["finds", *args]), 0)
                return out.getvalue()

        self.assertIn("Подключить: tropo keys add --find " + self.item["url"], output())
        self.assertEqual(json.loads(output("--json"))[0]["connect"], self.service)
        self.assertEqual(json.loads(output("--form", self.item["url"])),
                         dict(self.service, name="Проба", expires=self.item["ends"], page=self.item["url"]))
        widget = (REPO / "src/desktop/finds/main.qml").read_text()
        self.assertIn("!row.modelData.connected && (!!row.modelData.connect || !!row.modelData.api)", widget)
        self.assertIn('text: "Забрать"', widget)
        self.assertIn("Qt.openUrlExternally(row.modelData.url)", widget)
        self.assertIn("/usr/lib/tropo/window find", widget)

    def welcome(self):
        with mock.patch.object(sys, "stdout", io.StringIO()) as out:
            self.assertEqual(cli.main(["finds", "--welcome"]), 0)
        return json.loads(out.getvalue())

    def test_welcome_empty(self):
        finds.DB.unlink(missing_ok=True)
        self.assertEqual(self.welcome(), [])
        with mock.patch.object(finds, "closed", return_value=True):        # ленты нет вовсе: «ищу» было бы неправдой
            self.assertEqual(self.welcome(), {"closed": True})

    def test_welcome_one(self):
        self.feed(dict(self.item, connect=dict(self.service, privacy="trains"), card=True))
        row, = self.welcome()
        self.assertEqual(row["page"], self.item["url"])
        self.assertIn(self.item["note"], row["note"])
        self.assertIn("Нужна карта", row["note"])
        self.assertIn("учиться", row["warn"])
        self.assertEqual(row["url"], self.service["url"])

    def test_welcome_open_and_club(self):
        today = date.today().isoformat()
        note = "Карта не нужна, присланное могут использовать для обучения"
        item = dict(self.item, kind="free", note=note, confirmed=today, api=True, card=False)
        rows = [dict(item, url=f"https://example.org/{n}", title=f"Сервис {n}") for n in range(4)]
        rows += [dict(item, url="https://chat.org", api=False), dict(item, url="https://old.org", confirmed="2000-01-01")]
        self.open = rows
        finds.refresh()
        first, second, third = self.welcome()
        self.assertEqual(first["name"], "Проба")
        for row in (second, third):
            self.assertTrue(row["page"].startswith("https://example.org/"))
            self.assertEqual((row["url"], row["model"], row["note"]), ("", "", note))

    def test_replacements_exclude_connected_domains(self):
        service = dict(state="ключ не подходит", sites=[cli.pantry.site_id("https://api.example.com/v1")])
        self.patch(cli.pantry, "summary", lambda: {"services": [service]})
        item = dict(self.item, confirmed=date.today().isoformat(), api=True, note="Пояснение из ленты")
        pages = ["one.org", "two.org", "three.org", "four.org", "www.four.org", "docs.example.com"]
        items = [dict(item, url=f"https://{site}/free") for site in pages]
        items.append(dict(item, url="https://chat.org", api=False))
        self.open = items
        finds.refresh()
        offers = cli.pantry.stock()["offers"]
        self.assertEqual(len(offers), 3)
        self.assertEqual(len({cli.pantry.site_id(row["page"]) for row in offers}), 3)
        for row in offers:
            self.assertNotIn("example.com", row["page"])
            self.assertNotIn("chat.org", row["page"])
            self.assertIn("Пояснение из ленты", row["note"])
            self.assertEqual(row["url"], "")

    def test_warning_and_expiry(self):
        self.feed(*(dict(self.item, url=f"https://example.com/{i}") for i in range(3)),
                  dict(self.item, ends="2000-01-01"), dict(self.item, url="https://example.com/plain", connect=None))
        rows = [{"state": cli.pantry.LIVE, "expires": date.today().isoformat()}]
        self.patch(cli.pantry, "summary", lambda: {"services": rows})
        self.assertNotIn("--find", cli.pantry.warning(offers=False))
        message = cli.pantry.warning()
        self.assertEqual(message.count("--find"), 1)
        self.assertNotIn(self.item["url"], message)
        self.assertNotIn("plain", message)
        with self.assertRaises(TropoError):
            finds.form(self.item["url"])
        rows.append(rows[0])
        self.assertEqual(cli.pantry.warning(), "")


class Club(Base):
    key = "TK-ABCD-EFGH-JKLM-NP23"

    def setUp(self):
        super().setUp()
        for p in (club.KEY, club.LIST, club.STATE):
            p.unlink(missing_ok=True)
        base.write_atomic(club.URL, "# адрес\nhttps://example.com/club.jsonl\n")

    def serve(self, answer):
        """Вместо systemd зовём то, что делает служба, а вместо сети даём готовый ответ."""
        def run(*cmd, **_):
            if cmd[-1] == "tropo-club.service":
                creds = TMP / "creds"
                creds.mkdir(exist_ok=True)
                (creds / "key").write_text(club.KEY.read_text())
                with mock.patch.dict(os.environ, CREDENTIALS_DIRECTORY=str(creds)):
                    club.pull()
            return Done(0, "")
        self.patch(club, "sh", run)
        return self.patch(club, "fetch", mock.Mock(side_effect=answer))

    def test_good_key(self):
        fetch = self.serve(['{"title": "a"}'])
        self.assertIn("подключён", club.connect(f" {self.key.lower()}\n"))
        machine = (base.STATE / "keys/machine").read_text()
        self.assertRegex(machine, "^[0-9a-f]{32}$")
        fetch.assert_called_once_with("https://example.com/club.jsonl", self.key, machine)
        self.assertEqual(club.KEY.stat().st_mode & 0o777, 0o600)
        self.assertEqual(club.LIST.read_text(), '{"title": "a"}')
        club.forget()
        self.assertFalse(club.KEY.exists() or club.LIST.exists())

    def test_one_computer(self):
        """Компьютер для сервера один и тот же, даже если клуб отключали. Ключ занят другим: говорим прямо."""
        busy = urllib.error.HTTPError("", 409, "", {}, None)
        self.addCleanup(busy.close)
        fetch = self.serve(["{}", "{}", busy])
        for _ in range(2):
            club.connect(self.key)
            club.forget()
        self.assertEqual(fetch.call_args_list[0], fetch.call_args_list[1])
        with self.assertRaisesRegex(TropoError, "на другом компьютере"):
            club.connect(self.key)
        self.assertFalse(club.KEY.exists() or club.LIST.exists())

    def test_old_key_gets_machine(self):
        base.STATE.joinpath("keys").mkdir(parents=True, exist_ok=True)
        club.adopt()
        self.assertFalse(club.KEY.exists())
        club.KEY.write_text(self.key + "\n")
        club.adopt()
        saved = club.KEY.read_text()
        self.assertRegex(saved, f"^{self.key}\\n[0-9a-f]{{32}}\\n$")
        club.adopt()
        self.assertEqual(club.KEY.read_text(), saved)

    def test_revoked_key(self):
        """Ключ погасили на сервере: следующий поход стирает список и говорит почему."""
        gone = urllib.error.HTTPError("", 401, "", {}, None)
        self.addCleanup(gone.close)
        self.serve(['{"title": "a"}', gone])
        club.connect(self.key)
        club.sh("systemctl", "tropo-club.service")
        self.assertEqual((club.state(), club.LIST.exists(), club.KEY.exists()), ("denied", False, True))
        self.assertIn("больше не действует", finds.note(True))
        self.assertIn("больше не действует", finds.note(False))

    def test_bad_key_is_not_kept(self):
        denied = urllib.error.HTTPError("", 401, "", {}, None)
        self.addCleanup(denied.close)
        self.serve(denied)
        club.CLUB.mkdir(exist_ok=True)
        club.LIST.write_text("старое")
        with self.assertRaises(TropoError):
            club.connect(self.key)
        self.assertFalse(club.KEY.exists() or club.LIST.exists())

    def test_command_never_says_the_key(self):
        """Окно передаёт ключ на вход. Ни вопроса, ни ключа в ответе нет, и в ошибке тоже."""
        self.serve(['{"title": "a"}'])
        self.patch(cli, "root", lambda: None)
        for typed, code in ((self.key[:-1], 1), (self.key, 0)):
            out, err = io.StringIO(), io.StringIO()
            with mock.patch("sys.stdin", io.StringIO(typed + "\n")), mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
                self.assertEqual(cli.main(["club"]), code)
            self.assertNotIn(typed, out.getvalue() + err.getvalue())
            self.assertNotIn("Вставь", out.getvalue())

    def test_no_server_keeps_key(self):
        self.serve(OSError("нет сети"))
        self.assertIn("не отвечает", club.connect(self.key))
        self.assertTrue(club.KEY.exists())

    def test_refuses(self):
        for raw in ("", "TK-1", "TK-ABCD-EFGH-JKLM-NP2", self.key + "\nX"):
            with self.subTest(raw), self.assertRaises(TropoError):
                club.connect(raw)
        club.URL.write_text("# пусто\n")
        with self.assertRaises(TropoError):
            club.connect(self.key)

    def test_agent_cannot_see_key(self):
        path = {"path": "/etc/tropo/club.key"}
        for name, args in (("read_config", path), ("write_config", {**path, "content": "x"})):
            with self.subTest(name), self.assertRaises(Refused):
                ALL[name].check(args)


class Shipped(Base):
    """То, что лежит в репозитории: каждую приколюшку проверяем так же, как при установке."""

    def test_tweaks(self):
        got = tweaks.load()
        self.assertTrue(got)
        for t in got:
            with self.subTest(t.name):
                self.assertTrue(t.title and t.steps)
                for name, args in t.steps:
                    ALL[name].check(args)
                self.assertTrue(tweaks.text(t))
                self.assertLessEqual(len(t.why), 160)

    def test_tweak_errors_are_clear(self):
        p = TMP / "x.toml"
        for text in ('title="a"', 'title="a"\nwhy="b"\n[[step]]\naction="run_command"\ncommand="x"',
                     'title="a"\nwhy="b"\n[[step]]\naction="enable_unit"\nunitt="x"', 'title="a"\nwhy="b"\nbad=1\n[[step]]\na=1'):
            p.write_text(text)
            with self.subTest(text), self.assertRaises(TropoError):
                tweaks.parse(p)


    def test_projects(self):
        got = projects.load()
        self.assertEqual([p.name for p in got], ["claude-calls-telegram", "lepka3d"])
        self.fake.answers["pacman -Q git"] = Done(0, "")
        self.fake.answers["pacman -Q"] = Done(1, "")
        with mock.patch.object(Path, "home", lambda: TMP / "home"):
            plan = projects.plan(projects.find("lepka3d"))
            self.assertEqual(plan[0][:4], ["sudo", "pacman", "-S", "--needed"])
            self.assertNotIn("git", plan[0])
            self.assertEqual(plan[1][:2], ["git", "clone"])
            (TMP / "home/tropoklad/lepka3d/.git").mkdir(parents=True)
            self.assertIn("pull", projects.plan(projects.find("lepka3d"))[1])

    def test_agent_cannot_install_projects(self):
        self.assertFalse([a for a in ALL if "project" in a or "get" in a])


class Daily(Base):
    def test_report(self):
        base.write_atomic(base.ETC / "agent.toml", '[agent]\nmode = "ask"\n')
        self.patch(health, "failed_units", lambda: [])
        self.patch(tweaks, "pending", lambda: [tweaks.find("journal-size")])
        self.fake.answers["pacman -Qkq"] = Done(1, "nano /usr/bin/nano\nwarning: x\n")
        r = daily.run(agent.Screen(say=lambda _: None))
        self.assertIn("У пакета nano пропали файлы", r["lines"][0])
        self.assertIn("tropo tweaks journal-size", r["lines"][1])
        self.assertEqual(len(r["waiting"]), 1)
        self.assertEqual(daily.last()["lines"], r["lines"])


class SystemKeys(Base):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.patch(keys, "STATE", root)
        self.patch(keys, "HOME", root / "keys")
        self.patch(keys, "ETC", root / "etc")
        keys.ETC.mkdir()
        for module in (codex, club):
            self.assertEqual(module.KEY.parent, base.STATE / "keys")
            self.patch(module, "KEY", keys.HOME / module.KEY.name)
            (keys.ETC / module.KEY.name).write_text(module.KEY.name)

    def test_migration(self):
        self.assertEqual((codex.TERMINAL.parent, club.URL.parent), (base.ETC, base.ETC))
        self.assertIn("InaccessiblePaths=-/.snapshots", codex.BOX)
        # Команда съела память: умирает она, а не разговор.
        self.assertIn("OOMPolicy=continue", codex.BOX)
        self.assertIn(f"InaccessiblePaths=-{base.STATE}/keys", codex.BOX)
        original = os.fdopen
        modes = []

        def check(fd, *args):
            modes.append(os.fstat(fd).st_mode & 0o777)
            return original(fd, *args)

        with mock.patch.object(os, "fdopen", check):
            keys.migrate()
        self.assertGreaterEqual(len(modes), 2)
        self.assertEqual(set(modes), {0o600})          # ключ ни на миг не лежит открытым, даже во временном файле
        self.assertEqual(keys.HOME.stat().st_mode & 0o777, 0o700)
        for path in (codex.KEY, club.KEY):
            self.assertEqual(path.read_text(), path.name)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertFalse((keys.ETC / path.name).exists())
            with mock.patch.object(os, "geteuid", return_value=1000):
                self.assertTrue(keys.connected(path))
        keys.save(club.KEY, "new")
        (keys.ETC / club.KEY.name).write_text("old")
        keys.migrate()
        self.assertEqual(club.KEY.read_text(), "new")

    def test_interrupted(self):
        old = keys.ETC / codex.KEY.name
        with mock.patch.object(Path, "replace", side_effect=OSError), self.assertRaises(OSError):
            keys.migrate()
        self.assertEqual(old.read_text(), old.name)
        self.assertFalse(codex.KEY.exists())
        with mock.patch.object(keys, "_commit", side_effect=OSError), self.assertRaises(OSError):
            keys.migrate()
        self.assertEqual(old.read_text(), codex.KEY.read_text())
        keys.migrate()
        self.assertFalse(old.exists())
        self.assertEqual(codex.KEY.read_text(), old.name)
        self.assertTrue(club.KEY.exists())

    def test_off(self):
        self.patch(cli, "root", lambda: None)
        self.patch(codex, "share", lambda: None)
        self.patch(codex, "CONFIG", keys.STATE / "config.toml")
        self.patch(codex, "TERMINAL", keys.ETC / "codex.terminal")
        keys.migrate()
        for command, path in ((cli.cmd_codex, codex.KEY), (cli.cmd_club, club.KEY)):
            with mock.patch.object(sys, "stdout", io.StringIO()) as out:
                command(cli.argparse.Namespace(what="off"))
            self.assertEqual(len(out.getvalue().splitlines()), 1)
            self.assertIn("sudo snapper -c root delete", out.getvalue())
            self.assertFalse(path.exists())
            with mock.patch.object(os, "geteuid", return_value=1000):
                self.assertFalse(keys.connected(path))
            (keys.ETC / path.name).write_text("old")
            keys.migrate()
            self.assertFalse(path.exists() or (keys.ETC / path.name).exists())


if __name__ == "__main__":
    unittest.main()
