"""Что держит сеанс. У systemd спрашиваем вторые имена служб и кто остановится следом."""

import json
import os
import pwd
import re
import shlex
import time
from dataclasses import dataclass
from pathlib import Path

from .base import DIAGNOSTIC_LIMIT, LIB, Refused, sh

NAMES = (
    "plasmalogin", "sddm", "gdm", "lightdm", "greetd", "lxdm", "ly", "display-manager",
    "systemd-logind", "seatd", "dbus", "dbus-broker",
    "user", "user-runtime-dir", "graphical-session", "graphical-session-pre", "plasma-core", "plasma-workspace",
    "plasma-workspace-wayland", "plasma-kwin_wayland",
    "getty", "autovt", "serial-getty", "console-getty", "container-getty", "kmsconvt",
    "systemd-user-sessions", "systemd-homed", "systemd-homed-activate",
)
HOLDS = re.compile(rf"({'|'.join(NAMES)}|user-\d+|run-user-\d+|session-\w+)(@.*)?\.[a-z]+")
LOGIND = "systemd-logind.service"

LATER = "подействует после перезагрузки"
SAVE = "Сохрани работу и перезагрузи компьютер, когда будет удобно."
WHEN = f"Подействует после перезагрузки: сейчас нельзя, закроется твой сеанс вместе с программами. {SAVE}"

DOWN = ("RequiredBy", "RequisiteOf", "BoundBy", "ConsistsOf", "PropagatesStopTo")
UP = ("Requires", "Wants", "BindsTo", "Upholds")
APART = ("Conflicts", "ConflictedBy")


# Кто на самом деле принимает низкоуровневое событие, а не просто запрещает сон.
POWER_EVENTS = {"lid": "handle-lid-switch", "power": "handle-power-key"}
POWER_BUS = "org.kde.Solid.PowerManagement"
POWER_PATH = "/org/kde/Solid/PowerManagement"
POWER_BUTTONS = POWER_BUS + ".Actions.HandleButtonEvents"
POWER_BUTTONS_PATH = POWER_PATH + "/Actions/HandleButtonEvents"
POWERDEVIL_EXE = Path("/usr/lib/org_kde_powerdevil")
PROC = Path("/proc")
POWER_UNKNOWN = "Не удалось узнать, кто держит крышку или кнопку питания. Ничего не менял."
POWER_FOREIGN = "Крышку или кнопку питания держит другой сеанс или программа. Ничего не менял."


@dataclass(frozen=True)
class PowerOwner:
    """Конкретный живой сеанс PowerDevil, а не имя из пояснения inhibitor."""
    person: str
    uid: int
    pid: int
    session: str


def _power_query(*cmd):
    try:
        result = sh(*cmd, timeout=10, errors=False, max_bytes=DIAGNOSTIC_LIMIT)
    except OSError as error:
        raise Refused(POWER_UNKNOWN) from error
    if not result.ok:
        raise Refused(POWER_UNKNOWN)
    return result.out.strip()


def power_inhibitors(event: str) -> list[tuple[int, int]]:
    """systemd >= 257: машинный формат, WHAT разделён двоеточиями, WHO лишь пояснение."""
    if event not in POWER_EVENTS:
        raise Refused("Нужно выбрать lid или power.")
    try:
        raw = _power_query("systemd-inhibit", "--list", "--json=short", "--no-pager")
        if not raw:
            # systemd не печатает таблицу без строк даже в JSON. Пустоту подтверждаем ответом logind,
            # иначе пропажа шины не должна стать разрешением записать неработающую настройку.
            got = json.loads(_power_query("busctl", "--system", "--json=short", "call", "org.freedesktop.login1",
                                          "/org/freedesktop/login1", "org.freedesktop.login1.Manager", "ListInhibitors"))
            if got != {"type": "a(ssssuu)", "data": [[]]}:
                raise Refused(POWER_UNKNOWN)
            return []
        rows = json.loads(raw)
        if not isinstance(rows, list):
            raise Refused(POWER_UNKNOWN)
        holders = []
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("what"), str):
                raise Refused(POWER_UNKNOWN)
            if POWER_EVENTS[event] not in row["what"].split(":"):
                continue
            uid, pid = row.get("uid"), row.get("pid")
            if row.get("mode") != "block" or type(uid) is not int or type(pid) is not int or uid < 0 or pid <= 0:
                raise Refused(POWER_UNKNOWN)
            holders.append((uid, pid))
        return list(dict.fromkeys(holders))
    except (ValueError, KeyError, TypeError) as error:
        raise Refused(POWER_UNKNOWN) from error


