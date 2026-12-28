"""На чём держится сеанс человека. Остановить такую службу значит закрыть его программы вместе с несохранённым.

Список здесь один, по нему решают все: действия, откат, малыш, Codex. Одних имён мало: у службы бывает второе имя,
а вместе с graphical.target systemd перезапустит и окно входа. Поэтому спрашиваем его, кто остановится следом.
"""

from __future__ import annotations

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
    # Окно входа: сеанс запущен из него.
    "plasmalogin", "sddm", "gdm", "lightdm", "greetd", "lxdm", "ly", "display-manager",
    # Отдают окнам видеокарту, мышь и клавиатуру. KWin просит их один раз, при запуске: новой копии он не узнает.
    "systemd-logind", "seatd",
    # logind отбирает экран у того, кто пропал с шины.
    "dbus", "dbus-broker",
    # Сам сеанс. Последние живут у systemd человека, до них достаёт только команда.
    "user", "user-runtime-dir", "graphical-session", "graphical-session-pre", "plasma-core", "plasma-workspace",
    "plasma-workspace-wayland", "plasma-kwin_wayland",
    # Вход без окон.
    "getty", "autovt", "serial-getty", "console-getty", "container-getty", "kmsconvt",
    # Первая пускает входить, остальные при остановке закрывают домашние папки.
    "systemd-user-sessions", "systemd-homed", "systemd-homed-activate",
)
HOLDS = re.compile(rf"({'|'.join(NAMES)}|user-\d+|run-user-\d+|session-\w+)(@.*)?\.[a-z]+")
LOGIND = "systemd-logind.service"

LATER = "подействует после перезагрузки"
SAVE = "Сохрани работу и перезагрузи компьютер, когда будет удобно."
WHEN = f"Подействует после перезагрузки: сейчас нельзя, закроется твой сеанс вместе с программами. {SAVE}"

# man systemd.unit: кто остановится следом за службой, кто запустится вместе с ней и кого её запуск остановит.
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
            raw = _power_query("loginctl", "show-session", sid, "-p", "Active,Remote,Type,User,Class,Seat")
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


def power_owner(event: str) -> PowerOwner | None:
    """None только если достоверно нет низкоуровневого держателя; при неизвестности отказ."""
    holders = power_inhibitors(event)
    if not holders:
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
    """Что systemd знает о службах. Молчит: остаются одни имена."""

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
    """Все имена службы: display-manager.service это, например, plasmalogin.service."""
    units = _Units()
    units.ask([unit])
    return units.named(unit)


def closes(unit: str, *, start: bool = False) -> str:
    """Какая служба сеанса остановится, если перезапустить эту. start: если только запустить. Никакая: пусто."""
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
    """Чем применить настройку службы сейчас, не закрыв сеанс: restart, reload или start. Нечем: пусто, до перезагрузки."""
    units = _Units()
    units.ask([unit])
    if LOGIND in units.named(unit):
        return "start" if units[unit].get("ActiveState") in (["inactive"], ["failed"]) else "reload"
    return "" if closes(unit) else "restart"


def booted() -> float:
    """Когда включили компьютер."""
    return time.time() - time.clock_gettime(time.CLOCK_BOOTTIME)


def waits(row) -> bool:
    """Изменение из журнала записано, но перезагрузки с тех пор не было."""
    return row["note"] == LATER and row["at"] > booted()


def refusal(unit: str, held: str) -> str:
    """Почему не трогаем и что делать человеку."""
    why = "на ней держится твой сеанс" if held == unit else f"вместе с ней остановится {held}, а на ней держится твой сеанс"
    return f"{unit} сейчас не трогаю: {why}, и закроются все программы. {SAVE}"


_CALL = re.compile(r"\bsystemctl\b([^\n;|&]*)")
_STOPS = {"stop", "restart", "try-restart", "reload-or-restart", "try-reload-or-restart", "kill", "start"}
_NOW = {"enable", "reenable", "disable", "mask"}                 # трогают саму службу только вместе с --now
_KILLS = re.compile(r"\bloginctl\b[^\n;|&]*\b(?:terminate|kill)-(?:session|user|seat)\b|\b(?:pkill|killall)\b[^\n;|&]*\b"
                    r"(?:kwin_wayland\w*|startplasma\w*|plasmalogin|sddm|systemd-logind|dbus-broker\w*|dbus-daemon)\b")


def command(text: str) -> str:
    """Почему команду нельзя выполнять: она закроет сеанс. Можно: пусто. Это защита от плохого совета, а не от злого умысла."""
    if found := _KILLS.search(text):
        return f"«{found[0].strip()}» закроет твой сеанс со всеми программами, несохранённое пропадёт. {SAVE}"
    for call in _CALL.findall(text):
        words = re.findall(r"[^\s'\"()]+", call)
        if stop := next((w for w in words if w in ("isolate", "rescue", "emergency")), ""):
            return f"systemctl {stop} закроет твой сеанс со всеми программами, несохранённое пропадёт. {SAVE}"
        at = next((i for i, w in enumerate(words) if w in _STOPS or (w in _NOW and "--now" in words)), None)
        for word in words[at + 1:] if at is not None else ():
            unit = word if re.search(r"\.[a-z]+$", word) else word + ".service"
            if not word.startswith("-") and (held := closes(unit, start=words[at] in ("start", "enable"))):
                soft = f" Настройки {LOGIND} применяет systemctl reload {LOGIND}." if LOGIND in names(held) else ""
                return refusal(unit, held) + soft
    return ""
