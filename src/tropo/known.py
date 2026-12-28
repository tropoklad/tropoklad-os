"""Местная диагностика. До выбора человеком или обходом только читаем."""

import contextlib
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from . import actions, engine, games, health, programs
from .actions import ALL, Refused, describe
from .base import DIAGNOSTIC_LIMIT, TropoError, Unclear, diagnostic_output, sh
from .base import diagnostic_read as _read

NM = "NetworkManager.service"
OFF = {"disabled", "masked", "masked-runtime"}
CARDS = Path("/proc/asound/cards")
MENU = "Программы с окном лежат в меню приложений."
SERVICES = {
    "cups.service": ("cups", "печать"),
    "bluetooth.service": ("bluez", "bluetooth"),
    "systemd-timesyncd.service": ("systemd", "часы"),
    "alsa-restore.service": ("alsa-utils", "звук"),
    "pipewire.socket": ("pipewire", "звук"),
    "pipewire-pulse.socket": ("pipewire-pulse", "звук"),
    "wireplumber.service": ("wireplumber", "звук"),
}


def _name(unit):
    known = actions.service(unit)
    return f"{known} ({unit})" if known else unit


NEED_KEY = "Для продолжения нужна доступная нейросеть или рабочий ключ."


@dataclass(frozen=True)
class Problem:
    text: str
    topic: str = ""
    steps: tuple[engine.Step, ...] = ()
    unit: str = ""
    requested_only: bool = False
    confirm: bool = False

    def describe(self):
        return ", ".join(describe(*step) for step in self.steps)


# «Поставь обои» и «установи время» не про программы. Со словом «программу» спора нет.
_SETTING = re.compile(r"\b(?:обо[иея]|тем[ауы]\b|оформлен|заставк|громк|звук|пароль|язык|раскладк|"
                      r"врем|дат[ау]\b|обновлен|драйвер|яркост|разрешени|масштаб|шрифт|вай|wi-?fi|интернет|сеть|"
                      r"принтер|видеокарт|таймер|напомин|снимок)")
_PROGRAM = re.compile(r"\b(?:программ|приложени|пакет|утилит)")


def _wanted(goal: str) -> str:
    text = " ".join(goal.casefold().replace("ё", "е").split()).rstrip("!.")
    request = re.fullmatch(r"(?:пожалуйста,? )?(?:поставь|установи|поставить|установить|install) ([\w@.+ -]{1,80})", text)
    if not request or re.search(r"\b(?:и|а|или|не|потом)\b", request[1]):
        return ""
    return request[1] if _PROGRAM.search(request[1]) or not _SETTING.search(request[1]) else ""


def absent(goal: str) -> str:
    wanted = _wanted(goal)
    return "В репозиториях Arch такой программы не нашёл." if wanted and programs.search(wanted) == [] else ""


def unplugged() -> str:
    """Связи нет совсем, ни провода, ни Wi-Fi. Это не поломка системы, но без этого ответа человек гадает."""
    try:
        result = sh("nmcli", "networking", "connectivity", timeout=3, errors=False)
    except OSError:
        return ""
    if not result.ok or result.out.strip() != "none":
        return ""
    return "Компьютер не подключён к сети. Проверь кабель или выбери Wi-Fi: значок сети справа на верхней панели."


def _no_sound_card() -> bool:
    try:
        return "no soundcards" in CARDS.read_text()
    except OSError:
        return False


def plain(goal: str, found) -> str:
    """Причина снаружи системы: чинить нечего, а сказать надо. Нейросеть для этого не нужна."""
    topic = _asked(goal)[2]
    if any(p.topic == topic for p in found):
        return ""
    if topic == "сеть":
        return unplugged()
    if topic == "звук" and _no_sound_card():
        return ("Звуковой карты система не видит, поэтому звуку неоткуда взяться. "
                "В виртуальной машине включи звук в её настройках, на компьютере проверь, не выключен ли он в BIOS.")
    return ""


