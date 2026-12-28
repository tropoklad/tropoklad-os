"""Вид рабочего стола человека: тема, значки, обои.

Эти настройки лежат в домашней папке, а она в снимки не входит. Поэтому перед работой Codex
откладываем их отдельно и при отмене возвращаем. Ходим туда от имени самого человека.
"""

from __future__ import annotations

import json
import os
import pwd
import re
import secrets
import subprocess
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from . import session
from .base import LIB, STATE, Refused, TropoError, sh, write_atomic

SAVED = STATE / "looks"
FILES = ("kdeglobals", "kdedefaults", "plasmarc", "kcminputrc", "kwinrc", "ksplashrc", "gtkrc", "gtkrc-2.0", "xsettingsd",
         "gtk-3.0/settings.ini", "gtk-4.0/settings.ini", "plasma-org.kde.plasma.desktop-appletsrc")


def _tar(person: str, *args: str, data: bytes | None = None) -> bytes:
    conf = f"{pwd.getpwnam(person).pw_dir}/.config"
    p = subprocess.run(["runuser", "-u", person, "--", "tar", "-C", conf, *args], input=data, capture_output=True,
                       timeout=60, check=False)
    if p.returncode:
        action = "сохранить" if data is None else "вернуть"
        raise TropoError(f"Не удалось {action} настройки рабочего стола.")
    return p.stdout


def save(cid: int, person: str) -> None:
    if not person:
        return
    SAVED.mkdir(mode=0o700, parents=True, exist_ok=True)
    (SAVED / f"{cid}.tar").write_bytes(_tar(person, "--ignore-failed-read", "-cf", "-", *FILES))
    (SAVED / f"{cid}.who").write_text(person)


def restore(cid: int) -> str:
    """Вернуть вид, каким он был до изменения cid. Не откладывали, значит нечего и возвращать."""
    # Настройки питания — существенная часть отмены, в отличие от темы и обоев.
    note = power_restore(cid)
    tar, who = SAVED / f"{cid}.tar", SAVED / f"{cid}.who"
    if not who.exists():
        return note
    person = who.read_text()
    _tar(person, "-xf", "-", data=tar.read_bytes())
    for args in (("/KIconLoader", "org.kde.KIconLoader", "iconChanged", "i", "0"),
                 ("/KGlobalSettings", "org.kde.KGlobalSettings", "notifyChange", "ii", "0", "0")):
        sh(str(LIB / "as-person"), "busctl", "--user", "emit", *args, env={"TROPO_PERSON": person})

    return note


# PowerDevil 6.8.4: PowerDevilProfileSettings.kcfg, daemon/powerdevilenums.h.
# Не трогаем действие критического заряда, длинное нажатие, таймеры и глобальные настройки.
POWER_PROFILES = ("AC", "Battery", "LowBattery")
POWER_KEYS = {"lid": "LidAction", "power": "PowerButtonAction"}
POWER_VALUES = {"ignore": "0", "sleep": "1"}
POWER_GROUP = "SuspendAndShutdown"
POWER_FILE = "powerdevilrc"


_POWER_CID: ContextVar[int | None] = ContextVar("power_change_id", default=None)


@contextmanager
def power_transaction(cid: int):
    """Единственный cid из engine.apply, под его обычным замком."""
    token = _POWER_CID.set(cid)
    try:
        yield
    finally:
        _POWER_CID.reset(token)


def power_cid() -> int:
    cid = _POWER_CID.get()
    if cid is None:
        raise Refused("Нет номера изменения для отмены PowerDevil. Ничего не менял.")
    return cid


def _power_path(owner: session.PowerOwner) -> Path:
    result = session.as_power_person(owner, "/usr/lib/qt6/bin/qtpaths6", "--writable-path", "GenericConfigLocation")
    raw = result.out.removesuffix("\n").removesuffix("\r")
    if not result.ok or not raw.startswith("/") or not raw.isprintable():
        raise Refused("Не удалось определить папку настроек PowerDevil этого пользователя.")
    return Path(raw) / POWER_FILE