def _active_power_session(uid: int) -> str:
    """Не используем первый попавшийся HOME: нужен активный локальный графический сеанс этого UID."""
    try:
        caller = os.environ.get("PKEXEC_UID") or os.environ.get("SUDO_UID")
        if uid < 1000 or (caller is not None and int(caller) != uid):
            raise Refused(POWER_FOREIGN)
        rows = json.loads(_power_query("loginctl", "list-sessions", "--json=short", "--no-pager"))
        if not isinstance(rows, list):
            raise Refused(POWER_UNKNOWN)
        active = []
        for row in rows:
            if not isinstance(row, dict):
                raise Refused(POWER_UNKNOWN)
            if row.get("uid") != uid or not row.get("seat"):
                continue
            sid = row.get("session")
            if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", sid):
                raise Refused(POWER_UNKNOWN)
            raw = _power_query("loginctl", "show-session", sid, "-p", "Active", "-p", "Remote", "-p", "Type",
                               "-p", "User", "-p", "Class", "-p", "Seat")
            props = dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)
            if (props.get("Active") == "yes" and props.get("Remote") == "no" and props.get("User") == str(uid)
                    and props.get("Type") in ("wayland", "x11") and props.get("Class") in ("user", "user-early")
                    and props.get("Seat") == row["seat"]):
                active.append(sid)
        if len(active) != 1:
            raise Refused(POWER_FOREIGN)
        return active[0]
    except (KeyError, TypeError, ValueError) as error:
        raise Refused(POWER_UNKNOWN) from error


def as_power_person(owner: PowerOwner, *args):
    """Фиксированные команды в шине/папке этого человека, полномочия root туда не передаём."""
    try:
        if pwd.getpwuid(owner.uid).pw_name != owner.person:
            raise Refused(POWER_FOREIGN)
        return sh(str(LIB / "as-person"), *args, timeout=10, errors=False, max_bytes=DIAGNOSTIC_LIMIT,
                  env={"TROPO_PERSON": owner.person})
    except (KeyError, OSError) as error:
        raise Refused(POWER_UNKNOWN) from error


def power_bus(owner: PowerOwner, *args):
    result = as_power_person(owner, "busctl", "--user", "--no-pager", "--timeout=5s", *args)
    if not result.ok:
        raise Refused("PowerDevil не ответил. Нельзя подтвердить настройку.")
    return result.out.strip()


def _without_plasma() -> None:
    """Без держателя ещё нельзя писать logind: PowerDevil мог просто не успеть запуститься."""
    try:
        raw = _power_query("loginctl", "list-sessions", "--json=short", "--no-pager")
        if not raw:
            got = json.loads(_power_query("busctl", "--system", "--json=short", "call", "org.freedesktop.login1",
                                          "/org/freedesktop/login1", "org.freedesktop.login1.Manager", "ListSessions"))
            if got != {"type": "a(susso)", "data": [[]]}:
                raise Refused(POWER_UNKNOWN)
            return
        rows = json.loads(raw)
        if not isinstance(rows, list):
            raise Refused(POWER_UNKNOWN)
        for row in rows:
            sid = row.get("session") if isinstance(row, dict) else None
            if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", sid):
                raise Refused(POWER_UNKNOWN)
            raw = _power_query("loginctl", "show-session", sid, "-p", "Type", "-p", "Class", "-p", "Desktop")
            props = dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)
            if not props.get("Type") or not props.get("Class"):
                raise Refused(POWER_UNKNOWN)
            # Даже неактивная Plasma может снова захватить событие. Неизвестный графический сеанс — тоже не доказательство.
            desktop = props.get("Desktop", "").casefold()
            if ("plasma" in desktop or "kde" in desktop or
                    (not desktop and props["Type"] in ("wayland", "x11"))):
                raise Refused("Сеанс Plasma есть или его не удалось исключить, а PowerDevil сейчас не держит событие. "
                              "Ничего не менял. Дождись запуска PowerDevil и повтори просьбу.")
    except (ValueError, KeyError, TypeError) as error:
        raise Refused(POWER_UNKNOWN) from error


