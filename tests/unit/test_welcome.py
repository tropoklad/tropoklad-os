"""Проверяем настоящий QML без рабочего стола, паролей и обращений к сервисам."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

WINDOW = Path(__file__).resolve().parents[2] / "src/desktop/window"


class FirstRequest(unittest.TestCase):
    def test_local_guide(self):
        from src.tropo import known

        card = (WINDOW / "welcome.qml").read_text().split('Title { text: "Что умеет Тропо" }')[1].split("Facts {")[0]
        self.assertNotIn("visible:", card)
        draft = "С чего начать?"
        self.assertIn(f'"{draft}"', card)
        main = (WINDOW / "main.qml").read_text()
        self.assertIn(f'goal.text = "{draft}"', main)
        self.assertEqual(known.help_text(draft), known.GUIDE)


@unittest.skipUnless(shutil.which("qml6") and Path("/usr/lib/qt6/qml/org/kde/plasma/plasma5support").is_dir(),
                     "нужны QML и Plasma")
class Welcome(unittest.TestCase):
    def show(self, filename, script, *args):
        with tempfile.TemporaryDirectory() as tmp:
            folder = shutil.copytree(WINDOW, Path(tmp) / "window")
            for path in folder.glob("*.qml"):
                source = path.read_text().replace('engine: "executable"', 'engine: ""')
                if path.name == filename:
                    source = source.rstrip()[:-1] + '''
    Timer {
        interval: 120
        running: true
        onTriggered: {
            function has(item, text) {
                if (!item.visible) return false;
                if (item.text === text) return true;
                for (const child of item.children)
                    if (has(child, text)) return true;
                return false;
            }
            ''' + script + '''
            console.log("passed");
            Qt.quit();
        }
    }
    }'''
                path.write_text(source)
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software", QT_FORCE_STDERR_LOGGING="1",
                       XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp, XDG_RUNTIME_DIR=tmp)
            run = subprocess.run(["qml6", "-a", "widget", folder / filename, "--", *args, tmp],
                                 env=env, capture_output=True, timeout=8, text=True, check=False)
            self.assertIn("qml: passed", run.stderr, run.stderr)

    def test_closing_ends_first_login(self):
        """Настоящее окно закрывают сразу после открытия: window видит ноль и убирает ярлык первого входа."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            folder = shutil.copytree(WINDOW, home / "tropo/window")
            for path in folder.glob("*.qml"):
                source = path.read_text().replace('engine: "executable"', 'engine: ""')
                if path.name == "welcome.qml":
                    source = source.rstrip()[:-1] + "Timer { interval: 300; running: true; onTriggered: root.close() }\n}"
                path.write_text(source)
            script = WINDOW.parents[1] / "lib/window"
            for name, text in (("window", script.read_text().replace("/usr/share/tropo/window", str(folder))),
                               ("busctl", "#!/bin/bash\n[[ $* == *isShuttingDown* ]] && echo 'b false'\n")):
                (home / name).write_text(text)
                (home / name).chmod(0o755)
            entry = home / "autostart/tropo-first-login.desktop"
            entry.parent.mkdir()
            entry.touch()
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software", QT_FORCE_STDERR_LOGGING="1",
                       XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp, XDG_RUNTIME_DIR=tmp, PATH=f"{tmp}:{os.environ['PATH']}")
            run = subprocess.run([home / "window", "welcome"], env=env, capture_output=True, timeout=20, text=True, check=False)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertFalse(entry.exists(), run.stderr)

    def test_windows(self):
        self.show("welcome.qml", '''
            root.go(1);
            if (has(page, "Забрать файлы из Windows")) return Qt.quit();
            root.windowsDisk = true;
            if (!has(page, "Забрать файлы из Windows") || has(page, "Скопировать выбранное")) return Qt.quit();
            root.expanded = true;
            root.migration = {found:true, rows:[{id:"abc", text:"Вера, документы"}], note:"Подсказка"};
            root.picked = ["abc"];
            if (!has(page, "Вера, документы") || !has(page, "Скопировать выбранное")) return Qt.quit();
            root.moveJob = "123";
            root.moveText = "Копирую";
            if (!has(page, "Остановить") || !has(page, "Копирую")) return Qt.quit();
        ''')

    def test_windows_result_is_scrolled_into_view(self):
        self.show("welcome.qml", '''
            root.go(1);
            root.windowsDisk = root.expanded = true;
            const rows = Array(9).fill(0).map((x, i) => ({id:String(i), text:"Папка " + i}));
            root.migration = {found:true, rows:rows, note:"Подсказка"};
            root.moveText = "Копирую";
            const wait = Qt.createQmlObject("import QtQuick; Timer { interval: 300; running: true }", root);
            wait.triggered.connect(() => {
                if (wait.interval === 300) {
                    view.contentY = 0;
                    root.moveText = Array(6).fill("Строка").join("\\n") + "\\nПолный список";
                    wait.interval = 301;
                    return wait.restart();
                }
                function find(item) {
                    if (item.text === root.moveText) return item;
                    for (const child of item.children) { const hit = find(child); if (hit) return hit; }
                    return null;
                }
                const item = find(page), end = item.mapToItem(view.contentItem, 0, item.height).y;
                if (view.contentY > 0 && end <= view.contentY + view.height) console.log("passed");
                else console.log("итог не виден", view.contentY, end, view.height);
                Qt.quit();
            });
            return;
        ''')

    def test_returning(self):
        self.show("welcome.qml", '''
            root.updateKeys([{name:"Мой сервис", state:"живой", last_ok:123}]);
            root.go(2);
            if (has(page, "Взять ключ") || !has(page, "Мой сервис работает")) return Qt.quit();
            root.go(3);
            if (!has(page, "Проверь, всё ли в порядке")) return Qt.quit();
        ''')

    def test_rejected(self):
        self.show("welcome.qml", r'''
            root.updateKeys([]);
            root.go(2);
            if (!has(page, "Взять ключ")) return Qt.quit();
            root.form = root.topic = "free";
            talk.hear('Не сохранил. Проба: ключ не подходит.\n{"fail": 1}\n{"over": true}');
            if (!talk.failed || !has(page, "Не сохранил. Проба: ключ не подходит.")) return Qt.quit();
            root.go(3);
            if (has(page, "Проверь, всё ли в порядке")) return Qt.quit();
        ''')

    def test_local_draft(self):
        self.show("welcome.qml", '''
            root.updateKeys([]);
            root.go(3);
            if (!has(page, "С чего начать?") || !root.first.endsWith(" --guide")) return Qt.quit();
        ''')
        self.show("main.qml", '''
            if (goal.text !== "С чего начать?" || talk.busy || root.wish) return Qt.quit();
        ''', "--guide")

    def test_draft(self):
        self.show("main.qml", '''
            if (goal.text !== "Проверь, всё ли в порядке" || talk.busy || root.wish) return Qt.quit();
        ''', "--first")

    def test_orders_fold(self):
        """Поручения развернули и свернули: остальное окно снова на месте."""
        self.show("main.qml", '''
            if (crew.visible) return Qt.quit();
            crew.open();
            if (!crew.visible || crew.height < crew.parent.height / 2) return Qt.quit();
            crew.rows = [{request:"почини звук", state:"готово", roles:"", details:"", actions:[]}];
            const toggle = crew.children[0].children[0];
            toggle.checked = false;
            if (!crew.visible) return Qt.quit();
            const small = crew.height;
            toggle.checked = true;
            if (crew.height < crew.parent.height / 2) return Qt.quit();
            toggle.checked = false;
            if (crew.height > small + 1) return Qt.quit();
        ''')

    def test_no_promises_without_feed(self):
        """Ленты нет: про «Находки» только «В разработке», клуб подключать не зовём. Появилась: всё на месте."""
        old = "На рабочем столе справа: бесплатные нейросети, пробные периоды и раздачи. Обновляются сами."
        self.show("welcome.qml", f'''
            root.go(2);
            if (has(page, "Клуб")) return Qt.quit();
            root.clubFeed = true;
            if (!has(page, "Клуб")) return Qt.quit();
            root.go(3);
            if (!has(page, "В разработке.") || has(page, "{old}")) return Qt.quit();
            root.feed = true;
            if (has(page, "В разработке.") || !has(page, "{old}")) return Qt.quit();
        ''')

    def test_request_below_the_rest_behind_a_button(self):
        """Поле внизу, ответ прямо над ним, пять кнопок под «Настроить». Отправил просьбу: снова тропа."""
        self.show("main.qml", '''
            root.ready = true;
            talk.result = "Звук включил.";
            const top = item => item.mapToItem(crew.parent, 0, 0).y;
            const wait = Qt.createQmlObject("import QtQuick; Timer { interval: 300; running: true }", root);
            wait.triggered.connect(() => {       // место под ответ окно выделяет не сразу
                if (!has(now, "Звук включил.") || top(now) < top(path) || top(now) > top(goal)) return Qt.quit();
                if (!path.visible || updates.visible || reportCard.visible) return Qt.quit();
                tune.checked = true;
                if (path.visible || !updates.visible || !reportCard.visible) return Qt.quit();
                goal.text = "пропал звук";
                root.send();
                if (tune.checked || !path.visible) return Qt.quit();
                crew.replaceKey();
                if (!tune.checked) return Qt.quit();
                console.log("passed");
                Qt.quit();
            });
            return;
        ''')

    def test_empty_then_found(self):
        self.show("welcome.qml", '''
            root.updateKeys([]);
            root.go(2);
            root.form = "free";
            if (!has(page, "Ищу, обычно пара минут. Список обновится сам. Можешь идти дальше.")) return Qt.quit();
            root.noFeed = true;
            if (has(page, "Ищу, обычно пара минут. Список обновится сам. Можешь идти дальше.")) return Qt.quit();
            root.noFeed = false;
            root.offers = [{name:"Первый", note:"Карта не нужна", warn:"может учиться на присланном"}];
            if (!has(page, "Открыть страницу") || !has(page, "Вставить ключ")) return Qt.quit();
            if (!has(page, "Карта не нужна") || !has(page, "Сервис может учиться на присланном.")) return Qt.quit();
            root.updateKeys([{name:"Первый", state:"отдыхает", last_ok:123}]);
            if (root.form || has(page, "Взять ключ")) return Qt.quit();
        ''')