def _power_args(path: Path | str, profile: str, key: str) -> tuple[str, ...]:
    if profile not in POWER_PROFILES or key not in POWER_KEYS.values():
        raise Refused("Неизвестный профиль или ключ PowerDevil.")
    return ("--file", str(path), "--group", profile, "--group", POWER_GROUP, "--key", key)


def _power_number(value: str | None) -> bool:
    return value is None or (isinstance(value, str) and re.fullmatch(r"[0-9]{1,10}", value) is not None
                             and int(value) <= 4294967295)


def power_read(owner: session.PowerOwner, path: Path | str, profile: str, key: str) -> str | None:
    """Абсолютный путь читает именно локальный файл, а не унаследованное значение из /etc/xdg."""
    missing = "tropo-absent-" + secrets.token_hex(16)
    result = session.as_power_person(owner, "kreadconfig6", *_power_args(path, profile, key), "--default", missing)
    if not result.ok:
        raise Refused("Не удалось прочитать настройку PowerDevil.")
    value = result.out.removesuffix("\n").removesuffix("\r")
    if value == missing:
        return None
    if not _power_number(value):
        raise Refused("Непонятное значение настройки PowerDevil, не хочу потерять его при отмене.")
    return value


def power_write(owner: session.PowerOwner, path: Path | str, profile: str, key: str, value: str | None) -> None:
    if not _power_number(value):
        raise Refused("Непонятное значение настройки PowerDevil.")
    args = ("--delete",) if value is None else (value,)
    result = session.as_power_person(owner, "kwriteconfig6", *_power_args(path, profile, key), *args)
    if not result.ok:
        raise Refused("PowerDevil не разрешил записать настройку.")


def _power_snapshot(cid: int) -> Path:
    if type(cid) is not int or cid <= 0:
        raise Refused("Нет номера изменения для отмены PowerDevil.")
    return SAVED / f"{cid}.power.json"