def power_owner(event: str) -> PowerOwner | None:
    """None только если достоверно нет низкоуровневого держателя; при неизвестности отказ."""
    holders = power_inhibitors(event)
    if not holders:
        _without_plasma()
        return None
    if len(holders) != 1:
        raise Refused(POWER_FOREIGN)
    uid, pid = holders[0]
    try:
        exe = (PROC / str(pid) / "exe").readlink()
        if exe != POWERDEVIL_EXE:
            raise Refused(POWER_FOREIGN)
        owner = PowerOwner(pwd.getpwuid(uid).pw_name, uid, pid, _active_power_session(uid))
        # Имя службы на шине должно принадлежать тому самому процессу, который держит событие.
        got = power_bus(owner, "call", "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                        "GetConnectionUnixProcessID", "s", POWER_BUS)
        if got != f"u {pid}":
            raise Refused(POWER_FOREIGN)
        power_profile(owner)  # процесс владеет шиной, но должен ещё отвечать на своём интерфейсе
        return owner
    except (OSError, KeyError) as error:
        raise Refused(POWER_UNKNOWN) from error


def power_profile(owner: PowerOwner) -> str:
    got = power_bus(owner, "call", POWER_BUS, POWER_PATH, POWER_BUS, "currentProfile")
    match = re.fullmatch(r's "(AC|Battery|LowBattery)"', got)
    if not match:
        raise Refused("PowerDevil не сообщил активный профиль.")
    return match[1]


def power_refresh(owner: PowerOwner) -> None:
    power_bus(owner, "call", POWER_BUS, POWER_PATH, POWER_BUS, "refreshStatus")


def power_lid(owner: PowerOwner) -> tuple[int, bool]:
    """Реальный ответ активного действия; второй флаг учитывает внешний монитор."""
    action = power_bus(owner, "call", POWER_BUS, POWER_BUTTONS_PATH, POWER_BUTTONS, "lidAction")
    triggers = power_bus(owner, "call", POWER_BUS, POWER_BUTTONS_PATH, POWER_BUTTONS, "triggersLidAction")
    got = re.fullmatch(r"i (\d+)", action)
    if not got or triggers not in ("b true", "b false"):
        raise Refused("PowerDevil не сообщил действующую настройку крышки.")
    return int(got[1]), triggers == "b true"


LOGIND_POWER_KEYS = {"lid": ("HandleLidSwitch", "HandleLidSwitchExternalPower", "HandleLidSwitchDocked"),
                     "power": ("HandlePowerKey",)}


def logind_power_value(key: str) -> str:
    """Читаем действующее значение из login1, не файл, который мог не примениться."""
    if key not in (*LOGIND_POWER_KEYS["lid"], *LOGIND_POWER_KEYS["power"], "Docked"):
        raise Refused("Неизвестная настройка питания logind.")
    raw = _power_query("busctl", "--system", "--no-pager", "get-property", "org.freedesktop.login1",
                       "/org/freedesktop/login1", "org.freedesktop.login1.Manager", key)
    if key == "Docked" and raw in ("b true", "b false"):
        return raw[2:]
    match = re.fullmatch(r's "([a-z-]*)"', raw)
    if key != "Docked" and match:
        return match[1]
    raise Refused("Не удалось прочитать действующую настройку питания logind.")


class _Units(dict[str, dict[str, list[str]]]):
    def ask(self, units: list[str]) -> None:
        if not (new := [u for u in units if u not in self]):
            return
        got = sh("systemctl", "show", "-p", ",".join(("Names", "ActiveState", *DOWN, *UP, *APART)), "--", *new, errors=False)
        blocks = got.out.strip("\n").split("\n\n") if got.ok else []
        for unit, block in zip(new, blocks if len(blocks) == len(new) else [""] * len(new), strict=True):
            self[unit] = {k: shlex.split(v) for k, _, v in (line.partition("=") for line in block.splitlines())}

    def alive(self, unit: str) -> bool:
        return self[unit].get("ActiveState", ["inactive"]) not in (["inactive"], ["failed"], [])

    def named(self, unit: str) -> list[str]:
        return [unit, *self[unit].get("Names", ())]

    def walk(self, units: list[str], links: tuple[str, ...], through=lambda _: True) -> list[str]:
        found, todo = dict.fromkeys(units), list(units)
        while todo:
            self.ask(todo)
            near = dict.fromkeys(v for u in todo if through(u) for link in links for v in self[u].get(link, ()))
            todo = [v for v in near if v not in found]
            found.update(dict.fromkeys(todo))
        return list(found)

def names(unit: str) -> list[str]:
    units = _Units()
    units.ask([unit])
    return units.named(unit)

def closes(unit: str, *, start: bool = False) -> str:
    """Какая служба сеанса остановится при запуске или перезапуске."""
    units = _Units()
    units.ask([unit])
    if start and units.alive(unit):
        return ""
    if not start and any(map(HOLDS.fullmatch, units.named(unit))):
        return unit
    rising = [u for u in units.walk([unit], UP, lambda u: u == unit or not units.alive(u)) if u == unit or not units.alive(u)]
    apart = list(dict.fromkeys(v for u in rising for link in APART for v in units[u].get(link, ())))
    units.ask(apart)
    falling = units.walk([u for u in apart if units.alive(u)] + ([] if start else [unit]), DOWN)
    return next((u for u in falling if units.alive(u) and any(map(HOLDS.fullmatch, units.named(u)))), "")

def verb(unit: str) -> str:
    """Как применить настройку сейчас. Пусто, если надо ждать перезагрузки."""
    units = _Units()
    units.ask([unit])
    if LOGIND in units.named(unit):
        return "start" if units[unit].get("ActiveState") in (["inactive"], ["failed"]) else "reload"
    return "" if closes(unit) else "restart"

def booted() -> float:
    """Когда включили компьютер."""
    return time.time() - time.clock_gettime(time.CLOCK_BOOTTIME)

def waits(row) -> bool:
    """Записано, ждём перезагрузки."""
    return row["note"] == LATER and row["at"] > booted()

def refusal(unit: str, held: str) -> str:
    why = "на ней держится твой сеанс" if held == unit else f"вместе с ней остановится {held}, а на ней держится твой сеанс"
    return f"{unit} сейчас не трогаю: {why}, и закроются все программы. {SAVE}"


_CALL = re.compile(r"\bsystemctl\b([^\n;|&]*)")
_STOPS = {"stop", "restart", "try-restart", "reload-or-restart", "try-reload-or-restart", "kill", "start"}
_NOW = {"enable", "reenable", "disable", "mask"}
_LOGIN = re.compile(r"\bloginctl\b(?:(?!\bloginctl\b)[^\n;|&])*\b(?:terminate|kill)-(?:session|user|seat)\b")
_POWER_WORDS = {"reboot", "shutdown", "halt", "poweroff", "kexec", "soft-reboot"}
_POWER = re.compile(rf"\b(?:{'|'.join(_POWER_WORDS)})(?![\w-])|\b(?:tel)?init\b[\s'\"]+[0-6sS]\b")
_SESSION = re.compile(r'\b(?:kwin(?:_(?:wayland|x11)\w*)?|startplasma\w*|plasmalogin|sddm|gdm|'
                      r'lightdm|greetd|Xorg|gnome-shell|systemd-logind|dbus-broker\w*|dbus-daemon)\b', re.I)

# Короткие и длинные ключи со значением, затем число позиционных аргументов перед командой.
_WRAPS = {
    'sudo': ('ughrptCTDU', 'user group host role prompt type close-from command-timeout chdir other-user', 0),
    'env': ('uCaS', 'unset chdir argv0 split-string', 0), 'runuser': ('ugGs', 'user group supp-group shell', 0),
    'flock': ('wE', 'timeout conflict-exit-code', 1), 'exec': ('a', '', 0), 'command': ('', '', 0),
    'xargs': ('aEdILnPs', 'arg-file delimiter eof replace max-lines max-args max-procs max-chars', 0),
    'watch': ('n', 'interval', 0), 'parallel': ('jSaIN', 'jobs sshlogin arg-file replace max-args', 0),
    'ssh': ('BbcDEeFIiJLlmOopQRSWw', '', 1),
}
# Файлы, пакеты, журналы и слова для человека. Ключи запуска проверяем отдельно.
_DATA = {
    "pacman", "apt", "apt-get", "dnf", "paru", "yay", "rm", "ls", "grep", "zgrep", "rg", "sed", "journalctl", "man", "cp", "mv",
    "git", "dmesg", "last", "which", "less", "logger", "touch", "chmod", "chown", "head", "tail", "stat", "diff", "sort", "cut",
    "wc", "mkdir", "readlink", "type", "whereis", "whatis", "notify-send", "kdialog", "zenity",
}
_KILL_OPTIONS = {
    'pkill': ('uUqgGOpPstFr', 'user uid euid ruid queue pgroup group older pid parent session terminal pidfile runstates '
              'signal cgroup ns nslist env'),
    'killall': ('uUyosnZ', 'user uid euid ruid younger-than older-than signal ns context'),
}
_USERS = {'u', 'U', 'user', 'uid', 'euid', 'ruid'}
_LOGOUT = re.compile(r'/Shutdown\b(?:(?!/Shutdown).)*\blogout|\bgnome-session-quit\b|\b(?:swaymsg|hyprctl dispatch) exit\b')
_SHELLS = {"sh", "bash", "dash", "ash", "zsh", "ksh", "fish", "csh", "tcsh"}


def _options(args, short='', long='', *, intermixed=False):
    opts, rest, it = {}, [], iter(args)
    for arg in it:
        if arg == '--':
            break
        if not arg.startswith('-') or arg == '-':
            rest.append(arg)
            if not intermixed:
                break
        elif arg.startswith('--'):
            key, eq, value = arg[2:].partition('=')
            opts[key] = next(it, '') if not eq and key in long.split() else value
        elif intermixed and re.fullmatch('-[A-Z]{3,}[0-9]*', arg):
            opts['signal'] = arg
        else:
            for i, key in enumerate(arg[1:], 2):
                if key in short:
                    opts[key] = arg[i:] or next(it, '')
                    break
                opts[key] = ''
    return opts, [*rest, *it]


def _risk(action):
    return f'«{action}» может закрыть твой сеанс со всеми программами, несохранённое пропадёт. {SAVE}'


def _desktop(p):
    # pkill ищет часть имени. Из спецсимволов допускаем точку.
    names = 'kwin_wayland kwin_x11 startplasma-wayland gnome-shell Xorg systemd-logind dbus-daemon dbus-broker sddm'
    return len(p) < 32 and any(re.search(re.escape(p.strip('^$')).replace(r'\.', '.'), n) for n in names.split())


def _kill(name, args):
    opts, programs = _options(args, *_KILL_OPTIONS[name], intermixed=True)
    full = name == 'pkill' and {'f', 'full'}.intersection(opts)
    pattern = r'\^?[\w/][\w./+ -]*\$?' if full else r'\^?[\w/][\w./+-]*\$?'
    if len(programs) > 128:
        raise _Limit
    for p in programs or ['']:
        broad = (full or _USERS.intersection(opts)) and not re.fullmatch(pattern, p)
        if broad or _SESSION.search(p) or (name == 'pkill' and programs and _desktop(p)):
            return _risk(' '.join([name, *args]))
    return ''


def _systemctl(words):
    _, args = _options(words, 'HMptos', 'host machine property type output signal root job-mode', intermixed=True)
    if not args:
        return ''
    verb, *units = args
    if verb in _POWER_WORDS | {'isolate', 'default', 'exit', 'rescue', 'emergency'}:
        return _risk(f'systemctl {verb}')
    if verb not in _STOPS and not (verb in _NOW and '--now' in words):
        return ''
    if len(units) > 128:
        raise _Limit
    for word in units:
        unit = word if re.search(r'\.[a-z]+$', word) else word + '.service'
        action = word.removesuffix('.target').removesuffix('.service').removeprefix('systemd-')
        if (action in _POWER_WORDS or unit in ('rescue.target', 'emergency.target')
                or (unit == 'graphical.target' and verb != 'start')):
            return _risk(f'systemctl {verb} {word}')
        if held := closes(unit, start=verb in ('start', 'enable')):
            soft = f' Настройки {LOGIND} применяет systemctl reload {LOGIND}.' if LOGIND in names(held) else ''
            return refusal(unit, held) + soft
    return ''


def _wide(text):
    text = re.sub(r"(?<=\w)['\"\\]+(?=\w)", '', text)
    if match := _LOGIN.search(text) or _POWER.search(text) or _LOGOUT.search(text) or re.search(r'\bkill\s+-\S+\s+-1\b', text):
        return _risk(match[0])
    for call in _CALL.findall(text):
        if why := _systemctl(re.findall(r'[\w@.-]+', call)):
            return why
    for name, tail in re.findall(r'\b(pkill|killall)\b([^;|&\n]*)', text):
        tail = re.sub(r'(?:\b\d+|\{\w+\})?[<>]+\|?\s*[^\s;]*', '', tail)
        if why := _kill(name, re.findall(r'[\w.=-]+', tail)):
            return why
    return ''


# Разделители важны только вне кавычек. shlex снимает кавычки уже с отдельного слова.
_REDIR = r'(?:\d+|\{\w+\})?(?:<<<|<<-?|>>|[<>]&|>\||<>|[<>])|&>>?'
_TOKEN = re.compile(r"""[ \t\r]+|\#[^\n]*|[<>$]\([^)]*\)|`[^`]*`|""" + rf'(?P<io>{_REDIR})|' +
                    r"""\|[|&]|&&|[;|&()\n]|(?:[^\s;|&()<>'"\\`]+|'[^']*'|"(?:[^"\\]|\\.)*"|\\.)+|.""")
_AUTO = re.compile(r'(?:\.(?:bashrc|bash_profile|bash_login|profile|zshrc|zprofile|zlogin|xprofile|xinitrc)|'
                   r'rc\.local|profile|bash\.bashrc|profile\.d|autostart|.*\.service\.d|cron(?:tab|\..*)?|.*\.(?:service|timer))')


def _scheduled(text, system=False):
    schedule = r'^(@\w+\s+|(?:[\d*/,-]+\s+){5})' + (r'\S+\s+' if system else '')
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith('#'):
            line = re.sub(schedule, '', line)
            yield re.sub(r'^Exec\w*\s*=\s*[-+!:@]*', '', line)


class _Limit(Exception):
    pass


class _Script:
    """Помним только файлы и переменные совета."""

    def __init__(self):
        self.files, self.names, self.memo = {}, {}, {}
        self.version, self.left, self.output = 0, 120_000, ''
        self.until = time.process_time() + 0.5   # своё время: на слабом компьютере долго отвечает systemd, это не повод

    def spend(self, size):
        self.left -= size
        if self.left < 0 or time.process_time() > self.until:
            raise _Limit

    def put(self, table, key, value):
        if table.get(key) != value:
            table[key] = value
            self.version += 1
        return ''

    def nested(self, text, stream=''):
        self.spend(len(text) + len(stream) + 32)
        key = text, stream, self.version
        if key not in self.memo:
            self.output = self.memo[key] = ''  # Цикл уже проверяет внешний вызов.
            if why := self.run(text, stream):
                return why
            self.memo[key] = self.output
        self.output = self.memo[key]
        return ''

    def save(self, path, append):
        key = Path(path)
        data = (self.files.get(key, '') if append else '') + self.output
        self.spend(len(data))
        self.put(self.files, key, data)
        if any(map(_AUTO.fullmatch, key.parts)):
            system = '/cron.d/' in path or path == '/etc/crontab'
            return self.nested('\n'.join(_scheduled(data, system)))
        return ''

    def run(self, text, stream):
        args, dest, redirect, append = [], '', '', False
        text = text.replace('\\\n', '') + '\n'
        pos = after = 0
        while pos < len(text):
            self.spend(8)
            token = _TOKEN.match(text, pos)
            raw, pos = token[0], token.end()
            if raw.startswith((' ', '\t', '\r', '#')):
                continue
            if raw in (';', '&', '&&', '|', '|&', '||', '(', ')', '\n'):
                if raw == '\n' and after:
                    pos, after = after, 0
                if not args and not dest and not stream:
                    continue
                self.output = stream
                if why := self.call(args, stream) or (dest and self.save(dest, append)):
                    return why
                stream = self.output if raw in ('|', '|&') and not dest else ''
                args, dest, redirect = [], '', ''
                continue
            if token['io']:
                redirect = raw[1:] if raw.startswith(('1>', '0<')) else raw
                continue
            inner = [] if raw.startswith("'") else re.findall(r'[$<>]\(([^)]*)|`([^`]*)', raw)
            if inner and (why := _wide(' ; '.join(a or b for a, b in inner))):
                return why
            try:
                word = shlex.split(raw, comments=False)[0] if re.search(r'''['"\\]''', raw) else raw
            except ValueError:
                return _wide(' '.join(args) + ' ' + token.string[token.start():])
            if redirect in ('>', '>>', '>|', '&>', '&>>'):
                dest, append = word, redirect.endswith('>>')
            elif redirect == '<':
                stream = self.files.get(Path(word), '')
            elif redirect == '<<<':
                stream = word
            elif redirect in ('<<', '<<-'):
                self.spend(len(text) - pos)
                start = text.find('\n', pos) + 1
                end = re.compile(r'(?m)^\t*' + re.escape(word) + r'$').search(text, start)
                after = end.end() + 1 if end else len(text)
                stream = text[start:end.start() if end else None]
                if raw == word and re.search(r'\$\(|`', stream) and (why := _wide(stream)):
                    return why
            elif not redirect:
                args.append(word)
            redirect = ''
        return ''

    def call(self, words, stream):
        if words[:1] == ['for'] and words[2:3] == ['in']:
            return self.put(self.names, words[1], words[3:])
        if len(words) == 1 and (match := re.fullmatch(r'(\w+)=(.*)', words[0], re.S)):
            return self.put(self.names, match[1], match[2].split())
        expanded = [self.names.get(w.strip('${}'), [w]) if w.startswith('$') else [w] for w in words]
        self.spend(sum(map(len, expanded)))
        words = [w for group in expanded for w in group]
        self.spend(sum(map(len, words)))
        while words:
            self.spend(len(words))
            cmd, *args = words
            name = cmd.rsplit('/', 1)[-1]
            if cmd in ('!', 'if', 'then', 'elif', 'else', 'while', 'until', 'do', '{') or re.match(r'^\w+=', cmd):
                words = args
                continue
            if '$' in cmd or '`' in cmd:
                return _wide(' '.join(words))
            if name in _SHELLS:
                opts, rest = _options(args, 'oO', 'rcfile init-file')
                if 'c' in opts or 'command' in opts:
                    return self.nested(rest[0], stream) if rest else self.nested(stream)
                if rest and 's' not in opts and rest[0] not in ('-', '/dev/stdin'):
                    return self.nested(self.files.get(Path(rest[0]), ''))
                return self.nested(stream)
            if name in ('su', 'runuser', 'script', 'sg'):
                for i, arg in enumerate(args):
                    if arg in ('--command', '--session-command') or re.fullmatch('-[a-zA-Z]*c', arg):
                        return self.nested(args[i + 1] if i + 1 < len(args) else stream)
                    if arg.startswith('--command='):
                        return self.nested(arg.partition('=')[2])
            if name not in _WRAPS:
                break
            short, long, skip = _WRAPS[name]
            opts, rest = _options(args, short, long)
            if name == 'flock' and len(rest) > 1 and rest[1] in ('-c', '--command'):
                return self.nested(rest[2], stream) if len(rest) > 2 else ''
            if name == 'runuser' and not {'u', 'user'}.intersection(opts):
                skip = 1
            if name == 'command' and {'v', 'V'}.intersection(opts):
                return ''
            if name == 'env' and (split := opts.get('S') or opts.get('split-string')):
                return self.nested(split + ' ' + shlex.join(rest))
            if name in ('ssh', 'watch', 'parallel'):
                if name == 'parallel' and ':::' in rest:
                    i = rest.index(':::')
                    if not i:
                        return self.nested('\n'.join(rest[1:]))
                    rest = rest[:i]
                tail = rest[skip:]
                if not tail:
                    return self.nested(stream)
                if len(tail) == 1 or re.search('[ ;|&]', tail[0]):
                    return self.nested(' '.join(tail), stream)
            if name == 'xargs' and stream:
                if marker := opts.get('I') or opts.get('replace'):
                    self.spend(sum(a.count(marker) for a in rest) * len(stream))
                    value = stream.strip()
                    rest = [a.replace(marker, value) for a in rest]
                elif rest and rest[-1] != '-c':
                    return self.nested(shlex.join(rest) + ' ' + stream)
                elif not rest:
                    return self.nested(stream)
            words = rest[skip:]
        else:
            return ''
        line = ' '.join(words)
        if name in _POWER_WORDS or (name in ('init', 'telinit') and set(args).intersection('0123456sS')):
            return _risk(line)
        if name == 'systemctl':
            return _systemctl(args)
        if name in ('pkill', 'killall'):
            return _kill(name, args)
        if (name == 'kill' and '-1' in args[1:]) or _LOGOUT.search(line) or (name == 'loginctl' and _LOGIN.search(line)):
            return _risk(line)
        if name in ('echo', 'printf'):
            values = args[1:] if args and args[0] in ('-n', '-e', '-ne', '--') else args
            if name == 'printf' and values:
                fmt, *values = values
                it = iter(values)
                fmt = fmt.replace('\\n', '\n')
                slots = len(re.findall('%[bs]', fmt))
                copies = max(1, (len(values) + slots - 1) // slots) if slots else 1
                self.spend(len(fmt) * copies)
                self.output = re.sub('%[bs]', lambda _: next(it, ''), fmt * copies)
            else:
                self.output = ' '.join(values) + '\n'
                if args and args[0] in ('-e', '-ne'):
                    self.output = self.output.replace('\\n', '\n')
        elif name == 'tee':
            opts, paths = _options(args)
            for path in paths:
                self.output = stream
                if why := self.save(path, 'a' in opts or 'append' in opts):
                    return why
            self.output = stream
        elif name in ('cat', 'at', 'batch', 'cron', 'crontab'):
            parts = [stream, *(self.files.get(Path(a), '') for a in args)]
            self.spend(sum(map(len, parts)))
            self.output = ''.join(parts)
            if name != 'cat':
                return self.nested('\n'.join(_scheduled(self.output)))
        elif name in ('eval', 'trap'):
            return self.nested(' '.join(args) if name == 'eval' else next(iter(args), ''))
        elif name == 'find':
            for i, arg in enumerate(args):
                if arg in ('-exec', '-execdir', '-ok', '-okdir'):
                    end = next((j for j in range(i + 1, len(args)) if args[j] in (';', '+')), len(args))
                    if why := self.nested(shlex.join(args[i + 1:end])):
                        return why
        elif name in ('.', 'source') and args:
            return self.nested(self.files.get(Path(args[0]), ''))
        elif Path(cmd) in self.files:
            return self.nested(self.files[Path(cmd)])
        elif name not in _DATA or (name in ('git', 'rg', 'less', 'man') and
                any(a.startswith(('--pre', '-c', '--ext-diff', '-O', '--open-files', '+')) for a in args)):
            self.spend(len(stream))
            if m := re.fullmatch(r"""python[\d.]* -c print\(\s*(['"])([^'"\\]*)\1\s*\)""", line):
                self.output = m[2] + '\n'
                return ''
            if not stream and re.fullmatch(r'perl (?:-[ipn]+ )*-[ipn]*e s/[\w .^-]+/[\w .-]*/[gi]*(?: [\w./-]+)?', line):
                return ''
            if why := _wide(line + ' ' + stream):
                return why
            if self.files:
                for arg in args:
                    if (data := self.files.get(Path(arg))) and (why := self.nested(data)):
                        return why
        return ''


def command(text: str) -> str:
    """Почему совет может закрыть сеанс. Защита от ошибки, а не от злого умысла."""
    try:
        return _Script().nested(text)
    except (_Limit, RecursionError):
        return 'Не удалось проверить весь совет. Выполнять его опасно для сеанса. Раздели совет на части.'
