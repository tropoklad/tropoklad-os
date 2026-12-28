"""Напоминания и проверки компьютера без ключа."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from tropo.malysh import desk, launch, memory, talk


class Local(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.start(patch.dict(os.environ, HOME=tmp.name, XDG_STATE_HOME=tmp.name))
        self.sh = self.start(patch.object(desk, "sh", return_value=(0, "")))
        self.start(patch.object(talk, "_think", side_effect=AssertionError("Вызвана нейросеть")))

    def start(self, obj):
        self.addCleanup(obj.stop)
        return obj.start()


class Reminders(Local):
    def setUp(self):
        super().setUp()
        self.now = self.start(patch.object(desk.time, "time", return_value=1800000000.5))
        self.start(patch.object(desk.time, "sleep"))
        self.file = memory.home() / "reminders.json"

    def rows(self):
        return json.loads(self.file.read_text())

    def test_second(self):
        self.assertTrue(talk.answer("Таймер на 1 секунду").ok)
        self.assertIn("--user", self.sh.call_args.args)
        self.assertIn("--on-calendar=@1800000002", self.sh.call_args.args)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(desk.news(), "")
        self.now.return_value += 1
        self.assertEqual(desk.news(), "Время вышло")
        self.assertEqual(desk.news(), "")

    def test_sleep_and_restart(self):
        talk.answer("напомни про чай через пол часа")
        talk.answer("напомни через минуту про суп")
        talk.answer("напомни через час про обед")
        self.now.return_value += 2200
        self.sh.reset_mock()
        text = desk.news()
        self.assertLess(text.index("суп"), text.index("чай"))
        self.assertIn("назад", text)
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.sh.call_args.args[-1], self.rows()[0]["id"])
        self.assertEqual(desk.news(), "")
        self.now.return_value += 1400
        self.assertEqual(desk.news(), "про обед")

    def test_calendar_and_limits(self):
        talk.answer("Напомни завтра в 8:05 взять зонт")
        tomorrow = datetime.fromtimestamp(self.now.return_value) + timedelta(days=1)
        self.assertEqual(self.rows()[0]["at"], tomorrow.replace(hour=8, minute=5, second=0, microsecond=0).timestamp())
        self.assertTrue(desk.remind(at=f"{tomorrow:%Y-%m-%d}T09:03:25").ok)
        for at in ("вчера", "2001-02-03 11:44", "2030-01-01 12:00", "2028-02-31 12:00"):
            self.assertFalse(desk.remind(at=at).ok)
        for seconds in (0, -1, True, 2.5, desk.LONGEST + 1):
            self.assertFalse(desk.remind(seconds=seconds).ok)
        self.assertTrue(desk.remind(seconds=desk.LONGEST).ok)
        self.assertTrue(desk.remind(seconds=0, at=f"{tomorrow:%Y-%m-%d} 10:00").ok)    # ноль в лишнем поле не мешает

    def test_cancel(self):
        talk.answer("засеки две минуты")
        number = self.rows()[0]["id"]
        self.assertIn("2 мин", talk.answer("какие таймеры?").say)
        self.assertIn("Снял", talk.answer("отмени таймер").say)
        self.now.return_value += 200
        self.sh.reset_mock()
        desk.fire(number)
        self.assertEqual(desk.news(), "")
        self.sh.assert_not_called()
        talk.answer("таймер 20 мин")
        talk.answer("таймер 10 мин")
        self.assertFalse(talk.answer("сними напоминание").ok)
        self.assertEqual(len(self.rows()), 2)
        self.assertIn("2", talk.answer("удали все напоминания").say)
        self.assertEqual(self.rows(), [])

    def test_failure(self):
        self.sh.return_value = (1, "")
        self.assertIn("задержкой", talk.answer("таймер на минуту").say)
        number = self.rows()[0]["id"]
        self.now.return_value += 100
        desk.fire(number)
        self.assertEqual(len(self.rows()), 1)
        with patch.object(desk, "_store", side_effect=OSError):
            self.assertFalse(desk.remind(seconds=5).ok)
            self.assertFalse(desk.reminders("cancel").ok)
            self.assertEqual(desk.news(), "")
        self.assertEqual(desk.news(), "Время вышло")

    def test_no_widget(self):
        desk.remind("чай", 10)
        number = self.rows()[0]["id"]
        desk.fire(number)
        self.assertEqual(len(self.rows()), 1)
        self.now.return_value += 20
        desk.fire(number)
        desk.fire(number)
        self.assertEqual(desk.news(), "")
        self.assertEqual([c.args[-1] for c in self.sh.call_args_list if c.args[0] == "notify-send"], ["чай"])

    def test_corrupt(self):
        self.file.parent.mkdir()
        self.file.write_text("[")
        self.assertFalse(desk.remind(seconds=30).ok)
        self.assertEqual(self.file.read_text(), "[")
        self.file.write_text('[null, {"id":"ab12","text":"чай","at":123}]')
        self.assertIn("чай", desk.news())

    def test_private(self):
        result = desk.remind("пароль: 123456", seconds=42)
        self.assertNotIn("123456", self.file.read_text() + result.say)
        self.assertNotIn("скрыто", desk.reminders().keep)

    def test_concurrent(self):
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(lambda n: desk.remind(str(n), 20), range(32)))
            self.assertEqual(sum(r.ok for r in results), 30)
            rows = self.rows()
            self.assertEqual(len(rows), 30)
            self.now.return_value += 30
            self.sh.reset_mock()
            jobs = [pool.submit(desk.fire, row["id"]) for row in rows[:10]]
            shown = list(pool.map(lambda _: desk.news(), range(6)))
            for job in jobs:
                job.result()
        messages = [c.args[-1] for c in self.sh.call_args_list if c.args[0] == "notify-send"]
        self.assertCountEqual(messages + "\n".join(shown).split(), [r["text"] for r in rows])
        self.assertEqual(self.rows(), [])

    def test_new_processes(self):
        self.now.return_value = 10000
        desk.remind("пора", 5)
        cmd = [sys.executable, "-B", "-c", "from tropo.malysh.talk import main; main()", "--json", "news"]
        src = Path(__file__).resolve().parents[2] / "src"
        with ThreadPoolExecutor(4) as pool:
            data = list(pool.map(lambda _: json.loads(subprocess.check_output(cmd, cwd=src))["text"], range(4)))
        self.assertEqual(sum("пора" in s for s in data), 1)


class Checks(Local):
    def test_sound(self):
        for out, hint in (("Volume: 0.34 [MUTED]", "включи звук"), ("Volume: 0.01", "40%"),
                          ("Volume: 0.55", "55%"), ("", "Не удалось узнать громкость")):
            self.sh.return_value = (0, out)
            self.assertIn(hint, talk.answer("нет звука").say)
        self.assertTrue(all(c.args[:2] == ("wpctl", "get-volume") for c in self.sh.call_args_list))

    def test_network(self):
        for state, connectivity, hint in ((20, 0, "кабель"), (60, 2, "входа"), (70, 4, "доступен"),
                                          (50, 3, "ограничен"), (70, 0, "не подтвердила")):
            self.sh.side_effect = [(0, f"u {state}"), (0, f"u {connectivity}")]
            self.assertIn(hint, talk.answer("не открываются сайты").say)
        self.assertTrue(all(c.args[2] == "get-property" for c in self.sh.call_args_list))

    def test_computer(self):
        self.sh.return_value = (1, "")
        with patch.object(desk.shutil, "disk_usage", side_effect=OSError):
            result = talk.answer("компьютер тормозит")
        for word in ("место", "Память", "громкость", "сети", "Ничего не менял"):
            self.assertIn(word, result.say)
        self.assertNotIn("Память", result.keep)

    def test_disk(self):
        folder = self.home / "Download"
        folder.mkdir()
        (folder / "личное").write_bytes(b"a" * 1000000)
        (folder / "цикл").symlink_to(folder)
        self.sh.side_effect = lambda _, kind, **kw: (0, str(folder)) if kind == "DOWNLOAD" else (1, "")
        result = talk.answer("Сколько места на диске?")
        size = (folder / "личное").stat().st_blocks * 512
        self.assertIn(f"Загрузки — {size / 1e6:.0f} МБ", result.say)
        self.assertIn("Часть папок", result.say)
        self.assertNotIn("личное", result.say + result.keep)
        self.assertTrue((folder / "личное").exists())

    def test_no_change(self):
        self.assertFalse(desk.quick("как выключить звук?"))
        self.assertFalse(desk.quick("не ставь таймер на 5 минут"))
        self.assertFalse(desk.do([("check_sound", {}), ("volume", {"mute": False})], "нет звука").ok)
        for answer in ("да?", "ytn"):
            desk._store("pending.json", {"until": 9999999999, "action": "install_package"})
            with patch.object(talk, "_think", return_value=("", [])):
                talk.answer(answer)
            self.assertFalse(desk.pending())
        self.sh.assert_not_called()

    def test_polite(self):
        for text, want in (
            ("Откройте загрузки", ("open_folder", {"name": "downloads"})),
            ("сделайте тише", ("volume", {"by": -10})),
            ("запустите таймер на 5 минут", ("remind", {"text": "Время вышло", "seconds": 300})),
        ):
            self.assertEqual(desk.quick(text), [want], text)
        self.assertEqual(desk._request("откройтелеграм"), "открой телеграм")
        for text in ("открыть загрузки", "запустить firefox", "включитьзвук", "выключил звук"):    # не режем слово посередине
            self.assertEqual(desk._request(text), text)

    def test_limits(self):
        for program in ("konsole", "electrum", "python3", "anydesk"):
            self.assertTrue(launch.blocked({}, [program]))
        self.assertFalse(launch.blocked({}, ["kcalc"]))
        chrome = self.home / "google-chrome.desktop"      # настоящий ярлык повторяет одну строку дважды
        chrome.write_text("[Desktop Entry]\nName=Google Chrome\nExec=/usr/bin/google-chrome-stable %U\n"
                          "StartupWMClass=google-chrome\nStartupWMClass=google-chrome\n")
        row = launch.entry(chrome)
        self.assertEqual(row.get("Name"), "Google Chrome")
        self.assertFalse(launch.blocked(row, launch.command(row)))
        for address in ('https://example.org/"', 'https://a:b@example.org', 'file:///a'):
            self.assertFalse(desk.open_site(address).ok)
        self.sh.assert_not_called()

    def test_phrases(self):
        self.assertEqual(desk.quick("что ты умеешь?"), [])              # с ключом ответит нейросеть
        self.assertIn("таймер", desk.do(desk.quick("что ты умеешь?", alone=True), "").say)
        self.assertEqual(desk.quick("звук наполовину"), [("volume", {"to": 50})])
        self.assertEqual(desk.quick("музыку на паузу"), [("player", {"do": "pause"})])
        self.assertEqual(desk.quick("верни прошлый трек"), [("player", {"do": "previous"})])
        self.assertEqual(desk.quick("открой карзину"), [("open_folder", {"name": "trash"})])