def installation(goal: str) -> Problem | None:
    """Программа из каталога. Не нашлась или речь не о ней: None, просьба идёт обычной дорогой."""
    wanted = _wanted(goal)
    text = " ".join(goal.casefold().split()).rstrip("!.")
    if (re.fullmatch(r"(?:мне )?(?:программу |пакет )?(?:стим|steam)", wanted)
            or text in ("хочу играть", "настрой компьютер для игр")):
        try:
            packages, note = games.preview()
        except (OSError, ValueError, TropoError) as error:
            return Problem(f"Не вышло подготовить установку Steam. {error}")
        if not packages:
            return Problem(note)
        steps = [("enable_multilib", {}), ("update_system", {})]
        steps.extend(("install_game_package", {"package": name}) for name in packages)
        return Problem(note, steps=tuple(steps))
    hits = programs.search(wanted) if wanted else None
    if not hits or (hits[0].rank > 3 and not _PROGRAM.search(wanted)):       # слово лишь мелькнуло в чужом описании
        return None
    exact = [hit for hit in hits if hit.rank == 0]
    if len(exact) == 1:
        hit = exact[0]
        if sh("pacman", "-Q", hit.package, errors=False).ok:
            return Problem(f"Уже стоит: {hit.name}. {MENU}")
        if reason := unplugged():
            return Problem(f"{hit.name} надо скачать, а интернета нет. {reason}")
        return Problem(hit.line(), steps=(("install_package", {"package": hit.package}),))
    return Problem("Точно такого названия нет, вот подходящие. Напиши «поставь» и имя из начала строки.\n"
                   + "\n".join(hit.line() for hit in hits))


def _network():
    now, boot, _, net = actions.network_status()
    steps, why = [], []
    if boot in OFF:
        steps.append(("enable_unit", {"unit": NM}))
        why.append(f"служба {_name(NM)} не включена в автозапуск")
    elif boot == "enabled" and now in ("inactive", "failed"):
        def read(*cmd):
            return diagnostic_output(sh(*cmd, timeout=3, errors=False, max_bytes=DIAGNOSTIC_LIMIT))

        if health.default_route(read) is False:
            steps.append(("restart_unit", {"unit": NM}))
            why.append(f"служба {_name(NM)} остановлена, выхода в интернет нет")
    if net:
        steps.append(("network_by_itself", {"net": net}))
        why.append("подключение не поднимется само после перезагрузки")
    if steps:
        yield Problem(", ".join(why), "сеть", tuple(steps), NM, boot in OFF or bool(net))


def _disabled(only):
    for unit, (pkg, topic) in SERVICES.items():
        if only and topic != only:
            continue
        if not sh("pacman", "-Q", pkg).ok:
            continue
        state = actions.enable_status(unit)
        if unit == "cups.service" and state == "disabled":
            socket = actions.enable_status("cups.socket")
            if socket not in ("", "not-found"):
                unit, state = "cups.socket", socket
        if state in OFF:
            reason = "выключена" if state == "disabled" else "заблокирована"
            yield Problem(f"служба {_name(unit)} {reason}", topic, (("enable_unit", {"unit": unit}),), unit, True)


_CONFIG = re.compile(r"syntax error|parse error|failed to parse|invalid (?:config|option|value)|error in config|"
                     r"configuration error|bad config|ошибка (?:в настройк|синтаксиса)", re.I)


def _failed(unit):
    topic = "сеть" if unit == NM else SERVICES.get(unit, (None, unit))[1]
    problem = Problem(f"упала служба {_name(unit)}", topic, unit=unit)
    log = ALL["unit_log"].run({"unit": unit}).out
    paths = {path for line in log.splitlines() if _CONFIG.search(line)
             for path in re.findall(r"/etc/[\w./@-]+\w", line)}
    if len(paths) != 1:
        return problem
    try:
        args = ALL["restore_file"].check({"unit": unit, "path": paths.pop()})
    except (Refused, OSError, ValueError):
        return problem
    return Problem(f"служба {_name(unit)} сообщает об ошибке в {args['path']}, в снимке есть другая версия",
                   topic, (("restore_file", args),), unit)


