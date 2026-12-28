"""Руки малыша: настоящий стол и настоящая система не трогаются, вместо команд записи о них."""

import json
import math
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_malysh_memory
import test_tropo  # noqa: F401

from tropo import pantry
from tropo.malysh import STRANGER, desk, memory, talk

APPS = {
    "org.kde.kcalc": ("KCalc", "Инженерный калькулятор"),
    "org.kde.konsole": ("Konsole", "Терминал"),
    "chromium": ("Chromium", "Веб-браузер"),
    "firefox": ("Firefox", "Веб-браузер"),
    "libreoffice-writer": ("LibreOffice Writer", "Текстовый процессор"),
    "libreoffice-calc": ("LibreOffice Calc", "Электронные таблицы"),
    "code": ("Visual Studio Code", "Редактор кода"),
}


class Desk(test_malysh_memory.Memory):
    """Наследует поддельную Кладовую, проверки памяти второй раз не гоняет."""

    def setUp(self):
        super().setUp()
        folder = self.home / "share/applications"
        folder.mkdir(parents=True)
        for name, (title, kind) in APPS.items():
            (folder / f"{name}.desktop").write_text(
                f"[Desktop Entry]\nType=Application\nName={title}\nGenericName[ru]={kind}\nExec={name} %U\n"
            )
        (folder / "hidden.desktop").write_text("[Desktop Entry]\nType=Application\nName=Тайная\nExec=x\nNoDisplay=true\n")
        (folder / "broken.desktop").write_text("чушь")
        self.enterContext(patch.dict(os.environ, XDG_DATA_HOME=str(self.home / "share"), XDG_DATA_DIRS=str(self.home / "none")))
        self.ran, self.replies = [], {}
        self.enterContext(patch.object(desk, "sh", self.sh))
        self.enterContext(patch.object(desk.time, "sleep", lambda _: None))
        self.level, self.muted = 40, False

    def sh(self, *command, timeout=10, stdin=None):
        self.ran.append(command)
        line = " ".join(command)
        for start, reply in self.replies.items():
            if line.startswith(start):
                return reply() if callable(reply) else reply
        if line.startswith("wpctl set-volume"):
            self.level = int(command[-1].rstrip("%"))
        elif line.startswith("wpctl set-mute"):
            self.muted = command[-1] == "1"
        elif line.startswith("wpctl get-volume"):
            return 0, f"Volume: {self.level / 100:.2f}" + (" [MUTED]" if self.muted else "")
        return 0, ""

    def called(self, start):
        return [c for c in self.ran if " ".join(c).startswith(start)]

    def model(self, *calls, said=None):
        """Следующий ответ нейросети: просьба позвать инструменты."""
        message = {"role": "assistant", "content": said}
        if calls:
            message["tool_calls"] = [
                {"id": str(i), "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
                for i, (n, a) in enumerate(calls)
            ]
        self.enterContext(patch.object(talk, "ask", side_effect=[message]))

    # ---------- просьбы, которые понимаем без нейросети

    def test_quick(self):
        for text, want in {
            "Громкость 30": ("volume", {"to": 30}),
            "сделай звук на 55%": ("volume", {"to": 55}),
            "потише": ("volume", {"by": -10}),
            "сделай погромче, пожалуйста": ("volume", {"by": 10}),
            "выключи звук": ("volume", {"mute": True}),
            "верни звук": ("volume", {"mute": False}),
            "пауза": ("player", {"do": "pause"}),
            "следующий трек": ("player", {"do": "next"}),
            "продолжи музыку": ("player", {"do": "play"}),
            "таймер на 5 минут": ("remind", {"text": "Время вышло", "seconds": 300}),
            "засеки полчаса": ("remind", {"text": "Время вышло", "seconds": 1800}),
            "напомни через минуту": ("remind", {"text": "", "seconds": 60}),
            "Напомни мне через 2 часа позвонить маме": ("remind", {"text": "позвонить маме", "seconds": 7200}),
            "напомни выключить чайник через десять минут": ("remind", {"text": "выключить чайник", "seconds": 600}),
            "покажи напоминания": ("reminders", {"do": "list"}),
            "отмени все напоминания": ("reminders", {"do": "cancel"}),
            "стол 3": ("desktop", {"to": "3"}),
            "перейди на второй стол": ("desktop", {"to": "2"}),
            "следующий рабочий стол": ("desktop", {"to": "next"}),
            "что упало?": ("services", {}),
            "отмени": ("undo", {}),
            "Тропо, открой калькулятор!": ("open_app", {"name": "калькулятор"}),
            "запусти программу konsole": ("open_app", {"name": "konsole"}),
            "открой загрузки": ("open_folder", {"name": "downloads"}),
            "открой папку документы": ("open_folder", {"name": "documents"}),
            "открой ya.ru": ("open_site", {"url": "ya.ru"}),
            "проверь калькулятор": ("try_app", {"name": "калькулятор"}),
            "добавь ключ": ("open_pantry", {}),
            "Открой Кладовую": ("open_pantry", {}),
        }.items():
            self.assertEqual(desk.quick(text), [want], text)
        for text in (
            "открой мне душу",
            "какая громкость лучше",
            "открой глаза",
            "стол купить",
            "через минуту",
            "напомни, как звали кота",
            "открой libreoffice",
            "удали мои документы",
            "выполни команду rm -rf ~",
            "отмени подписку",
            "пауза в музыке это что",
            "5 минут",
        ):
            self.assertEqual(desk.quick(text), [], text)

    def test_install_without_brain(self):
        """Ключа ещё нет, а программу поставить уже можно."""
        def hit(package, rank=0):
            return SimpleNamespace(package=package, name=package, summary="", rank=rank)

        shelf = {"калькулятор": [hit("gnome-calculator"), hit("kalk"), hit("kcalc", 2)], "vlc": [hit("vlc")],
                 "фотошоп": [hit("gimp", 1), hit("krita", 1)], "музыку погромче": []}
        programs = SimpleNamespace(search=lambda name: shelf.get(name))
        with patch.object(desk, "_tropo", lambda: (None, programs)):
            for text, alone, want in (
                ("поставь калькулятор", False, "калькулятор"),
                ("Тропо, установи мне программу VLC!", False, "vlc"),
                ("поставь фотошоп", False, ""),                # похожее с нейросетью выберет она
                ("поставь фотошоп", True, "фотошоп"),
                ("поставь музыку погромче", True, ""),
                ("поставь что-нибудь для рисования по клеточкам", True, ""),
            ):
                calls = [c for c in desk.quick(text, alone=alone) if c[0] == "install"]
                self.assertEqual(calls, [("install", {"name": want})] if want else [], text)
        self.assertEqual([h.package for h in desk._exact("калькулятор", shelf["калькулятор"])], ["kcalc"])
        self.assertEqual(desk.quick("удали калькулятор"), [("remove", {"name": "калькулятор"})])
        self.assertEqual(desk.quick("открой фотошоп", alone=True), [("open_app", {"name": "фотошоп"})])     # скажет, что нет

    def test_find_app(self):
        names = {
            w: [a.id for a in desk.find_app(w)]
            for w in ("калькулятор", "KCalc", "терминал", "вс код", "firefox", "таблицы", "тайная", "", "нетакой")
        }
        self.assertEqual(
            names,
            {
                "калькулятор": ["org.kde.kcalc"],
                "KCalc": ["org.kde.kcalc"],
                "терминал": ["org.kde.konsole"],
                "вс код": ["code"],
                "firefox": ["firefox"],
                "таблицы": ["libreoffice-calc"],
                "тайная": [],
                "": [],
                "нетакой": [],
            },
        )
        self.assertEqual(len(desk.find_app("libreoffice")), 2)
        self.replies["xdg-settings"] = 0, "chromium.desktop"
        self.assertEqual([a.id for a in desk.find_app("браузер")], ["chromium"])

    # ---------- «сделал» только по делу

    def test_open_app_says_the_truth(self):
        states = iter(
            ["", "app-org.kde.kcalc@1.service loaded active running x", "app-org.kde.kcalc@1.service loaded active running x"]
        )
        self.replies["systemctl --user list-units"] = lambda: (0, next(states))
        self.assertEqual(desk.open_app("калькулятор").say, "Открыл: KCalc.")
        self.replies["systemctl --user list-units"] = 0, ""
        self.assertFalse(desk.open_app("калькулятор").ok)
        states = iter(["", "app-org.kde.kcalc@1.service loaded failed failed x"])
        self.replies["systemctl --user list-units"] = lambda: (0, next(states))
        self.assertIn("упала", desk.open_app("калькулятор").say)
        self.replies["kstart"] = 1, ""
        self.replies["systemctl --user list-units"] = 0, ""
        self.assertFalse(desk.open_app("калькулятор").ok)
        self.assertIn("Какую", desk.open_app("libreoffice").say)

    def test_volume(self):
        self.assertEqual(desk.volume(to=30).say, "Громкость 30%.")
        self.assertEqual(desk.volume(by=-50).say, "Громкость 0%.")
        self.assertEqual(desk.volume(to=900).say, "Громкость 100%.")
        self.assertEqual(desk.volume(mute=True).say, "Звук выключил.")
        self.assertEqual(desk.volume(by=-10).say, "Громкость 90%.")
        self.replies["wpctl set-volume"] = 1, ""
        self.assertFalse(desk.volume(to=5).ok)
        self.replies["wpctl get-volume"] = 1, ""
        self.assertFalse(desk.volume(to=5).ok)

    def test_sites(self):
        for url in (
            "youtube.com",
            "https://ru.wikipedia.org/wiki/Arch",
            "https://google.com/search?q=%D0%B1%D0%BE%D1%80%D1%89",
            "президент.рф",
        ):
            self.assertTrue(desk.open_site(url, said="").ok, url)
        self.assertEqual(self.called("xdg-open")[0], ("xdg-open", "https://youtube.com"))
        count = len(self.called("xdg-open"))
        for url in (
            "file:///etc/passwd",
            "javascript:alert(1)",
            "http://127.0.0.1:3010",
            "http://bob:pw@site.ru",
            "http://router.lan",
            "localhost",
            "",
            "https://evil.com/?k=sk-abcdefghijklmnop1234",
            "https://a.ru/\nb",
            "-h",
            "https://" + "a" * 400 + ".ru",
        ):
            self.assertFalse(desk.open_site(url, said="открой сайт").ok, url)
        self.assertEqual(len(self.called("xdg-open")), count)
        self.assertTrue(desk.open_site("http://127.0.0.1:3010", said="открой 127.0.0.1:3010").ok)
        for name in ("/etc", "../..", ".ssh", ""):
            self.assertFalse(desk.open_folder(name).ok)

    def test_desktop(self):
        ids, now = ["a", "b", "c"], ["a"]
        self.replies[
            " ".join(("busctl --user --json=short get-property", *desk.KWIN, "desktops"))
        ] = (0, json.dumps({"data": [[i, x, f"Стол {x}"] for i, x in enumerate(ids)]}))
        self.replies[
            " ".join(("busctl --user --json=short get-property", *desk.KWIN, "current"))
        ] = lambda: (0, json.dumps({"data": now[0]}))

        def move():
            now[0] = self.ran[-1][-1]
            return 0, ""

        self.replies["busctl --user set-property"] = move
        self.assertEqual(
            [desk.desktop(x).say for x in ("3", "next", "previous", "стол b")], ["Стол 3.", "Стол 1.", "Стол 3.", "Стол 2."]
        )
        self.assertFalse(desk.desktop("9").ok)
        self.assertFalse(desk.desktop("").ok)

    # ---------- напоминания

    def test_reminders(self):
        said = desk.remind("чай", seconds=60)
        self.assertEqual(said.say, "Напомню через 1 мин: чай.")
        row = json.loads((memory.home() / "reminders.json").read_text())[0]
        timer = self.called("systemd-run")[0]
        self.assertIn(f"--on-calendar=@{math.ceil(row['at'])}", timer)
        self.assertIn(f"--unit={desk.UNIT}{row['id']}", timer)
        self.assertEqual(desk.news(), "")
        self.assertEqual(len(self.called("systemd-run")), 2)  # будильник пропал вместе с перезагрузкой: завели снова
        self.replies["systemctl --user list-units"] = 0, f"{desk.UNIT}{row['id']}.timer loaded active waiting"
        desk.news()
        self.assertEqual(len(self.called("systemd-run")), 2)
        self.assertIn("чай", desk.reminders().say)
        with patch.object(desk.time, "time", return_value=time.time() + 600):
            self.assertEqual(desk.news(), "чай (было 9 мин назад)")
            self.assertEqual(desk.news(), "")
        for bad in ({"seconds": -5}, {"at": "2020-01-01 10:00"}, {"at": "завтра"}, {}, {"seconds": 10**9}):
            self.assertFalse(desk.remind("x", **bad).ok, bad)
        (
            desk.remind("раз", seconds=100),
            desk.remind("два", at=time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() + 90000))),
        )
        self.assertEqual(desk.reminders("cancel").say, "Снял напоминания: 2.")
        self.assertEqual(desk.reminders().say, "Напоминаний нет.")
        self.replies["systemd-run"] = 1, ""
        self.assertIn("с задержкой", desk.remind("не заведётся", seconds=60).say)      # запись цела, её подберёт виджет
        self.assertIn("не заведётся", desk.reminders().say)

    def test_fire_without_widget(self):
        desk.remind("чай", seconds=60)
        number = json.loads((memory.home() / "reminders.json").read_text())[0]["id"]
        desk.fire(number)
        self.assertFalse(self.called("notify-send"))        # срок ещё не вышел
        with patch.object(desk.time, "time", return_value=time.time() + 61):
            desk.fire(number)
            desk.fire(number)
        self.assertEqual(self.called("notify-send")[0][-1], "чай")
        self.assertEqual(len(self.called("notify-send")), 1)

    # ---------- с вопросом

    window = True  # есть ли программа в каталоге с окнами

    def ask_install(self):
        class Refused(Exception):
            pass

        hit = type("Hit", (), {"package": "kcolorchooser", "name": "KColorChooser", "summary": "Выбор цвета", "rank": 0})
        act = type("Act", (), {"check": staticmethod(lambda a: a)})
        actions = type("actions", (), {"ALL": {"install_package": act, "remove_package": act}, "Refused": Refused})
        programs = type(
            "programs",
            (),
            {
                "search": staticmethod(lambda _: [hit]),
                "_SAME": {},
                "PACKAGE": desk.re.compile("[a-z-]+"),
                "windowed": staticmethod(lambda _: self.window),
            },
        )
        self.enterContext(patch.object(desk, "_tropo", lambda: (actions, programs)))
        self.replies["pacman -Q "] = 1, ""
        self.model(("install", {"name": "kcolorchooser"}))
        done = talk.answer("поставь kcolorchooser")
        self.assertTrue(done.ask)
        self.assertIn("Поставить KColorChooser?", done.say)
        self.assertFalse(self.called("pkexec"))

    def test_no_changes_nothing(self):
        self.ask_install()
        self.assertEqual(talk.answer("Нет").say, "Хорошо, ничего не трогаю.")
        self.assertFalse(self.called("pkexec"))
        self.assertFalse(desk.pending())
        self.assertFalse(talk.decide(True).ok)  # после «Нет» старое «Да» не срабатывает
        self.assertFalse(self.called("pkexec"))

    def test_other_talk_and_time_cancel_the_question(self):
        self.ask_install()
        talk.answer("что ты обо мне помнишь")
        self.assertFalse(talk.decide(True).ok)
        self.ask_install()
        with patch.object(desk.time, "time", return_value=time.time() + desk.PATIENCE + 1):
            self.assertFalse(talk.decide(True).ok)
        self.assertFalse(self.called("pkexec"))

    def test_yes_and_undo(self):
        self.ask_install()
        self.replies["pkexec"] = 0, 'шум\n{"ok": true, "id": 7, "proven": true}'
        self.assertEqual(
            talk.answer("да").say,
            "Поставил KColorChooser, проверил. Открыть: скажи «открой KColorChooser». "
            "Вернуть как было: скажи «отмени».",
        )
        self.assertTrue(talk.answer("отмени").ask)
        self.assertEqual(desk.pending()["args"], {"id": 7})
        self.assertIn("ернул всё", talk.decide(True).say)
        self.assertFalse(talk.answer("отмени").ask)

    def test_yes_but_failed(self):
        for reply, word in (
            ((0, '{"ok": false, "id": 7}'), "вернул всё как было"),
            ((1, ""), "не понял почему"),
            ((0, "[]"), "не понял почему"),
            ((0, '{"ok": false, "why": "Снимок системы не вышел, поэтому ничего не менял."}'), "Снимок"),
            ((0, '{"ok": true, "id": 7, "proven": false}'), "не сошлась"),
        ):
            self.ran.clear()
            self.ask_install()
            self.replies["pkexec"] = reply
            done = talk.decide(True)
            self.assertFalse(done.ok)
            self.assertIn(word, done.say)

    def test_password_needed(self):
        self.replies["pkcheck"] = 1, ""
        with self.assertRaises(AssertionError):
            self.ask_install()
        self.assertFalse(desk.pending())

    def test_owner_wants_a_password(self):
        """Хозяин сам включил пароль правилом polkit: спрашиваем как обычно, а закрыл окно с паролем, ничего не делаем."""
        self.replies["pkcheck"] = 2, ""
        for code in (126, 127):
            self.ran.clear()
            self.ask_install()
            self.replies["pkexec"] = code, ""
            done = desk.decide(True)
            self.assertFalse(done.ok)
            self.assertIn("Без разрешения не могу", done.say)

    def test_guest_is_told_at_once(self):
        """Не хозяин: ни вопроса, ни обещания, ни похода за правами. Остальное работает."""
        self.wheel = False
        self.assertEqual(talk.answer("удали калькулятор").say, STRANGER)
        for name, args in (("install", {"name": "vlc"}), ("remove", {"name": "KCalc"}), ("restart_service", {"name": "cups"})):
            done = desk.do([(name, args)], "")
            self.assertEqual((done.say, done.ok, done.ask), (STRANGER, False, False), name)
        self.assertEqual(desk.open_app("фотошоп").say, "Программы «фотошоп» у тебя не нашёл. " + STRANGER)
        self.assertFalse(desk.pending())
        self.assertFalse(self.called("pkexec"))
        talk.answer("что ты умеешь?")
        prompt = self.gate.calls[-1]["messages"][0]["content"]
        self.assertIn(talk.GUEST, prompt)
        self.assertNotIn(talk.MORE, prompt)
        with patch.object(talk, "KEY", self.home / "нет"), patch.object(pantry, "summary", return_value={"services": []}):
            self.assertNotIn("поставить", talk.answer("привет").say)
        self.assertTrue(desk.do([("volume", {"to": 30})], "").ok)

    def test_part_of_the_system_needs_the_window(self):
        self.window = False
        with self.assertRaises(AssertionError):
            self.ask_install()
        self.assertFalse(desk.pending())
        self.assertFalse(self.called("pkexec"))

    def test_folders_as_people_say(self):
        for wish, folder in (("открой домашнюю папку", "home"), ("открой мою домашнюю папку", "home"), ("открой файлы", "home"),
                             ("открой рабочий стол", "desktop"), ("открой папку рабочего стола", "desktop"),
                             ("открой мои документы", "documents"), ("покажи документы", "documents"),
                             ("открой папку загрузок", "downloads"), ("зайди в загрузки", "downloads"),
                             ("открой папку с моими фотками", "pictures"), ("открой фотографии", "pictures"),
                             ("открой мне корзину", "trash"), ("открой папку с музыкой", "music")):
            self.assertEqual(desk.quick(wish), [("open_folder", {"name": folder})], wish)
        for wish in ("открой фотошоп", "открой видеоредактор", "открой документацию", "открой рабочий стол 2"):
            self.assertNotEqual([name for name, _ in desk.quick(wish, alone=True)], ["open_folder"], wish)
        self.assertEqual(desk.quick("открой папку проекты"), [])        # пусть подумает нейросеть
        said = desk.do(desk.quick("открой папку проекты", alone=True), "").say
        self.assertIn("Открываю только обычные папки", said)            # а не «поставь папку проекты»

    def test_only_known_tools(self):
        self.assertFalse({"run_command", "write_config"} & {t["function"]["name"] for t in desk.TOOLS})
        # Страницы настроек нейросеть видит, только когда просят о них, а уточняющий вопрос задаём сами.
        self.assertEqual({t["function"]["name"] for t in desk.TOOLS} | {"open_settings", "vopros", "help_local", "confirm"},
                         set(desk.HANDS))

    # ---------- разговор с руками

    def test_deeds_go_back_as_deeds(self):
        self.model(("volume", {"to": 20}), ("volume", {"mute": True}))
        self.assertEqual(talk.answer("сделай тихо-тихо").say, "Громкость 20%.\nЗвук выключил.")
        past, _ = memory.recall()
        self.assertEqual([m["role"] for m in past], ["user", "assistant", "tool", "tool", "assistant"])
        self.assertEqual(past[1]["tool_calls"][0]["function"]["name"], "volume")
        self.assertEqual({m["content"] for m in past if m["role"] == "tool"}, {"готово"})

    def test_empty_boast(self):
        """«Открыл», а инструмент не вызван: переспрашиваем, второй раз не верим."""
        call = {"content": None, "tool_calls": [{"function": {"name": "volume", "arguments": '{"to": 10}'}}]}
        with patch.object(talk, "ask", side_effect=[{"content": "Открыл калькулятор!"}, call]):
            self.assertEqual(talk.answer("сделай как надо").say, "Громкость 10%.")
        with patch.object(talk, "ask", side_effect=[{"content": "Готово, поставил."}, {"content": "Уже поставил."}]):
            self.assertIn("ничего не сделал", talk.answer("сделай как надо").say)
        for text in (
            "Я бы открыл окно и проветрил.",
            "Кто открыл Америку? Колумб.",
            "Умею открывать программы.",
            "Файлы удалить не могу.",
        ):
            self.assertIsNone(talk.CLAIM.search(text), text)

    def test_service_without_tools(self):
        with patch.object(talk, "ask", side_effect=[talk.Unfit("x"), {"content": "привет"}]) as ask:
            self.assertEqual(talk.answer("поболтаем").say, "привет")
            self.assertNotIn("tools", ask.call_args.kwargs)

    def test_names_stay_home(self):
        self.replies["systemctl --failed"] = 0, "sekretnaya-sluzhba.service loaded failed failed Тайна"
        self.assertIn("sekretnaya-sluzhba", talk.answer("что упало?").say)
        talk.answer("привет")
        self.assertNotIn("sekretnaya", self.sent())
        self.assertIn("Показал упавшие службы", self.sent())

    def test_bad_calls(self):
        for name, args in (
            ("run_command", {"command": "id"}),
            ("volume", {"to": "громко"}),
            ("open_app", {"лишнее": 1}),
            ("desktop", {"to": None}),
        ):
            self.assertFalse(desk.do([(name, args)], "").ok, name)
        self.assertEqual(talk._calls({"tool_calls": [{"function": {"name": "x", "arguments": "{"}}, {}, None]}), [])
        self.assertEqual(talk._calls({"tool_calls": None}), [])


# Наследнику нужна только поддельная Кладовая, проверки памяти второй раз не гоняем.
for name in [n for n in dir(test_malysh_memory.Memory) if n.startswith("test_")]:
    setattr(Desk, name, None)

if __name__ == "__main__":
    unittest.main()