def _power_sync(path: Path) -> None:
    # Отмена должна пережить остановку процесса и потерю питания до первой записи пользователю.
    for target in (path, SAVED, SAVED.parent):
        fd = os.open(target, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _power_save(cid: int, records: list[dict]) -> None:
    SAVED.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = _power_snapshot(cid)
    write_atomic(path, json.dumps(records, ensure_ascii=False), mode=0o600)
    _power_sync(path)


class PowerRestorePending(TropoError):
    """Настройки питания ещё не возвращены; журнал обязан оставить изменение открытым."""


def power_snapshot_exists(cid: int) -> bool:
    return _power_snapshot(cid).exists()


def power_system_reverted(cid: int) -> bool:
    return (SAVED / f"{cid}.power-system-returned").exists()


def power_remember_system_revert(cid: int) -> None:
    path = SAVED / f"{cid}.power-system-returned"
    write_atomic(path, "returned", mode=0o600)
    _power_sync(path)


def _power_load(cid: int) -> list[dict]:
    path = _power_snapshot(cid)
    if not path.exists():
        return []
    try:
        records = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise Refused("Не удалось прочитать снимок настроек PowerDevil.") from error
    if not isinstance(records, list):
        raise Refused("Не удалось прочитать снимок настроек PowerDevil.")
    for record in records:
        if (not isinstance(record, dict) or record.get("event") not in POWER_KEYS
                or type(record.get("uid")) is not int or not isinstance(record.get("person"), str)
                or not isinstance(record.get("path"), str) or not record["path"].startswith("/")
                or Path(record["path"]).name != POWER_FILE or not isinstance(record.get("entries"), list)
                or type(record.get("restore_pending", False)) is not bool
                or not isinstance(record.get("kept", []), list)
                or any(p not in POWER_PROFILES for p in record.get("kept", []))):
            raise Refused("Не удалось прочитать снимок настроек PowerDevil.")
        for item in record["entries"]:
            if (not isinstance(item, dict) or item.get("profile") not in POWER_PROFILES
                    or "before" not in item or not _power_number(item["before"]) or item.get("after") not in POWER_VALUES.values()
                    or type(item.get("armed")) is not bool):
                raise Refused("Не удалось прочитать снимок настроек PowerDevil.")
        if [item["profile"] for item in record["entries"]] != list(POWER_PROFILES):
            raise Refused("Не удалось прочитать снимок профилей PowerDevil.")
    return records


def _power_restore_record(owner: session.PowerOwner, record: dict, *, immediate=False,
                          persist=lambda: None) -> tuple[bool, list[str]]:
    """Сравнить с НАШИМ значением, а не вернуть весь пользовательский файл."""
    if (owner.uid, owner.person) != (record["uid"], record["person"]):
        raise Refused("Настройки PowerDevil теперь принадлежат другому сеансу. Не трогаю.")
    path = _power_path(owner)
    if str(path) != record["path"]:
        raise Refused("Настройки PowerDevil теперь принадлежат другому сеансу. Не трогаю.")
    changed, notes = False, []
    key = POWER_KEYS[record["event"]]
    for item in reversed(record["entries"]):
        if not item["armed"]:
            continue
        profile, before, after = item["profile"], item["before"], item["after"]
        try:
            current = power_read(owner, path, profile, key)
            if current != before:
                if current != after or (not immediate and power_read(owner, POWER_FILE, profile, key) != after):
                    if immediate:
                        notes.append(f"{_power_setting_name(record['event'], profile)}: ручной выбор сохранён.")
                    elif profile not in record.setdefault("kept", []):
                        record["kept"].append(profile)
                else:
                    changed = True
                    power_write(owner, path, profile, key, before)
                    if power_read(owner, path, profile, key) != before:
                        raise Refused("Не подтвердилось прежнее значение.")
            if not immediate:
                # На повторной отмене не трогаем уже возвращённый или оставленный человеку ключ.
                item["armed"] = False
                persist()
        except (OSError, Refused) as error:
            text = f"{_power_setting_name(record['event'], profile)}: не удалось вернуть настройку: {error}"
            if not immediate:
                raise Refused(text) from error
            notes.append(text)
    return changed, notes


def _power_setting_name(event: str, profile: str) -> str:
    tab = {"AC": "От сети", "Battery": "От батареи", "LowBattery": "При низком заряде"}[profile]
    key = {"lid": "при закрытии крышки", "power": "при нажатии кнопки питания"}[event]
    return f"Питание, вкладка «{tab}», действие {key}"


def _power_reload_back(owner: session.PowerOwner, event: str) -> None:
    if session.power_owner(event) != owner:
        raise Refused("PowerDevil сменился. Изменения в файле не подтверждены в сеансе.")
    session.power_refresh(owner)


def power_restore(cid: int) -> str:
    """Отмена в том же пользователе; новый PID после перезагрузки допустим, новый пользователь нет."""
    notes = []
    try:
        records = _power_load(cid)
        for record in reversed(records):
            if any(item["armed"] for item in record["entries"]) or record.get("restore_pending"):
                owner = session.power_owner(record["event"])
                if owner is None:
                    raise Refused("PowerDevil ещё не запущен или не держит событие.")
                # Даже если запись уже вернулась, пережить сбой до refreshStatus надо с открытой отменой.
                record["restore_pending"] = True
                _power_save(cid, records)
                _power_restore_record(owner, record, persist=lambda: _power_save(cid, records))
                _power_reload_back(owner, record["event"])
                record["restore_pending"] = False
                _power_save(cid, records)
            for profile in record.get("kept", []):
                notes.append(f"{_power_setting_name(record['event'], profile)}: ручной выбор сохранён")
    except (OSError, Refused, TropoError, KeyError, ValueError, subprocess.SubprocessError) as error:
        raise PowerRestorePending(f"Не вышло отменить настройку питания: {str(error).rstrip('.')}. "
                                  f"Шаг {cid} остаётся открытым. Когда PowerDevil запустится, повтори: "
                                  f"sudo tropo undo {cid}") from error
    return (". " + ". ".join(notes)) if notes else ""


def power_apply(cid: int, owner: session.PowerOwner, event: str, behavior: str) -> tuple[bool, str]:
    """Только три фиксированных ключа профилей; bool — подтверждено действие, не только запись."""
    if event not in POWER_KEYS or behavior not in POWER_VALUES:
        raise Refused("Понимаю только крышку/кнопку и сон/не делать ничего.")
    if session.power_owner(event) != owner:
        raise Refused("PowerDevil сменился. Ничего не менял.")
    if event == "lid":
        session.power_lid(owner)  # не пишем до подтверждения, что живой обработчик отвечает
    path = _power_path(owner)
    key, value = POWER_KEYS[event], POWER_VALUES[behavior]
    records = _power_load(cid)
    if any(record["event"] == event for record in records):
        raise Refused("Эту настройку уже меняли в том же изменении. Не меняю второй раз.")
    entries = [{"profile": profile, "before": power_read(owner, path, profile, key), "after": value, "armed": False}
               for profile in POWER_PROFILES]
    record = {"event": event, "person": owner.person, "uid": owner.uid, "path": str(path), "entries": entries}
    records.append(record)
    _power_save(cid, records)
    try:
        for entry in entries:
            profile = entry["profile"]
            if power_read(owner, path, profile, key) != entry["before"]:
                raise Refused("Настройка изменилась после чтения, не затираю ручной выбор.")
            if session.power_owner(event) != owner:
                raise Refused("PowerDevil сменился.")
            if entry["before"] != value:
                entry["armed"] = True
                _power_save(cid, records)
                # Обычный относительный KConfig: уважает глобальную неизменяемость.
                power_write(owner, POWER_FILE, profile, key, value)
            if power_read(owner, path, profile, key) != value or power_read(owner, POWER_FILE, profile, key) != value:
                raise Refused("Записанное значение не подтвердилось.")
        _power_reload_back(owner, event)
        if session.power_owner(event) != owner:
            raise Refused("Не удалось подтвердить, что PowerDevil продолжает держать событие.")
        if event == "lid":
            action, triggers = session.power_lid(owner)
            if action != int(value):
                raise Refused("PowerDevil не применил значение крышки.")
            if behavior == "sleep" and not triggers:
                raise Refused("PowerDevil сейчас запрещает действие крышки при внешнем мониторе; эту настройку не трогаю.")
    except (OSError, Refused) as error:
        # Немедленно вернуть только записанное нами, даже если демон перестал отвечать после записи.
        try:
            changed, notes = _power_restore_record(owner, record, immediate=True)
        except (OSError, Refused) as back:
            changed, notes = False, [f"Не удалось подтвердить возврат: {back}"]
        if changed:
            try:
                _power_reload_back(owner, event)
            except Refused as back:
                notes.append(str(back))
        # Журнал оставляем: штатный откат ещё раз проверит текущие значения.
        raise Refused(f"{error} Отмена изменений PowerDevil: " +
                      (" ".join(notes) if notes else "прежние значения сохранены.")) from error
    text = "PowerDevil: от сети, от батареи и при низком заряде. Защиту от полной разрядки не менял."
    if event == "power":
        return False, "Записал настройку кнопки питания, проверь сам. " + text
    return True, "PowerDevil применил настройку крышки. " + text


def power_proven(owner: session.PowerOwner, event: str, behavior: str) -> bool:
    if event not in POWER_KEYS or behavior not in POWER_VALUES or session.power_owner(event) != owner:
        return False
    key, value, path = POWER_KEYS[event], POWER_VALUES[behavior], _power_path(owner)
    if not all(power_read(owner, path, profile, key) == value and power_read(owner, POWER_FILE, profile, key) == value
               for profile in POWER_PROFILES):
        return False
    if event == "power":
        return False   # кнопка: можем проверить запись, не действие
    action, triggers = session.power_lid(owner)
    return action == int(value) and (behavior == "ignore" or triggers)