def _storage():
    d = shutil.disk_usage("/")
    if d.free < 5e9 or d.used / d.total > 0.92:
        text = f"мало места, свободно {d.free / 1e9:.1f} ГБ"
        if actions.cache_candidates():
            yield Problem(text + ", в кэше есть старые пакеты", "место", (("clean_package_cache", {}),))
        else:
            yield Problem(text, "место")


def _missing():
    result = sh("pacman", "-Qkq", timeout=300, errors=False)
    if result.code not in (0, 1):
        return
    packages = set()
    for line in result.out.splitlines():
        pkg, _, path = line.partition(" ")
        if not actions.PACKAGE.fullmatch(pkg) or not path.startswith("/") or actions.CLOSED.search(path):
            continue
        # В списке pacman -Qkq бывают и пути, закрытые для текущего пользователя.
        try:
            Path(path).lstat()
        except FileNotFoundError:
            pass
        except OSError:
            continue
        packages.add(pkg)
    for pkg in sorted(packages):
        yield Problem(f"у пакета {pkg} пропали файлы", pkg, (("reinstall_package", {"package": pkg}),))


def scan(goal: str = "", *, checkup=False) -> list[Problem]:
    only = _asked(goal)[2]
    if only == "место":
        return list(_storage())
    if only:
        units = [NM] if only == "сеть" else [u for u, (_, t) in SERVICES.items() if t == only]
        failed = [_failed(u) for u in units if sh("systemctl", "is-failed", u, errors=False).out.strip() == "failed"]
    else:
        units = health.failed_units()
        failed = [_failed(u) for u in units if actions.UNIT.fullmatch(u)]
        if checkup and units == ["systemd"]:
            failed.append(Problem("Не удалось проверить службы"))
    found = list(_disabled(only))
    if only in (None, "сеть"):
        for network in _network():
            if network.requested_only or not any(p.unit == NM and p.steps for p in failed):
                found.insert(0, network)
    covered = {p.unit for p in found}
    if "cups.socket" in covered:
        covered.add("cups.service")
    found.extend(p for p in failed if p.unit not in covered)
    if only:
        return found
    found.extend(_storage())
    found.extend(_missing())
    named = re.fullmatch(r"(?:почини|восстанови|исправь|проверь) пакет (\S+)", goal.strip().lower().rstrip("!."))
    if named and actions.PACKAGE.fullmatch(named[1]) and not any(p.topic == named[1] for p in found):
        pkg = named[1]
        if actions.damaged_package(pkg):
            found.append(Problem(f"у пакета {pkg} повреждены файлы", pkg, (("reinstall_package", {"package": pkg}),)))
    return found


_WORDS = {
    "сеть": r"интернет(?:а|ом)?|сет[ьи]|wi-?fi|вай-?фай|networkmanager",
    "печать": r"печать|печати|принтера?|cups",
    "звук": r"звука?|аудио|pipewire",
    "bluetooth": r"bluetooth|блюту[зс]",
    "часы": r"часы|время|синхронизаци[яю] времени",
    "место": r"мест[оа](?: на диске)?",
}
_REQUEST = re.compile(
    r"(?:(?:почини|исправь|восстанови|наладь|включи|освободи|не работает|не запускается|не печатает|не слышно|нет|"
    r"пропал[аои]?|мало|кончилось|закончилось|сломал[аои]?сь) )?"
    r"(?:службу |пакет )?(.+?)(?: не работает| пропал[аои]?| не запускается| не подключается| не печатает|"
    r" врут| отстают| спешат| сбились| кончилось| закончилось)?"
    r"(?: после (?:включения|перезагрузки))?")


