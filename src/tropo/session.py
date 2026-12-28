"""На чём держится сеанс человека. Остановить такую службу значит закрыть его программы вместе с несохранённым.

Список здесь один, по нему решают все: действия, откат, малыш, Codex. Одних имён мало: у службы бывает второе имя,
а вместе с graphical.target systemd перезапустит и окно входа. Поэтому спрашиваем его, кто остановится следом.
"""

from __future__ import annotations

import re
import shlex
import time

from .base import sh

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
