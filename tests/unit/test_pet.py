"""Следопыт: состояние только из настоящих данных, и чужого он не показывает."""
import fcntl
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parents[2] / "src"))


def setUpModule():
    """Папки для тестов готовит test_tropo, поэтому код загружаем после него."""
    global base, journal, pantry, pet, post
    from tropo import base, journal, pantry, pet, post


class Pet(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.talk = self.root / "tropo-window"
        self.talk.mkdir()
        self.tasks, self.keys = [], []
        for where, name, value in ((journal, "STATE", self.root), (journal, "DB", self.root / "journal.db"),
                                   (post, "mine", lambda: self.tasks), (pantry, "summary", lambda: {"services": self.keys}),
                                   (pet, "load_config", lambda: base.DEFAULTS)):
            patch = mock.patch.object(where, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.root))
        patch.start()
        self.addCleanup(patch.stop)

    def now(self):
        got = pet.now()
        return got["state"], got["text"]

    def key(self, days=None, state="живой"):
        expires = "" if days is None else (date.today() + timedelta(days=days)).isoformat()
        return {"state": state, "expires": expires, "history": {}}

    def test_quiet(self):
        self.assertEqual(pet.now(), {"state": "sleep", "text": "Поручений нет", "until": None})

    def test_crew(self):
        for state, want in (("готово", ("sleep", "Поручений нет")),
                            ("в очереди", ("sleep", "Поручений нет")),
                            ("не вышло", ("sleep", "Не вышло: поставь стим")),
                            ("ждёт ночи", ("sleep", "На ночь отложено: 1, начну в 04:00")),
                            ("ждёт тебя", ("ask", "поставь стим")), ("работает", ("work", "поставь стим"))):
            with self.subTest(state):
                self.tasks = [{"request": "поставь  стим\n", "state": state}]
                self.assertEqual(self.now(), want)

    def test_talk_is_first(self):
        self.tasks = [{"request": "другое", "state": "ждёт тебя"}]
        out = self.talk / "out"
        with (self.talk / "lock").open("w") as lock:
            out.write_text('{"say": "Ставлю vlc"}\n')
            self.assertEqual(self.now()[0], "ask")             # замок свободен: это прошлый разговор
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(self.now(), ("work", "Ставлю vlc"))
            with out.open("a") as more:
                more.write('{"ask": "Поставить vlc?"}\nхвост без JSON\n')
            self.assertEqual(self.now(), ("ask", "Поставить vlc?"))
            out.write_text("")
            self.assertEqual(self.now(), ("work", "Думаю"))
            out.write_text('{"say": "обор')                    # строка ещё пишется
            self.assertEqual(self.now()[0], "ask")

    def test_joy_ends_by_itself(self):
        cid = journal.add("агент", "принтер не печатает", "", [("restart_unit", {"unit": "cups.service"})], None, "started")
        self.assertEqual(self.now()[0], "sleep")
        journal.finish(cid, "done")
        got = pet.now()
        self.assertEqual((got["state"], got["text"]), ("happy", "Готово: перезапустить службу печати"))
        self.assertAlmostEqual(got["until"], time.time() + pet.JOY, delta=5)
        os.utime(journal.DB, (time.time() - pet.JOY - 1,) * 2)
        self.assertEqual(self.now()[0], "sleep")
        journal.finish(cid, "reverted")
        self.assertEqual(self.now()[0], "sleep")

    def test_placed_program(self):
        """Называем программу по-русски и пробуем один раз. Без окна или со своей загрузкой не пробуем."""
        def find(package):
            known = {"kcalc": ("Калькулятор KCalc", ["kcalc"]), "steam": ("Steam", ["/usr/bin/steam-runtime"])}
            if package not in known:
                raise pet.hands.Skip("без окна")
            return known[package]

        with mock.patch.object(pet.hands, "find", find):
            for package, text, opens in (("kcalc", "Поставил: калькулятор KCalc", "kcalc"), ("steam", "Поставил: Steam", ""),
                                         ("htop", "Готово: установить htop", "")):
                with self.subTest(package):
                    cid = journal.add("агент", "поставить", "", [("install_package", {"package": package})], None, "done")
                    got = pet.now()
                    self.assertEqual((got["text"], got["open"], got["id"]), (text, opens, cid))

    def test_unknown_step_is_just_done(self):
        for steps in ([], [("из прошлой версии", {})]):
            journal.add("агент", "принтер не печатает", "", steps, None, "done")
            self.assertEqual(self.now(), ("happy", "Готово"))

    def test_hunger(self):
        for keys, text in (([self.key(days=2)], "Ключу осталось дней: 2"), ([self.key(days=0)], "Ключ работает последний день"),
                           ([self.key(state=pantry.EXPIRED)], "Рабочего ключа нет")):
            with self.subTest(text):
                self.keys = keys
                self.assertEqual(self.now(), ("hungry", text))
        self.keys = [self.key(days=30)]
        self.assertEqual(self.now()[0], "sleep")

    def test_long_words(self):
        self.tasks = [{"request": "слово " * 90, "state": "работает"}]
        self.assertLessEqual(len(self.now()[1]), pet.LONG)

    def test_broken_files(self):
        journal.DB.write_text("не база")
        self.assertEqual(self.now()[0], "sleep")
        (self.talk / "lock").mkdir()
        self.assertEqual(self.now()[0], "sleep")

    def test_important_events_wired_to_desktop_layer(self):
        """Проверяем подключение LayerGate в настоящем main.qml, а не только отдельный компонент."""
        main = (Path(__file__).parents[2] / "src/desktop/pet/main.qml").read_text()
        gate = main.split("LayerGate {", 1)[1].split("taskSource:", 1)[0]
        self.assertRegex(gate, r"(?m)^\s*important:\s*root\.ring\s*\|\|\s*!!root\.hearing\s*$")

    def test_shipped(self):
        """Виджет, служба и рисунки называются одинаково, а рисунок того размера, который ждёт стол."""
        src = Path(__file__).parents[2] / "src"
        self.assertEqual(json.loads((src / "desktop/pet/metadata.json").read_text())["KPlugin"]["Id"], "org.tropoklad.pet")
        self.assertIn('"tropo-pet.service"', (src / "desktop/pet/main.qml").read_text())
        for name, size in (("desk.png", (128, 72)), ("hero.png", (320, 504))):
            head = (src / "desktop/pet" / name).read_bytes()[16:24]
            self.assertEqual((int.from_bytes(head[:4]), int.from_bytes(head[4:])), size)


if __name__ == "__main__":
    unittest.main()