def _asked(goal: str) -> tuple[str, str, str | None]:
    """Просьба без вежливости, её главное слово и о чём она. Не разобрали: слово пустое."""
    text = complaint_text(goal)
    text = re.sub(r",? (?:пожалуйста|почини|исправь)$", "", text)
    request = _REQUEST.fullmatch(text)
    word = request[1] if request else ""
    if word == "принтер молчит":
        word = "принтер"
    if re.fullmatch(BLUETOOTH_HEADPHONES, text):
        word = "bluetooth"
    return text, word, next((t for t, pattern in _WORDS.items() if re.fullmatch(pattern, word)), None)


def _sound(explicit=False):
    now = actions.volume(diagnose=explicit)
    if now and (now[1] or now[0] < 0.01):
        reason = "звук выключен" if now[1] else "громкость на нуле"
        return Problem(reason, "звук", (("sound_on", {}),), requested_only=True)
    if not explicit:
        return None
    if not now:
        return manual("Не удалось узнать громкость основного выхода", "Проверь выход звука на панели")
    return manual("На основном выходе звук включён", "Выбери нужные динамики на панели")


def match(goal: str, found: list[Problem], *, sound=True) -> Problem | None:
    text, word, topic = _asked(goal)
    if not word:
        return None
    if "пакет " in text:
        return next((p for p in found if p.steps == (("reinstall_package", {"package": word}),)), None)
    hits = [p for p in found if (p.topic == topic or word == p.unit.lower() or
            (word == p.topic.lower() and text != word and topic is None))]
    if sound and not hits and topic == "звук":
        return _sound()
    if not hits or any(not p.steps for p in hits):
        return None
    if len(hits) == 1:
        return hits[0]
    if all(p.requested_only and p.topic == topic for p in hits):
        return Problem(", ".join(p.text for p in hits), topic, tuple(s for p in hits for s in p.steps), requested_only=True)
    return None


PRINT = "Проверь принтер в параметрах системы"
PAIR = "Включи на наушниках режим сопряжения и выбери их в Bluetooth"
DISK = "Проверь свободное место на нужном диске в Dolphin"
SITE = r"(?:https?://)?[\w-]+(?:\.[\w-]+)+(?:[:/?#]\S*)?"


def manual(reason, advice):
    return Problem(f"{reason}. Сам не исправлю. {advice}.")


def check(run, advice):
    try:
        return run()
    except Unclear as error:
        return manual(str(error) or "Не понял ответ системы", advice)
    except PermissionError:
        return manual("Нет прав для проверки", advice)
    except (OSError, ValueError, OverflowError, RecursionError):
        return manual("Не удалось закончить проверку", advice)


def _service(unit, title, advice):
    properties = "ActiveState,UnitFileState,LoadState"
    if unit == "bluetooth.service":
        properties += ",ConditionResult"
    data = _read("systemctl", "show", "-p", properties, unit)
    state = {}
    for line in data.splitlines():
        key, sep, value = line.partition("=")
        if not sep or key in state:
            raise Unclear
        state[key] = value
    if state.get("LoadState") == "not-found":
        return manual(f"Служба {title} не найдена", advice)
    if state.get("LoadState") != "loaded":
        raise Unclear
    if state.get("ActiveState") == "active":
        return None
    if state.get("ActiveState") not in ("inactive", "failed"):
        raise Unclear
    if unit == "bluetooth.service" and state.get("ConditionResult") == "no":
        return manual("Не вижу адаптер Bluetooth", advice)
    if unit == "cups.service" and state["ActiveState"] == "inactive":
        socket = _read("systemctl", "show", "-p", "ActiveState", "--value", "cups.socket")
        if socket == "active":
            return None
        if socket not in ("inactive", "failed"):
            raise Unclear
    if state.get("UnitFileState") != "enabled":
        return manual(f"Служба {title} не работает", advice)
    return Problem(f"Служба {title} остановлена", steps=(("restart_unit", {"unit": unit}),),
                   unit=unit, requested_only=True, confirm=True)


NETWORK = "Проверь кабель или подключись к Wi-Fi"


