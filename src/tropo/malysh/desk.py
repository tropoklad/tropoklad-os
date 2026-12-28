"""Руки малыша на рабочем столе.

Простое делаем сразу: программа, сайт, папка, громкость, музыка, таймер, стол. Установку и перезапуск службы сначала
спрашиваем, а выполняет их движок Тропо: со снимком, проверкой и отменой. Других рук нет: ни консоли, ни файлов человека.

Слова «сделал» говорит этот код, и только когда проверил. Нейросеть получает короткий итог или запрет: ни имён файлов,
ни журналов, ни названий служб к ней не уходит.
"""
import fcntl
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from . import STRANGER, launch, live, memory, owner

ME = "/usr/lib/tropo/malysh"
HAND = "/usr/lib/tropo/hand"
DOOR = "org.tropoklad.hand"                    # действие polkit: что за ним, написано в root.py
UNIT = "tropo-napomni-"                        # по этому имени виджет узнаёт, что пора показать напоминание
PATIENCE = 300                                 # столько секунд ждём «Да»
LONGEST = 366 * 86400


@dataclass
class Result:
    say: str                                   # человеку
    ok: bool = True
    ask: bool = False                          # ждём «Да» или «Нет»
    keep: str = ""                             # что оставить в памяти вместо say, если в say есть лишнее для нейросети
    calls: list = field(default_factory=list)
    blocked: bool = False
    local: bool = False                        # после диагностики не вызываем нейросеть для сжатия памяти