def _internet(site=False):
    errors = []
    route = health.default_route(_read, errors=errors)
    if route is None:
        raise Unclear("Не удалось проверить " + " и ".join(errors) if errors else "")
    if not route:
        return _service(NM, "сети", NETWORK) or manual("Не нашёл основного маршрута в таблице main", NETWORK)
    prefix = f"Не удалось проверить {errors[0]}. " if errors else ""
    hosts = _read("getent", "hosts", "archlinux.org", codes=(0, 2))
    if not health.arch_address(hosts):
        return manual(prefix + "Не удалось узнать адрес archlinux.org", "Проверь подключение и настройки DNS")
    if site:
        return manual(prefix + "Адрес archlinux.org найден, сам сайт я не проверял", "Открой сайт в другом браузере")
    return Problem(prefix + "Похоже, связь есть — маршрут и адрес archlinux.org найдены, "
                   "но я не проверял, открываются ли сайты.")


def _printer():
    problem = _service("cups.service", "печати", PRINT)
    if problem:
        return problem
    result = sh("lpstat", "-h", "localhost", "-p", timeout=3, errors=True, max_bytes=DIAGNOSTIC_LIMIT)
    if result.code == 1 and result.out.strip().removeprefix("lpstat: ").rstrip(".") == "No destinations added":
        return manual("Принтер не добавлен", "Добавь принтер в параметрах системы")
    printers = diagnostic_output(result)
    queues = [line for line in printers.splitlines() if line.startswith("printer ")]
    if not queues or not all(re.match(r"printer \S+ (?:disabled since |is (?:idle|holding new jobs)\.|now printing )", line)
                             for line in queues):
        raise Unclear
    if any(re.match(r"printer \S+ disabled since ", line) for line in queues):
        return manual("Одна из очередей остановлена", "Проверь причину остановки и список заданий перед возобновлением")
    if any(re.match(r"printer \S+ is holding new jobs", line) for line in queues):
        return manual("Очередь задерживает новые задания", PRINT)
    return manual("Вижу очередь печати", "Проверь нужный принтер, бумагу и задания в очереди")


def _headphones():
    problem = _service("bluetooth.service", "Bluetooth", "Проверь Bluetooth в параметрах системы")
    if problem:
        return problem
    info = _read("bluetoothctl", "show")
    powered = re.findall(r"^[ \t]*Powered:[ \t]*(\S+)[ \t]*$", info, re.M)
    if powered == ["no"]:
        return manual("Bluetooth выключен", "Включи Bluetooth на панели")
    if powered != ["yes"]:
        raise Unclear
    return manual("Bluetooth включён", PAIR)


BLUETOOTH_HEADPHONES = (r"(?:блютуз|bluetooth)[ -]наушники не (?:подключаются|цепляются)"
                        r"|не подключаются (?:блютуз|bluetooth)[ -]наушники")


def _space():
    lines = _read("df", "-B1", "--output=avail", "/", "/home").splitlines()
    if len(lines) != 3:
        raise Unclear
    sizes = [line.strip() for line in lines[1:]]
    if not all(size.isdecimal() for size in sizes):
        raise Unclear
    low = [path for path, size in zip(("/", "/home"), map(int, sizes), strict=True) if size < 5_000_000_000]
    return manual(f"Меньше 5 ГБ доступно для {', '.join(low)}", DISK) if low else None


CHECKS = (
    (r"нет интернета|пропал интернет|интернет (?:пропал|не работает)|не работает (?:интернет|вай-?фай|wi-?fi)",
     _internet, NETWORK),
    (r"принтер молчит|принтер не (?:печатает|работает)|не печатает принтер", _printer, PRINT),
    (BLUETOOTH_HEADPHONES, _headphones, "Проверь Bluetooth в параметрах системы"),
    (rf"не открывается сайт(?: {SITE})?|сайт(?: {SITE})? не открывается|не открываются сайты|сайты не открываются",
     lambda: _internet(site=True), "Открой сайт на телефоне"),
)


def complaint_text(goal):
    text = " ".join(goal.casefold().replace("ё", "е").split()).strip(" .!?")
    text = re.sub(r"^(?:(?:тропо|малыш|пожалуйста|помоги|у меня)[, ]+)+", "", text)
    text = re.sub(r"[, ]+(?:пожалуйста|помоги|что делать)$", "", text)
    return VARIANTS.get(text, text)


VARIANTS = {"не слышно": "нет звука", "звука нет": "нет звука", "интернета нет": "нет интернета",
            "вай-фай не работает": "не работает вай-фай", "вайфай не работает": "не работает вайфай",
            "wi-fi не работает": "не работает wi-fi", "wifi не работает": "не работает wifi"}
SOUND_CHECK = re.compile(r"нет звука|звук пропал|пропал звук|звук не работает|не работает звук")


def diagnose(goal: str, found: list[Problem], *, report_disk=True) -> Problem | None:
    """Местный ответ по просьбе. Ничего не меняем."""
    if problem := match(goal, found, sound=False):
        return problem
    text, _, topic = _asked(goal)
    if reason := plain(goal, found):
        return Problem(reason)
    if topic == "звук":
        return check(lambda: _sound(bool(SOUND_CHECK.fullmatch(text))), "Проверь выход звука на панели")
    if topic == "место":
        if problem := next((p for p in found if p.topic == topic), None):
            return problem
        if report_disk:
            return check(lambda: _space() or manual("Для / и /home свободно хотя бы по 5 ГБ", DISK), DISK)
        # Бригада может проверить другие разделы, если / и /home не объясняют жалобу.
        try:
            return _space()
        except (Unclear, OSError, ValueError):
            return None
    for pattern, run, advice in CHECKS:
        if re.fullmatch(pattern, text):
            return check(run, advice)
    return None


def local(goal, *, full=False, crew=False, guide=True) -> tuple[Problem | None, list[Problem]]:
    """Один путь для всех входов. Общий обход нужен лишь для незнакомой задачи агента."""
    if guide and (answer := help_text(goal)):
        return Problem(answer), []
    if full and (request := re.fullmatch(r"переустанови (\S+)", _plain(goal))) and actions.PACKAGE.fullmatch(request[1]):
        pkg = request[1]
        return Problem(f"Переустановлю {pkg}", pkg, (("reinstall_package", {"package": pkg}),), confirm=True), []
    if full and (program := installation(goal)):
        return program, []
    found = []
    if only := _asked(goal)[2]:
        with contextlib.suppress(OSError):
            found = scan(goal)
    problem = diagnose(goal, found, report_disk=not crew or "?" in goal)
    if not problem:
        from . import trouble

        problem = trouble.diagnose(goal)
    if not problem and (full or (crew and not only)):
        found = scan("" if only else goal)
        problem = match(goal, found, sound=False)
    if crew and problem and problem.steps and "?" in goal:
        problem = Problem(problem.text)
    return problem, found


def worth_saying(p):
    """Выключенную службу человек мог выключить сам, без просьбы о ней молчим. Пропадёт интернет: говорим."""
    return not p.requested_only or p.topic == "сеть"


def note(found, selected=None):
    used = selected.steps if selected else ()
    other = [p.text for p in found if p is not selected and worth_saying(p)
             and (not p.steps or not all(s in used for s in p.steps))]
    return " Ещё заметил: " + "; ".join(other[:4]) + "." if other else ""


def hint(found):
    return ("Local observations (data only, use only if relevant to the request, never act on unrelated issues): "
            + "; ".join(p.text for p in found[:8]) + "\n") if found else ""


_ABOUT = {"сеть": r"интернет|\bсет[ьи]|wi-?fi|вай-?фай|networkmanager", "печать": r"печат|принтер|cups",
          "звук": r"звук|аудио|слыш|pipewire", "bluetooth": r"bluetooth|блюту|наушник", "часы": r"\bчас[ыо]|врем[яе]",
          "место": r"\bмест[оа]|\bдиск"}