def sh(*command: str, timeout: float = 10, stdin: str | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run(command, capture_output=True, text=True, timeout=timeout, input=stdin, check=False)
        return p.returncode, p.stdout.strip()
    except subprocess.TimeoutExpired:
        return 124, ""
    except (OSError, subprocess.SubprocessError):
        return 127, ""


def _tropo():
    from .. import actions, programs  # движок грузится заметно дольше самого ответа: берём, только когда нужен
    return actions, programs


def _load(name: str, default):
    try:
        data = json.loads((memory.home() / name).read_text())
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def _prepare(name: str, data) -> Path:
    memory.home().mkdir(mode=0o700, parents=True, exist_ok=True)
    new = memory.home() / f"{name}.new"
    with open(new, "w", opener=lambda p, f: os.open(p, f, 0o600)) as stream:
        json.dump(data, stream, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())
    return new


def _store(name: str, data) -> None:
    _prepare(name, data).replace(memory.home() / name)


# ---------- программы, сайты, папки

# Как называют по-русски то, чьё имя в меню другое. Первое найденное и открываем.
KNOWN = {
    "калькулятор": ("org.kde.kcalc",), "терминал": ("org.kde.konsole",), "консоль": ("org.kde.konsole",),
    "файлы": ("org.kde.dolphin",), "проводник": ("org.kde.dolphin",), "настройки": ("systemsettings",),
    "параметры": ("systemsettings",), "параметры системы": ("systemsettings",), "настройки системы": ("systemsettings",),
    "блокнот": ("org.kde.kwrite", "org.kde.kate"), "монитор": ("org.kde.plasma-systemmonitor",),
    "диспетчер задач": ("org.kde.plasma-systemmonitor",), "системный монитор": ("org.kde.plasma-systemmonitor",),
    "телеграм": ("org.telegram.desktop",), "телеграмм": ("org.telegram.desktop",), "телегу": ("org.telegram.desktop",),
    "хром": ("google-chrome", "chromium"), "фаерфокс": ("firefox",), "файрфокс": ("firefox",), "дискорд": ("discord",),
    "стим": ("steam",), "обс": ("com.obsproject.Studio",), "спотифай": ("spotify-launcher", "spotify"),
    "код": ("code", "code-oss"), "вс код": ("code", "code-oss"), "vscode": ("code", "code-oss"),
}


@dataclass
class App:
    id: str
    name: str
    words: str                                 # всё, по чему его ищут
    names: set[str]
    kinds: set[str] = field(default_factory=set)      # Categories из ярлыка
    blocked: bool = False


def apps() -> dict[str, App]:
    found = {}
    roots = [os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share"),
             *(os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")]
    for root in dict.fromkeys(roots):
        folder = Path(root) / "applications"
        for path in sorted(folder.glob("**/*.desktop")) if folder.is_dir() else ():
            name = str(path.relative_to(folder)).removesuffix(".desktop").replace("/", "-")
            if name in found:
                continue
            row = launch.entry(path)
            if (row.get("Type") != "Application"
                or "true" in (row.get("NoDisplay", ""), row.get("Hidden", ""))
                or not row.get("Exec")):
                found[name] = None             # человек или система спрятали его: нижний слой не показываем
                continue
            titles = [row.get(k, "") for k in ("Name[ru]", "Name", "GenericName[ru]", "GenericName")]
            names = {_plain(t) for t in titles if t} | {_plain(name), _plain(name.rpartition(".")[2])}
            words = " ".join([*names, _plain(row.get("Keywords[ru]", "") + " " + row.get("Keywords", ""))])
            found[name] = App(name, titles[0] or titles[1] or name, words, names,
                              set(row.get("Categories", "").split(";")) - {""}, launch.blocked(row, launch.command(row)))
    return {k: v for k, v in found.items() if v}


def _plain(text: str) -> str:
    return " ".join(re.findall(r"[\w+.-]+", text.casefold().replace("ё", "е")))


def find_app(wish: str) -> list[App]:
    """Одна: точно она. Несколько: выбирает человек."""
    want, rows = re.sub(r"^(?:программу|программа|приложение) ", "", _plain(wish)), apps()
    if not want:
        return []
    if want in ("браузер", "интернет", "веб-браузер"):
        chosen = sh("xdg-settings", "get", "default-web-browser")[1].removesuffix(".desktop")
        if chosen in rows:
            return [rows[chosen]]
    for name in KNOWN.get(want, ()):
        if name in rows:
            return [rows[name]]
    levels = (lambda a: want in a.names,
              lambda a: any(n.startswith(want) for n in a.names),
              lambda a: all(re.search(rf"(?<!\w){re.escape(w[:max(4, len(w) - 2)])}", a.words) for w in want.split()))
    for fits in levels:
        if hits := [a for a in rows.values() if fits(a)]:
            return sorted(hits, key=lambda a: (len(a.name), a.name))
    return []


def _units(name: str) -> dict[str, str]:
    """Службы сеанса, в которых живёт эта программа: имя и состояние."""
    rows = {}
    for line in sh("systemctl", "--user", "list-units", "--all", "--plain", "--no-legend", "app-*", "dbus-*")[1].splitlines():
        unit, _, state, *_ = line.split(None, 4)
        if name in unit.replace("\\x2d", "-"):
            rows[unit] = state
    return rows


def open_app(name: str = "", **_) -> Result:
    found = find_app(str(name))
    if not found:
        return Result(f"Программы «{str(name)[:40]}» у тебя не нашёл. "
                      + (f"Могу поискать, где взять: скажи «поставь {str(name)[:40]}»." if mine() else STRANGER), False)
    if len(found) > 1:
        return Result("Подходит несколько: " + ", ".join(a.name for a in found[:4]) + ". Какую открыть?", False)
    app = found[0]
    if app.blocked:
        return Result(launch.ONLY_HUMAN, False, blocked=True)
    before = _units(app.id)
    code, _ = sh("kstart", "--application", app.id, timeout=15)
    if code:
        return Result(f"{app.name} не запускается.", False)
    for _ in range(20):
        time.sleep(0.2)
        now = _units(app.id)
        fresh = {u: s for u, s in now.items() if u not in before}
        if "failed" in fresh.values():
            return Result(f"{app.name} запустил, а она сразу упала.", False)
        if fresh:
            time.sleep(0.5)
            if "failed" in _units(app.id).values():
                return Result(f"{app.name} запустил, а она сразу упала.", False)
            return Result(f"Открыл: {app.name}.")
    if before:
        return Result(f"{app.name} уже была открыта, позвал её вперёд.")
    return Result(f"Попросил {app.name} открыться, но пока её не вижу.", False)


def try_app(name: str = "", **_) -> Result:
    """Собственные руки Тропо: программа открывается на его экране, человек смотрит в монитор."""
    found = find_app(str(name))
    if len(found) != 1:
        return Result("Подходит несколько: " + ", ".join(a.name for a in found[:4]) + ". Какую проверить?" if found
                      else f"Программы «{str(name)[:40]}» у тебя не нашёл.", False)
    if found[0].blocked:
        return Result(launch.ONLY_HUMAN, False, blocked=True)
    code, out = sh("tropo", "try", found[0].id, timeout=120)
    if code == 0:
        return Result(f"Проверил на своём экране: {found[0].name} запускается. Нужна тебе, скажи «открой {found[0].name}».")
    return Result(out.splitlines()[-1] if code == 3 and out else f"{found[0].name} на моём экране не открылась.", False)


def use_app(name: str = "", task: str = "", **_) -> Result:
    from . import work  # тяжёлое берём, только когда оно нужно
    return work.use_app(name, task)


HOST = re.compile(r"(?:[a-z0-9а-я](?:[a-z0-9а-я-]{0,61}[a-z0-9а-я])?\.)+[a-zа-я][a-z0-9а-я-]{1,30}")


def open_site(url: str = "", said: str = "", **_) -> Result:
    url = str(url).strip()
    if "://" not in url:
        url = "https://" + url
    try:
        parts = urlsplit(url)
        host, _ = (parts.hostname or ""), parts.port
    except ValueError:
        return Result("Не понял адрес сайта.", False)
    # Домашние адреса открываем, только если их назвал сам человек.
    known = (HOST.fullmatch(host) and not host.endswith((".local", ".lan", ".internal"))) or (host and host in said)
    if (parts.scheme not in ("http", "https") or not known or parts.username is not None or len(url) > 300
            or not url.isprintable() or re.search(r'[\s"\\]', url) or memory.hide(url) != url):
        return Result("Такой адрес открывать не стану, проверь его.", False)
    if sh("xdg-open", url, timeout=20)[0]:
        return Result(f"Браузер не открыл {host}.", False)
    return Result(f"Открыл {host}.")


# В карте имена модулей из пакетов Arch, разделы из метаданных KCM и категорий systemsettings.
def _words(text: str) -> set[str]:
    text = re.sub(r"wi[-‑ ]fi|вай[-‑ ]фай", "wifi", text.casefold().replace("ё", "е"))
    forms = {"сети": "сеть", "сна": "сон", "тем": "тема", "времени": "время", "мыши": "мышь",
             "дисплей": "монитор", "дисплея": "монитор"}
    return {forms.get(w, w) for w in re.findall(r"[а-яa-z0-9_]+", text) if len(w) >= 3
            and not w.startswith(("настрой", "параметр", "откро", "покаж"))}


def settings_for(said: str) -> dict:
    """Сначала совпадения по названию и словам, затем по разделу. Учитываем окончания."""
    try:
        pages = json.loads(Path(__file__).with_name("settings.json").read_text())
    except (OSError, ValueError):
        return {}
    want = _words(said)
    scores = {}
    for module, page in pages.items():
        if not page.get("desktop", True):       # только для телефона, планшета или телевизора
            continue
        title = _words(page["name"])
        words = title | _words(" ".join(page["words"]))
        section = _words(page["section"])
        score = 3 if title and title <= want else 0
        for w in want:
            if w == module.casefold() or w in words:
                score += 4
            elif len(w) >= 4 and any(abs(len(t) - len(w)) <= 2 and t.startswith(w[:max(4, len(w) - 2)])
                                     for t in words):
                score += 2
            elif w in section:
                score += 1
        if score:
            scores[module] = score
    return {key: pages[key] for key in sorted(scores, key=scores.get, reverse=True)[:8]}


def open_settings(module: str = "", said: str = "", **extra) -> Result:
    # Повторяем отбор по словам человека. Нейросеть может прислать что угодно, даже если есть enum.
    pages = settings_for(memory.hide(said))
    if extra or not isinstance(module, str) or module not in pages:
        return Result("Такой страницы среди подходящих нет. Уточни, что открыть.", False)
    page = pages[module]
    title = page["name"]
    program = "kcmshell6" if page.get("standalone") else "systemsettings"
    if sh("systemd-run", "--user", "--collect", "--property=Type=exec", "--", program, module)[0]:
        return Result(f"Не удалось запустить «{title}».", False)
    note = " Менять здесь можешь только ты." if page["opasno"] else ""
    return Result(f"Попросил открыть «{title}»." + note)


def open_pantry(**_) -> Result:
    if sh("/usr/lib/tropo/window", "open", timeout=15)[0]:
        return Result("Окно «Тропо» не открылось. Набери в терминале: tropo keys add", False)
    return Result("Открыл. Нажми «Настроить», там «Добавить ключ». Где взять пробный: значок «НейроКаталог» на столе.")


FOLDERS = {"downloads": ("DOWNLOAD", "Загрузки"), "documents": ("DOCUMENTS", "Документы"),
           "pictures": ("PICTURES", "Изображения"),
           "music": ("MUSIC", "Музыка"), "videos": ("VIDEOS", "Видео"), "desktop": ("DESKTOP", "Рабочий стол"),
           "home": ("", "Домашняя папка"), "trash": ("", "Корзина")}
# Как эти папки называют люди. Слово целиком: «видеоредактор» и «фотошоп» это программы.
_FOLDER = {"downloads": r"загруз(?:ки|ок|ками)|скачанн\w+", "documents": r"документ(?:ы|ов|ами)|докумены",
           "pictures": r"изображени(?:я|й|ями)|картин(?:ки|ок|ками)|фото(?:графи(?:и|й|ями))?|фот(?:ки|ок|ками)",
           "music": r"музык(?:а|у|и|ой)", "videos": r"видео(?:запис\w+|ролик\w*|файл\w*)?",
           "desktop": r"рабоч(?:ий стол|его стола)", "trash": r"к[ао]рзин(?:а|у|ы|ой)", "home": r"домашн(?:яя|юю|ей)|домой|файлы"}


def _folder(words: str) -> str:
    """«Домашнюю папку», «папку с моими фотками», «мои документы»: какая это папка. Не узнал: пустая строка."""
    name = " ".join(re.sub(r"\b(?:папк[ауеи]|мо[июяеё]|моими|моих|свои|с|со)\b", " ", words).split())
    return next((folder for folder, names in _FOLDER.items() if re.fullmatch(names, name)), "")


def open_folder(name: str = "", **_) -> Result:
    if name not in FOLDERS:
        return Result("Открываю только обычные папки: загрузки, документы, картинки, музыку, видео, корзину и домашнюю.", False)
    kind, title = FOLDERS[name]
    place = "trash:/" if name == "trash" else str(Path.home()) if name == "home" else sh("xdg-user-dir", kind)[1]
    if name != "trash" and not Path(place).is_dir():
        return Result(f"Папки «{title}» у тебя нет.", False)
    return (Result(f"Открыл: {title}.") if not sh("xdg-open", place, timeout=20)[0]
            else Result(f"Не вышло открыть: {title}.", False))


# ---------- звук и музыка

SINK = "@DEFAULT_AUDIO_SINK@"


def _volume() -> tuple[int, bool] | None:
    from ..actions import parse_volume
    code, out = sh("wpctl", "get-volume", SINK)
    now = None if code else parse_volume(out)
    return (round(now[0] * 100), now[1]) if now else None


def volume(to: int | None = None, by: int | None = None, mute: bool | None = None, **_) -> Result:
    now = _volume()
    if not now:
        return Result("Не удалось узнать громкость.", False)
    if to is None and by is not None:
        to = now[0] + int(by)
    if to is not None:
        to = min(100, max(0, int(to)))
        sh("wpctl", "set-volume", SINK, f"{to}%")
        mute = False if mute is None and to else mute
    if mute is not None:
        sh("wpctl", "set-mute", SINK, "1" if mute else "0")
    now = _volume()
    if not now or (to is not None and abs(now[0] - to) > 1) or (mute is not None and now[1] != mute):
        return Result("Звук не послушался.", False)
    return Result("Звук выключил." if now[1] else f"Громкость {now[0]}%.")


PLAYER = "org.mpris.MediaPlayer2"


def _mpris(name: str, prop: str) -> str:
    code, out = sh("busctl", "--user", "--json=short", "get-property", name, "/org/mpris/MediaPlayer2", f"{PLAYER}.Player", prop)
    return out if not code else ""


def player(do: str = "", **_) -> Result:
    if do not in ("play", "pause", "next", "previous"):
        return Result("С музыкой умею: пауза, дальше, следующий и предыдущий трек.", False)
    names = [line.split()[0]
             for line in sh("busctl", "--user", "--no-legend", "--no-pager", "list")[1].splitlines()
             if line.startswith(PLAYER)]
    states = {n: _mpris(n, "PlaybackStatus") for n in names}
    playing = [n for n, s in states.items() if "Playing" in s]
    if not names or (do == "pause" and not playing):
        return Result("Сейчас ничего не играет.", False)
    if do == "play" and playing:
        return Result("Уже играет.")
    name = (playing or [n for n, s in states.items() if "Paused" in s] or names)[0]
    track = _mpris(name, "Metadata")
    if sh("busctl", "--user", "call", name, "/org/mpris/MediaPlayer2", f"{PLAYER}.Player", do.capitalize())[0]:
        return Result("Плеер не послушался.", False)
    for _ in range(10):
        time.sleep(0.2)
        state = _mpris(name, "PlaybackStatus")
        if (do == "pause" and "Playing" not in state) or (do == "play" and "Playing" in state) or (
                do in ("next", "previous") and _mpris(name, "Metadata") != track):
            return Result({"pause": "Пауза.", "play": "Играет.",
                           "next": "Включил следующий.", "previous": "Вернул предыдущий."}[do])
    return Result("Плеер промолчал, похоже, ничего не поменялось.", False)


# ---------- рабочие столы

KWIN = ("org.kde.KWin", "/VirtualDesktopManager", "org.kde.KWin.VirtualDesktopManager")


def desktop(to: str = "", **_) -> Result:
    def read(what):
        try:
            return json.loads(sh("busctl", "--user", "--json=short", "get-property", *KWIN, what)[1])["data"]
        except (ValueError, KeyError):
            return None
    rows, current = read("desktops"), read("current")
    if not rows or not current:
        return Result("Не вижу рабочих столов.", False)
    ids, to = [r[1] for r in rows], str(to).casefold().strip()
    at = ids.index(current)
    if to in ("next", "previous"):
        index = (at + (1 if to == "next" else -1)) % len(ids)
    elif re.fullmatch(r"\d{1,2}", to):
        index = int(to) - 1
    else:
        index = next((i for i, r in enumerate(rows) if to and to in r[2].casefold()), -1)
    if not 0 <= index < len(ids):
        return Result(f"Такого стола нет, всего их {len(ids)}.", False)
    sh("busctl", "--user", "set-property", *KWIN, "current", "s", ids[index])
    return Result(f"Стол {index + 1}.") if read("current") == ids[index] else Result("Стол не переключился.", False)


# ---------- напоминания: лежат в файле, будит systemd, показывает виджет

def _span(seconds: float) -> str:
    seconds = round(seconds)
    if seconds < 60:
        return f"{seconds} с"
    minutes = round(seconds / 60)
    days, hours, minutes = minutes // 1440, minutes // 60 % 24, minutes % 60
    return " ".join(f"{n} {w}" for n, w in ((days, "дн."), (hours, "ч"), (minutes, "мин")) if n)


def _arm(row: dict) -> bool:
    return not sh("systemd-run", "--user", "--collect", "--quiet",
                  f"--unit={UNIT}{row['id']}", f"--on-calendar=@{math.ceil(row['at'])}",
                  "--timer-property=AccuracySec=1s", ME, "--fire", row["id"])[0]


@contextmanager
def _queue():
    """Общий замок для виджетов, --fire и команд. Старый формат файла сохраняем."""
    folder = memory.home()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(folder / "reminders.lock", "a", opener=lambda p, f: os.open(p, f, 0o600)) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            data = json.loads((folder / "reminders.json").read_text())
        except FileNotFoundError:
            data = []
        except ValueError as error:
            raise OSError("Повреждён файл напоминаний") from error
        if not isinstance(data, list):
            raise OSError("Повреждён файл напоминаний")
        rows = [r for r in data if isinstance(r, dict) and isinstance(r.get("id"), str)
                and re.fullmatch("[a-zA-Z0-9_-]{1,64}", r["id"]) and isinstance(r.get("text"), str) and r["text"]
                and type(r.get("at")) in (int, float) and 0 < r["at"] < 253402300800]
        if data and not rows:
            raise OSError("Не удалось прочитать напоминания")
        yield sorted(rows, key=lambda r: r["at"])


def remind(text: str = "", seconds: int | None = None, at: str = "", **_) -> Result:
    now = time.time()
    try:
        if seconds is not None and not (at and str(seconds) == "0"):      # нейросеть заполняет и лишнее поле, нулём
            if type(seconds) is not int and not re.fullmatch(r"[0-9]{1,9}", str(seconds)):
                raise ValueError
            when = now + int(seconds)
        else:
            clock = str(at).replace("T", " ")
            when = datetime.strptime(clock, "%Y-%m-%d %H:%M:%S" if clock.count(":") == 2 else "%Y-%m-%d %H:%M").timestamp()
    except (ValueError, OverflowError, OSError):
        return Result("Не понял, когда напомнить. Скажи, например, через 20 минут.", False)
    if not now < when <= now + LONGEST:
        return Result("Это время уже прошло." if when <= now else "Так далеко не загадываю, до года.", False)
    text = memory.hide(" ".join(str(text).split()))[:200] or "Время вышло"
    row = {"id": secrets.token_hex(8), "at": when, "text": text}
    try:
        with _queue() as rows:
            if len(rows) >= 30:
                return Result("Уже есть 30 напоминаний. Скажи «покажи напоминания».", False)
            _store("reminders.json", [*rows, row])
    except OSError:
        return Result("Не смог записать напоминание на диск.", False)
    armed = _arm(row)
    clock = datetime.fromtimestamp(when)
    today = clock.date() - datetime.fromtimestamp(now).date()
    day = "" if not today.days else "завтра " if today == timedelta(days=1) else f"{clock:%d.%m} "
    exact = f", {day}в {clock:%H:%M}" if when - now >= 3600 else ""
    warning = "" if armed else " Будильник не завёлся. Виджет покажет с задержкой."
    return Result(f"Напомню через {_span(when - now)}{exact}: {text}.{warning}")


def reminders(do: str = "list", **_) -> Result:
    try:
        with _queue() as rows:
            if not rows:
                return Result("Напоминаний нет.")
            if do == "one" and len(rows) > 1:
                return Result("Их несколько. Снять все сразу? Напиши «отмени все напоминания».", False)
            if do not in ("one", "cancel"):
                now = time.time()
                lines = [f"• через {_span(max(1, r['at'] - now))}: {r['text']}" for r in rows]
                return Result("\n".join(lines), keep="Показал напоминания.")
            _store("reminders.json", [])
    except OSError:
        return Result("Не смог прочитать или изменить напоминания на диске.", False)
    sh("systemctl", "--user", "stop", *(f"{UNIT}{r['id']}.timer" for r in rows))
    return Result(f"Снял напоминания: {len(rows)}.")


def _message(row: dict, now: float) -> str:
    late = now - row["at"]
    return row["text"] + (f" (было {_span(late)} назад)" if late > 120 else "")


def news() -> str:
    """Виджет забирает просроченное и восстанавливает будущие таймеры после входа."""
    try:
        with _queue() as rows:
            now = time.time()
            due = [r for r in rows if r["at"] <= now]
            future = rows[len(due):]
            if due:
                _store("reminders.json", future)
    except OSError:
        return ""  # повторим при следующем опросе
    if future:
        code, out = sh("systemctl", "--user", "list-units", "--all", "--plain", "--no-legend", f"{UNIT}*.timer")
        timers = set(out.split()) if not code else set()
        for row in future:
            if f"{UNIT}{row['id']}.timer" not in timers:
                _arm(row)
    return "\n".join(_message(r, now) for r in due)


def fire(number: str) -> None:
    """Даём виджету время. Без него уведомляем сами, при отказе оставляем запись."""
    try:
        with _queue() as rows:
            if not any(r["id"] == number and r["at"] <= time.time() for r in rows):
                return
    except OSError:
        return
    for sound in ("ocean/stereo/alarm-clock-elapsed.oga", "freedesktop/stereo/alarm-clock-elapsed.oga"):
        if (path := Path("/usr/share/sounds") / sound).exists():
            sh("pw-play", "--volume=0.5", str(path), timeout=8)
            break
    time.sleep(4)
    try:
        with _queue() as rows:
            now = time.time()
            for row in rows:
                if row["id"] == number and row["at"] <= now:
                    # На полном диске не показываем то, что не сможем снять.
                    rows.remove(row)
                    new = _prepare("reminders.json", rows)
                    if not sh("notify-send", "-a", "Тропо", "-i", "tropo", "--", "Напоминание", _message(row, now))[0]:
                        new.replace(memory.home() / "reminders.json")
                    else:
                        new.unlink(missing_ok=True)
                    return
    except OSError:
        return


# ---------- проверка без ключа. В разговоре оставляем только итог, без показаний.


def _report(text: str) -> Result:
    return Result(text, keep="Показал результат проверки на этом компьютере.")


def check_sound() -> Result:
    sound = _volume()
    if sound is None:
        return _report("Не удалось узнать громкость. Проверь подключение и выбери выход в настройках звука.")
    level, muted = sound
    if muted:
        return _report(f"Звук выключен, громкость {level}%. Скажи «включи звук».")
    if level < 5:
        return _report(f"Громкость всего {level}%. Скажи «звук 40%».")
    return _report(f"Звук включён, громкость {level}%. Если тихо, проверь выход и громкость программы в настройках звука.")


def check_internet() -> Result:
    """Только последние показания NetworkManager. Сами в сеть не выходим."""
    nm = "org.freedesktop.NetworkManager"

    def read(prop):
        code, out = sh("busctl", "--system", "get-property", nm, "/org/freedesktop/NetworkManager", nm, prop, timeout=2)
        return out if not code else ""

    state = read("State")
    if state == "u 10":
        return _report("Управление сетью выключено. Проверь настройки сети и режим полёта.")
    if state == "u 20":
        return _report("Нет подключения к сети. Выбери сеть Wi-Fi или проверь кабель.")
    if state in ("u 30", "u 40"):
        return _report("Подключение меняется. Спроси ещё раз через минуту.")
    if state not in ("u 50", "u 60", "u 70"):
        return _report("Не получил состояние сети. Проверь подключение в настройках Wi-Fi и сети.")
    status = read("Connectivity")
    return _report({
        "u 1": "По данным системы выхода в интернет нет. Проверь подключение и роутер.",
        "u 2": "Сеть может требовать входа. Открой браузер и проверь страницу входа сам.",
        "u 3": "Система видит сеть, но доступ ограничен. Проверь интернет на другом устройстве в этой сети.",
        "u 4": "По последней проверке системы интернет доступен. Попробуй другой сайт.",
    }.get(status, "Подключение есть. Доступ в интернет система не подтвердила."))


def _space() -> str:
    lines = []
    for name, path in (("Домашний раздел", Path.home()), ("Система", Path("/"))):
        try:
            disk = shutil.disk_usage(path)
        except OSError:
            lines.append(f"{name} — не смог проверить место.")
            continue
        warning = " Мало места." if disk.free < 2e9 or disk.free < disk.total * .05 else ""
        lines.append(f"{name} — свободно {disk.free / 1e9:.1f} ГБ из {disk.total / 1e9:.1f}.{warning}")
    return "\n".join(lines)


def disk_space() -> Result:
    # Считаем только занятые блоки. Имена личных файлов не показываем, содержимое не читаем.
    lines = [_space()]
    end = time.monotonic() + 3
    sizes = []
    partial = False
    home = Path.home()
    for key in ("downloads", "videos", "pictures", "music", "documents", "desktop"):
        kind, title = FOLDERS[key]
        if time.monotonic() >= end:
            partial = True
            break
        code, place = sh("xdg-user-dir", kind, timeout=1)
        if code or not place:
            partial = True
            continue
        folder = Path(place)
        if folder.parent != home or folder.name == ".." or folder.is_symlink():
            partial = True
            continue
        size = 0
        pending = [folder]
        while pending:
            if time.monotonic() >= end:
                partial = True
                break
            try:
                with os.scandir(pending.pop()) as items:
                    for item in items:
                        if time.monotonic() >= end:
                            partial = True
                            pending.clear()
                            break
                        if item.is_dir(follow_symlinks=False):
                            pending.append(item.path)
                        elif item.is_file(follow_symlinks=False):
                            size += item.stat(follow_symlinks=False).st_blocks * 512
            except OSError:
                partial = True
        sizes.append((size, title))
    if sizes:
        lines.append("Примерно по папкам:")
        lines.extend(f"{title} — {size / 1e6:.0f} МБ" for size, title in sorted(sizes, reverse=True))
    if partial:
        lines.append("Часть папок не удалось учесть.")
    lines.append("Проверь загрузки и корзину. Сам ничего не удаляю.")
    return _report("\n".join(lines))


def check_computer() -> Result:
    lines = [_space()]
    try:
        data = dict(re.findall(r"^(MemTotal|MemAvailable):\s+(\d+)", Path("/proc/meminfo").read_text(), re.M))
        free = int(data["MemAvailable"]) / int(data["MemTotal"])
        lines.append(f"Память занята на {1 - free:.0%}." + (" Закрой лишние программы." if free < .1 else ""))
    except (OSError, KeyError, ValueError, ZeroDivisionError):
        lines.append("Не смог проверить память.")
    lines.extend((check_sound().say, check_internet().say, "Ничего не менял."))
    return _report("\n".join(lines))


CHECKS = {
    "check_computer": ("Проверить компьютер",
                       r"проверь (?:компьютер|комп|ноутбук|пк)|диагностика|проверка компьютера|"
                       r"(?:все|компьютер|комп|ноутбук) (?:тормозит|тупит|зависает)|тормозит"),
    "check_sound": ("Проверить звук",
                    r"нет звука|звук пропал|пропал звук|(?:ничего )?не слышно|не слышу ничего|ничего не слышу|"
                    r"колонки молчат|(?:проверь|почини|не работает) звук|звук не работает"),
    "check_internet": ("Проверить подключение к интернету",
                       r"нет (?:интернета|сети|инета)|пропал интернет|интернет (?:не работает|пропал)|"
                       r"(?:проверь|почини|не работает) (?:сеть|интернет|вай[ -]?фай|wi-?fi)|"
                       r"(?:сайты|страницы) не (?:открываются|грузятся)|не (?:открываются|грузятся) (?:сайты|страницы)"),
    "disk_space": ("Посмотреть место на диске",
                   r"(?:мало|нет|не хватает|сколько(?: свободного)?|сколько осталось) места(?: на диске)?|"
                   r"что занимает место(?: на диске)?|проверь диск|диск заполнен"),
}


# ---------- система: смотреть можно, менять только после «Да»

def services(**_) -> Result:
    names = []
    for scope in ((), ("--user",)):
        code, out = sh("systemctl", *scope, "--failed", "--plain", "--no-legend")
        if code:
            return Result("Не удалось проверить службы.", False)
        names += [line.split()[0] for line in out.splitlines() if line.strip()]
    if not names:
        return Result("Все службы живы.")
    return Result("Упали: " + ", ".join(n.removesuffix(".service") for n in names[:8]) + ".",
                  keep=f"Показал упавшие службы, их {len(names)}.")


def mine() -> bool:
    return owner(os.getuid())


def _question(text: str, action: str, args: dict, said: str) -> Result:
    if sh("pkcheck", "--action-id", DOOR, "--process", str(os.getpid()))[0] not in (0, 2):    # 2: пустят, но спросят пароль
        return Result("Отсюда мне это не разрешено. Открой окно «Тропо» и попроси там, оно спросит пароль.", False)
    _store("pending.json", {"action": action, "args": args, "said": said, "until": time.time() + PATIENCE})
    return Result(text, ask=True)


def pending() -> dict:
    row = _load("pending.json", {})
    return row if row.get("until", 0) > time.time() else {}


def drop() -> None:
    (memory.home() / "pending.json").unlink(missing_ok=True)


def _exact(name: str, hits: list) -> list:
    """Точно она. «Калькуляторов» в хранилище три, поэтому сначала тот, что родной для этого стола."""
    for known in KNOWN.get(_plain(name), ()):
        if own := [h for h in hits if h.package == known.rpartition(".")[2]]:
            return own
    return [h for h in hits if h.rank == 0]


def install(name: str = "", **_) -> Result:
    actions, programs = _tropo()
    name = str(name).strip()[:60]
    if re.fullmatch(r"(?:стим|steam)", name, re.I):
        return Result("Steam ставится вместе с обновлением всей системы. Попроси об этом в окне «Тропо».", False)
    hits = programs.search(name)
    if hits is None:
        return Result("Список программ сейчас не читается.", False)
    exact = _exact(name, hits)
    if len(exact) != 1:
        if not hits:
            return Result(f"В хранилище Arch «{name}» не нашёл.", False)
        return Result("Точно такой нет, похожие:\n" + "\n".join(f"• {h.package}: {h.summary}" for h in hits[:4])
                      + "\nСкажи «поставь» и имя.", False)
    hit = exact[0]
    if not sh("pacman", "-Q", hit.package)[0]:
        return Result(f"{hit.name} уже стоит. Открыть? Скажи «открой {hit.name}».")
    if not programs.windowed(hit.package):
        return Result(f"{hit.name} это не программа с окном, а часть системы. Такое ставят в окне «Тропо», с паролем.", False)
    try:
        args = actions.ALL["install_package"].check({"package": hit.package})
    except actions.Refused:
        return Result(f"В хранилище Arch «{name}» не нашёл.", False)
    return _question(f"Поставить {hit.name}? {hit.summary}. Сначала сниму систему, вернуть можно одним словом.",
                     "install_package", args, f"поставил {hit.name}")


def remove(name: str = "", **_) -> Result:
    actions, programs = _tropo()
    name, title = str(name).strip()[:60], ""
    package = programs._SAME.get(name.casefold(), name.casefold())
    if not programs.PACKAGE.fullmatch(package) or sh("pacman", "-Q", package)[0]:
        found = find_app(name)
        if len(found) != 1:
            return Result("Подходит несколько: " + ", ".join(a.name for a in found[:4]) + ". Какую удалить?" if found
                          else f"Программы «{name}» у тебя и так нет.", False)
        title = found[0].name
        package = sh("pacman", "-Qqo", f"/usr/share/applications/{found[0].id}.desktop")[1]
    try:
        args = actions.ALL["remove_package"].check({"package": package})
    except actions.Refused:
        return Result(f"{title or name} удалять не стану: без неё система не проживёт, или ставили её не из хранилища.", False)
    if not programs.windowed(package):
        return Result(f"{title or name} это часть системы, сам не удаляю. Попроси в окне «Тропо», там спросят пароль.", False)
    return _question(f"Удалить {title or package}? Твои файлы не трону. Сначала сниму систему, вернуть можно одним словом.",
                     "remove_package", args, f"удалил {title or package}")


def restart_service(name: str = "", **_) -> Result:
    actions, _ = _tropo()
    try:
        # Проверка строже, чем у самого действия: вход, сеть и откат не трогаем даже перезапуском.
        args = actions.check_unit_stop({"unit": str(name)})
    except actions.Refused:
        return Result(f"Службу «{str(name)[:40]}» не трону. Не удалось подтвердить, что её можно перезапустить.", False)
    word = actions.service(args["unit"])
    if not word and args["unit"] not in sh("systemctl", "--failed", "--plain", "--no-legend")[1].split():
        return Result("Перезапускаю только знакомые службы и те, что упали. Эту попроси в окне «Тропо».", False)
    title = f"службу {word} ({args['unit'].removesuffix('.service')})" if word else args["unit"].removesuffix(".service")
    return _question(f"Перезапустить {title}? Сначала сделаю снимок.", "restart_unit", args, f"перезапустил {title}")


def complaint(problem) -> Result:
    if not problem.steps:
        return Result(problem.text)
    if problem.steps == (("sound_on", {}),):
        _store("pending.json", {"action": "sound_on", "until": time.time() + PATIENCE})
        return Result(f"{problem.text.capitalize()}. Включить звук? Если громкость на нуле, поставлю 40%.", ask=True)
    if problem.steps != (("restart_unit", {"unit": problem.unit}),):
        return Result(f"{problem.text}. Можно {problem.describe()}. Повтори просьбу в окне «Тропо».", False)
    if not mine():
        return Result(f"{problem.text}. Попроси хозяина перезапустить службу.", False)
    if problem.unit not in ("cups.service", "bluetooth.service"):
        return Result(f"{problem.text}. Для перезапуска повтори просьбу в окне «Тропо».", False)
    result = restart_service(problem.unit)
    result.say = f"{problem.text}. {result.say}"
    return result


def undo(**_) -> Result:
    last = _load("last.json", {})
    if not last:
        return Result("Сам я тут ничего не менял. То, что сделано в окне «Тропо», отменяется там: "
                      "открой нужный шаг и нажми «Отменить этот шаг».", False)
    return _question(f"Вернуть как было до того, как я {last['said']}?", "undo", {"id": last["id"]},
                     f"вернул всё, как было до того, как {last['said']}")


def decide(yes: bool) -> Result:
    row = pending()
    drop()
    if not row:
        return Result("Я уже ни о чём не спрашиваю. Скажи ещё раз, что сделать.", False)
    if not yes:
        return Result("Хорошо, ничего не трогаю.")
    if "local" in row:
        return live.accept(row["local"])
    if row["action"] == "sound_on":
        from .. import actions

        if actions.ALL["sound_on"].run({}).ok and actions.proven([("sound_on", {})]):
            return Result("Звук включён.")
        return Result("Не удалось подтвердить, что звук включён.", False)
    code, out = sh("pkexec", HAND, timeout=4 * 3600, stdin=json.dumps([row["action"], row["args"]]))
    if code in (126, 127):                     # pkexec не пустил: человек закрыл окно с паролем
        return Result("Без разрешения не могу. Ничего не трогал.", False)
    try:
        got = json.loads(out.splitlines()[-1])
        if code or type(got["ok"]) is not bool:
            raise ValueError
        if got["ok"] and row["action"] != "undo" and type(got.get("id")) is not int:
            raise ValueError
    except (ValueError, IndexError, KeyError, TypeError):
        return Result("Не вышло, и я не понял почему. Загляни в окно «Тропо», там история.", False)
    if not got["ok"]:
        lost = ("Не поставилось, вернул всё как было. Так бывает без интернета "
                "или если система давно не обновлялась: обнови её и попроси ещё раз.") \
            if row["action"] == "install_package" else "Не прижилось, вернул всё как было. Подробности в окне «Тропо»."
        return Result(got.get("why") or lost, False,
                      keep="Не вышло, ничего не поменялось.")
    said = row["said"][:1].upper() + row["said"][1:]
    if row["action"] == "undo":
        _store("last.json", {})
        return Result(f"{said}.")
    _store("last.json", {"id": got["id"], "said": row["said"]})
    if got.get("proven") is not True:
        return Result("Проверка не сошлась. Для отмены скажи «отмени».", False)
    if row["action"] == "restart_unit":
        return Result(f"{said}, работает. Для отмены скажи «отмени».", keep="Служба перезапущена.")
    use = f" Открыть: скажи «открой {row['said'].removeprefix('поставил ')}»." if row["action"] == "install_package" else ""
    return Result(f"{said}, проверил.{use} Вернуть как было: скажи «отмени».")


# ---------- что видит нейросеть

def _tool(name: str, about: str, required: tuple = (), /, **params) -> dict:
    return {"type": "function", "function": {"name": name, "description": about, "parameters": {
        "type": "object", "properties": params, "required": list(required)}}}


_S, _I, _B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
TOOLS = [
    _tool("open_app", "Открыть программу на столе человека, и только. Внутри надо что-то нажать, посчитать или написать: use_app",
          ("name",), name=_S),
    _tool("try_app", "Проверить программу руками на своём маленьком экране: открыть, посмотреть, закрыть", ("name",), name=_S),
    _tool("use_app", "Поработать мышью внутри программы на своём экране: нажать кнопки, посчитать, переключить. "
          "Программа там чистая: ни файлов, "
          "ни настроек, ни интернета человека в ней нет, после работы она закрывается. task: просьба человека целиком",
          ("name", "task"), name=_S, task=_S),
    _tool("open_site", "Открыть сайт в браузере", ("url",), url=_S),
    _tool("open_pantry", "Открыть окно Тропо с Кладовой, где добавляют ключ нейросети"),
    _tool("open_folder", "Открыть папку", ("name",), name={"type": "string", "enum": list(FOLDERS)}),
    _tool("volume", "Громкость: to 0-100, или by со знаком, или mute", to=_I, by=_I, mute=_B),
    _tool("player", "Музыка и видео", ("do",), do={"type": "string", "enum": ["play", "pause", "next", "previous"]}),
    _tool("remind", "Таймер или напоминание: seconds от сейчас или at 'ГГГГ-ММ-ДД ЧЧ:ММ'", ("text",), text=_S, seconds=_I, at=_S),
    _tool("reminders", "Показать или снять все напоминания", ("do",), do={"type": "string", "enum": ["list", "cancel"]}),
    _tool("desktop", "Переключить рабочий стол: номер, имя, next или previous", ("to",), to=_S),
    *(_tool(name, title + ". Только проверка, ничего не меняет") for name, (title, _) in CHECKS.items()),
    _tool("services", "Показать человеку упавшие службы"),
    _tool("install", "Поставить программу, спросит человека", ("name",), name=_S),
    _tool("remove", "Удалить программу, спросит человека", ("name",), name=_S),
    _tool("restart_service", "Перезапустить системную службу, спросит человека", ("name",), name=_S),
    _tool("undo", "Вернуть последнее изменение малыша"),
]


def help_local() -> Result:
    return Result("Без ключа понимаю «открой загрузки», «звук 30%», «пауза», «стол 2», "
                  "«таймер на 5 минут», «покажи напоминания», «проверь компьютер», «нет звука», "
                  "«нет интернета», «мало места». Для разговора скажи «добавь ключ».")


def vopros(question: str) -> Result:
    """Уточнение не ждёт «Да» и не оставляет отложенной команды."""
    return Result(question, False)


HANDS = {f.__name__: f for f in (live.confirm, vopros, help_local, open_app, try_app, use_app, open_settings, open_pantry,
                                 open_site, open_folder, volume, player, remind, reminders, desktop, services,
                                 check_computer, check_sound, check_internet, disk_space,
                                 install, remove, restart_service, undo)}
OWNERS = {"install", "remove", "restart_service", "undo"}    # чужому сразу говорим «нет». Не пускает его root.py


def tools_for(said: str) -> list[dict]:
    pages = settings_for(said)
    if not pages:
        return TOOLS
    choices = "\n".join(f"{key} — {p['section']}, {p['name']}" for key, p in pages.items())
    return [*TOOLS, _tool("open_settings", "Открыть одну страницу Параметров системы. Меняет сам человек.\n" + choices,
                          ("module",), module={"type": "string", "enum": list(pages)})]


def do(calls: list[tuple[str, dict]], said: str) -> Result:
    """Выполнить по порядку. После вопроса или запрета ждём человека."""
    if len(calls) > 1 and any(name in CHECKS for name, _ in calls):
        return Result("Сначала попроси одну проверку. Ничего не менял.", False)
    if any(name == "open_settings" for name, _ in calls) and len(calls) != 1:
        return Result("Могу открыть только одну страницу за раз. Какую выбрать?", False)
    rows, log = [], []
    for name, args in calls[:4]:
        try:
            if name in OWNERS and not mine():
                row = Result(STRANGER, False, blocked=True)
            else:
                row = HANDS[name](**{k: v for k, v in args.items() if k != "said"},
                                  **({"said": said} if name in ("open_site", "open_settings") else {}))
        except KeyError:
            row = Result("Такого я не умею.", False)
        except Exception as error:             # одна сломанная рука не повод молчать
            print(f"{name}: {type(error).__name__}", file=sys.stderr)
            row = Result("Не вышло: что-то сломалось у меня самого.", False)
        rows.append(row)
        status = "ждём ответа человека" if row.ask else "готово" if row.ok else "не вышло"
        log.append([name, args, launch.BAN if row.blocked else status])
        if row.ask or row.blocked:
            break
    return Result("\n".join(r.say for r in rows), all(r.ok for r in rows), rows[-1].ask,
                  "\n".join(r.keep or r.say for r in rows), log, blocked=rows[-1].blocked)


# ---------- простые просьбы понимаем сами: быстрее, даром и работает без единого ключа

_N = {"одну": 1, "один": 1, "две": 2, "два": 2, "три": 3, "четыре": 4, "пять": 5,
      "десять": 10, "пятнадцать": 15, "двадцать": 20, "тридцать": 30}
_NUM = r"(\d{1,4}|" + "|".join(_N) + ")"
_TIME = rf"(?:(пол ?часа)|(?:{_NUM} ?)?(секунд[уыа]?|минут[уыа]?|час(?:а|ов)?|сек|мин|ч)\b)"
_ORDER = {"первый": "1", "второй": "2", "третий": "3", "четвертый": "4", "пятый": "5", "шестой": "6",
          "седьмой": "7", "восьмой": "8", "следующий": "next", "предыдущий": "previous"}


def _seconds(half: str, number: str, unit: str) -> int:
    if half:
        return 1800
    return (_N.get(number) or int(number or 1)) * {"с": 1, "м": 60, "ч": 3600}[unit[0]]


_LAYOUT = str.maketrans("qwertyuiop[]asdfghjkl;'zxcvbnm,.", "йцукенгшщзхъфывапролджэячсмитьбю")


def _request(text: str) -> str:
    low = " ".join(text.casefold().replace("ё", "е").split()).strip(" .!")
    if re.fullmatch(r"[a-z0-9%,;\[\]' ]+", low):
        low = low.translate(_LAYOUT)
    low = re.sub(r"[\s,]+(?:пожалуйста|плиз|пж|блин)$|"
                 r"^(?:(?:эй|слушай|тропо|малыш|сынок|пожалуйста|а|ну|блин)[\s,]+)+", "", low)
    low = re.sub(r"^(?:открои|аткрой) ", "открой ", low)
    # Склеенные слова разбираем только в начале просьбы. Имена и адреса не исправляем.
    low = re.sub(r"^(открой|запусти|сделай|включи|выключи|отключи)те\b", r"\1", low)
    low = re.sub(r"^(открой|запусти|сделай|включи|выключи|отключи)(?!ть)(?=[а-я]{3})", r"\1 ", low)
    return re.sub(r"^(таймер|звук|громкость|стол)(?=\d|на\d)", r"\1 ", low)


def quick(text: str, alone: bool = False) -> list[tuple[str, dict]]:
    """Что понятно без нейросети. Без ключа можем предложить похожие пакеты."""
    low = _request(text)
    for name, (_, pattern) in CHECKS.items():
        if re.fullmatch(pattern, low.rstrip("?")):
            return [(name, {})]
    if alone and low.rstrip("?") in ("помощь", "справка", "что ты умеешь", "что умеешь", "помоги"):
        return [("help_local", {})]
    low = re.sub(r"^(?:сделай|можешь сделать) ((?:звук )?(?:по)?(?:тише|громче))\?+$", r"сделай \1", low)
    # Вопрос о команде не даёт согласия на действие.
    if "?" in low:
        if re.fullmatch(r"(?:(?:что упало|какие службы упали)|где взять ключ|"
                        r"какие(?: у меня)?(?: есть)? (?:напоминания|таймеры))\?+", low):
            low = low.rstrip("?")
        else:
            return []
    if re.fullmatch(r"(?:открой|запусти|покажи)(?: мне)?(?: сайт| папку| программу| приложение)?", low):
        return [("vopros", {"question": "Что открыть? Напиши просьбу целиком."})]
    if re.fullmatch(r"(?:удали|снеси|установи|поставь)(?: мне)?(?: программу)?", low):
        return [("vopros", {"question": "Какую программу? Повтори просьбу с названием."})]
    if re.fullmatch(r"(?:(?:поставь|заведи|запусти) )?таймер(?: на)?(?: \d+)?|засеки", low):
        return [("vopros", {"question": "На сколько поставить таймер? Напиши, например, «таймер на 5 минут»."})]
    if re.fullmatch(r"(?:переключи|перейди на)(?: рабочий)? стол", low):
        return [("vopros", {"question": "На какой стол перейти? Напиши, например, «стол 2»."})]
    if re.fullmatch(r"(?:звук|громкость)(?: на сколько[ -]нибудь)?", low):
        return [("vopros", {"question": "Какую громкость поставить? Напиши, например, «звук 30%»."})]
    # Жалоба с явной просьбой изменить громкость.
    low = re.sub(r"^(?:орет(?: зараза)?|(?:ничего )?не слышно)[, ]+(?=сделай )", "", low)
    if low in ("звук наполовину", "громкость наполовину"):
        return [("volume", {"to": 50})]
    if low in ("выруби звук", "звук выруби", "сделай без звука", "без звука сделай"):
        return [("volume", {"mute": True})]
    level = r"(?:звук|громкость|громкости)"
    if m := re.fullmatch(rf"(прибавь|добавь|увеличь|убавь|уменьши) {level}|{level} (прибавь|добавь|увеличь|убавь|уменьши)", low):
        low = "тише" if (m[1] or m[2]) in ("убавь", "уменьши") else "громче"
    if low == "слишком громко":
        low = "тише"
    if low == "еле слышно":
        low = "громче"
    low = re.sub(r"^звук (включи|выключи|верни|отключи|убери)$", r"\1 звук", low)
    if m := re.fullmatch(r"(?:сделай |поставь |выстави |верни )?(?:громкость|звук) (?:на ?)?(\d{1,3}) ?(?:%|процент\w*)?", low):
        return [("volume", {"to": int(m[1])})]
    if m := re.fullmatch(r"(?:сделай |давай )?(?:звук )?(?:по)?(тише|громче)е?(?: чуток| чутка| немного)?", low):
        return [("volume", {"by": 10 if m[1] == "громче" else -10})]
    if m := re.fullmatch(r"(включи|верни|выключи|отключи|убери) звук", low):
        return [("volume", {"mute": m[1] not in ("включи", "верни")})]
    if re.fullmatch(r"(?:(?:поставь |видео |музыку )?на |нажми )?пауз[ау]|останови (?:музыку|видео)", low):
        return [("player", {"do": "pause"})]
    if re.fullmatch(r"(?:продолжи|сними с паузы|включи дальше)(?: музыку| видео)?", low):
        return [("player", {"do": "play"})]
    if re.fullmatch(r"след\.? (?:трек|песня|видео)", low):
        return [("player", {"do": "next"})]
    if re.fullmatch(r"(?:верни |включи )?прошл\w+ (?:трек|песню|видео)", low):
        return [("player", {"do": "previous"})]
    if m := re.fullmatch(r"(?:включи |поставь )?(следующ|предыдущ)\w+ (?:трек|песн\w+|видео)", low):
        return [("player", {"do": "next" if m[1] == "следующ" else "previous"})]
    if m := re.fullmatch(rf"(?:(?:поставь |заведи |запусти )?таймер |засеки (?:таймер )?)(?:на ?)?{_TIME}", low):
        return [("remind", {"text": "Время вышло", "seconds": _seconds(*m.groups())})]
    if m := re.fullmatch(rf"напомни(?: мне)? через {_TIME}[\s,:]*(.*)", low):
        return [("remind", {"text": m[4], "seconds": _seconds(*m.groups()[:3])})]
    if m := re.fullmatch(rf"напомни(?: мне)?[\s,:]+(.+?) через {_TIME}", low):
        return [("remind", {"text": m[1], "seconds": _seconds(*m.groups()[1:])})]
    if m := re.fullmatch(r"напомни(?: мне)? (?:((?:после)?завтра|сегодня) )?в (\d{1,2}):(\d{2})[ ,:]*(.*)", low):
        date = datetime.fromtimestamp(time.time()).date() + timedelta(days={"завтра": 1, "послезавтра": 2}.get(m[1], 0))
        return [("remind", {"text": m[4], "at": f"{date} {m[2]}:{m[3]}"})]
    if re.fullmatch(r"напомни(?: .+)?", low) and not re.search(
            r"\b(?:через|завтра|сегодня|послезавтра|в|утром|вечером|потом)\b", low):
        return [("vopros", {"question": "Когда и о чём напомнить? Например, «напомни через час про обед»."})]
    if re.fullmatch(r"(?:какие|покажи)(?: у меня)?(?: есть)? (?:напоминания|таймеры)", low):
        return [("reminders", {"do": "list"})]
    if re.fullmatch(r"(?:отмени|сними|удали) (?:напоминание|таймер)", low):
        return [("reminders", {"do": "one"})]
    if re.fullmatch(r"(?:отмени|сними|удали)(?: все)? (?:напоминания|таймеры)", low):
        return [("reminders", {"do": "cancel"})]
    go = r"(?:(?:открой|переключи(?:сь)?(?: на)?|перейди на|покажи) )?(?:рабочий )?"
    if m := re.fullmatch(go + r"стол (?:номер )?(\d{1,2})", low):
        return [("desktop", {"to": m[1]})]
    if (m := re.fullmatch(go + r"(\w+) (?:рабочий )?стол", low)) and m[1] in _ORDER:
        return [("desktop", {"to": _ORDER[m[1]]})]
    if re.fullmatch(r"что упало|какие службы упали|(?:покажи )?упавшие службы", low):
        return [("services", {})]
    if re.fullmatch(r"ключ|(?:открой|покажи) кладовую|(?:добавь|добавить|вставить|дать) (?:тебе )?ключ|где взять ключ", low):
        return [("open_pantry", {})]
    if re.fullmatch(r"отмени|верни(?: все)? как было|отмени (?:установку|удаление)", low):
        return [("undo", {})]
    if (m := re.fullmatch(r"(?:проверь|попробуй|открой у себя|открой на своем экране) (?:программу )?(.+)",
                          low)) and len(find_app(m[1])) == 1:
        return [("try_app", {"name": m[1]})]
    if m := re.fullmatch(r"(?:поставь|установи) (?:мне )?(?:программу )?((?:[^\s,]+ ?){1,3})", low):
        hits = _tropo()[1].search(m[1]) or []
        if len(_exact(m[1], hits)) == 1 or (alone and hits):
            return [("install", {"name": m[1]})]
    if (m := re.fullmatch(r"(?:удали|снеси) (?:программу )?(.+)", low)) and len(find_app(m[1])) == 1:
        return [("remove", {"name": m[1]})]
    if (m := re.fullmatch(r"(?:открой|запусти|покажи|зайди в|перейди в) (?:мне )?(.+)", low)) and (folder := _folder(m[1])):
        return [("open_folder", {"name": folder})]
    if alone and re.match(r"открой .*\bпапк[ау]\b", low):
        return [("open_folder", {})]           # такой не знаем: скажет, какие умеет
    if m := re.fullmatch(r"(?:открой|запусти) (?:мне )?(?:(папку|сайт|программу|приложение) )?(.+)", low):
        kind, name = m[1], m[2]
        if name == "калькулятр" and kind != "сайт":
            name = "калькулятор"
        if kind in (None, "сайт") and HOST.fullmatch(name):
            if not kind and any(app.id.casefold() == name for app in apps().values()):
                return [("open_app", {"name": name})]
            return [("open_site", {"url": name})]
        if kind in (None, "программу", "приложение"):
            found = find_app(name)
            # Совпало лишь ключевое слово ярлыка, например «обновления» у Discover.
            if (len(found) == 1 and not kind and not alone and name not in KNOWN
                    and name not in ("браузер", "интернет", "веб-браузер") and name not in found[0].names
                    and settings_for(name)):
                return []
            if len(found) == 1 or (alone and len(name.split()) < 4):
                calls = [("open_app", {"name": name})]
                return calls if found else live.parse(low) or calls
            if found:
                return []  # Несколько ярлыков. Выбирать по похожести нельзя.
    return live.parse(low)


def numbers() -> list[str]:
    """Для сводки нейросети: только цифры."""
    disk = shutil.disk_usage(Path.home())
    failed = sum(len(sh("systemctl", *s, "--failed", "--plain", "--no-legend")[1].splitlines()) for s in ((), ("--user",)))
    sound = _volume()
    return [*([f"громкость {sound[0]}%" + (", звук выключен" if sound[1] else "")] if sound else []),
            f"на диске свободно {disk.free / 1e9:.0f} ГБ из {disk.total / 1e9:.0f}",
            f"упавших служб {failed}"]