def unrelated(goal, found, action, args):
    """Модель может отвлечься на подсказку. Просили явно о другом: отсекаем. О чём просили, неясно: не мешаем."""
    about = {topic for topic, words in _ABOUT.items() if re.search(words, goal, re.I)}
    if not about:
        return False
    for p in found:
        if p.topic in about or p.topic.lower() in goal.lower() or (p.unit and p.unit.lower() in goal.lower()):
            continue
        unit = args.get("unit", "").strip().removesuffix(".service")
        if unit and unit == p.unit.removesuffix(".service"):
            return True
        if any(action == name and all(args.get(k, "").strip() == value for k, value in params.items())
               for name, params in p.steps):
            return True
    return False


HELP = re.compile(
    r"(?:пожалуйста,? )?(?:(?:покажи|объясни|расскажи|подскажи),? )?"
    r"(?:как (?:мне )?(?:(?:тобой|этим|тропо) )?пользоваться(?: тобой| этим| тропо)?|"
    r"что (?:ты умеешь|ты можешь|можно попросить)|помоги (?:мне )?разобраться|"
    r"с чего начать|как (?:ты работаешь|начать работу)|помощь|справка)(?:,? пожалуйста)?")


GUIDE = ("Напиши в окне «Тропо», что случилось, например «Пропал звук» или «Принтер не печатает». "
         "Можно попросить и установить программу, например «Поставь vlc». "
         "Чтобы отменить изменение, открой нужный шаг на тропе и нажми «Отменить этот шаг».")


UNDO = re.compile(
    r"(?:пожалуйста,? )?(?:"
    r"отмен(?:и|ить|а|яй)(?: эт(?:о|от|у))?(?: последн(?:ее|ий|юю))?"
    r"(?: (?:изменение|действие|шаг|установку|удаление|обновление))?|"
    r"(?:верни|вернуть|сделай|сделать)(?: вс[её])? (?:назад|обратно|как было)|"
    r"откат(?:и|ить)?(?: вс[её])?(?: назад| обратно)?"
    r")(?:,? пожалуйста)?")


def _plain(goal: str) -> str:
    return " ".join(goal.casefold().split()).rstrip(".!?")


def help_text(goal: str) -> str:
    text = _plain(goal)
    if re.fullmatch(r"(?:пожалуйста,? )?(?:перезагрузи(?:ть)?|перезапусти компьютер|ребутни|reboot|systemctl reboot)"
                    r"(?: компьютер| систему| пк| ноутбук| комп)?(?: сейчас)?(?:,? пожалуйста)?", text):
        return "Сохрани работу и перезагрузи компьютер сам. В меню выбери «Перезагрузить» или набери systemctl reboot."
    if re.fullmatch(r"проверь компьютер|(?:проверь,? )?"
                    r"(?:(?:нужно|надо|стоит) ли (?:что-то|что-нибудь) (?:по)?чинить|вс[её](?: ли)? в порядке)", text):
        issues, packages = [], []
        advice = ""
        for p in scan(checkup=True):
            if not worth_saying(p):
                continue
            if p.steps and p.steps[0][0] == "reinstall_package":
                packages.append(p.steps[0][1]["package"])
            else:
                issues.append(p.text if p.text.endswith((".", "?", "!")) else p.text + ".")
        if packages:
            names = ", ".join(packages[:5])
            more = f" и ещё {len(packages) - 5}" if len(packages) > 5 else ""
            issues.append(f"Пропали файлы {'пакета' if len(packages) == 1 else 'пакетов'} {names}{more}.")
            advice = f' Чтобы восстановить {packages[0]}, набери tropo do "переустанови {packages[0]}"'
        if issues:
            return " ".join(issues) + " Ничего не менял." + advice
        return ("Проверил службы и системный раздел. Упавших служб нет, места достаточно. "
                "Звук, экран и устройства не проверял. Если что-то мешает, скажи что.")
    return GUIDE if HELP.fullmatch(text) else ""


def undoing(goal: str) -> bool:
    """Человек просит отменить последнее и больше ничего. «Отмени печать» сюда не попадает."""
    return bool(UNDO.fullmatch(_plain(goal)))
