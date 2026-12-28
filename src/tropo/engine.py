"""Единственное место, где система меняется.

Порядок всегда один: снимок, изменение, проверка здоровья, второй снимок. Стало хуже или
не получилось, возвращаем как было. Нет снимка, нет изменения.
"""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass

from . import actions, codex, games, health, journal, look, session, snap, upgrade
from .actions import ALL, SESSION_AUDIO, Args, Refused, describe, steam_plan
from .base import STATE, TropoError, sh
from .look import PowerRestorePending

SETTLE = 5          # секунд на то, чтобы служба успела упасть, если собиралась

BIG = {"update_system", "update_self"}      # оборвётся: система или сам Тропо могут не запуститься
CUT = "прервано до проверки"                 # пометка в журнале: оборвали питание или саму программу, всё вернули
WAIT = 60           # секунд ждём, пока закончит другой
_mine = False       # замок уже наш: accept зовёт apply, back_to зовёт undo

on_start: ContextVar[Callable[[int], None] | None] = ContextVar("on_start", default=None)
Step = tuple[str, Args]


class NoReturnPoint(TropoError):
    """До первого действия не удалось создать снимок."""


@dataclass
class Outcome:
    id: int
    ok: bool
    text: str
    later: bool = False         # записано, но подействует после перезагрузки: «работает» говорить нельзя
    saved_only: bool = False    # запись проверена, действие ещё нет


@contextmanager
def alone() -> Iterator[None]:
    """Систему меняет кто-то один. Иначе пары снимков пересекутся, и откат одного вернёт файлы другого.

    Замок держит ядро: процесс убили, и он снят. Дочерним программам он не достаётся.
    """
    global _mine
    if _mine:
        yield
        return
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "engine.lock").open("a") as lock:
        end = time.monotonic() + WAIT
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > end:
                    raise TropoError("Систему сейчас меняет другой мастер. Ничего не трогал, попробуй позже.") from None
                time.sleep(0.2)
        _mine = True
        try:
            yield
        finally:
            _mine = False


def _label(steps: list[Step]) -> str:
    """Подпись снимка латиницей: русскую snapper хранит кодами, и меню загрузки показывает их как есть."""
    return "; ".join(" ".join([n, *(a[k] for k in ("package", "unit", "path") if a.get(k))]) for n, a in steps)


def _not_in_snapshot() -> None:
    if snap.booted():
        raise TropoError("Компьютер загружен в снимок: всё, что здесь изменить, пропадёт после перезагрузки. "
                         "Вернуть систему из снимка: sudo tropo rollback НОМЕР. Список: tropo snapshots")


def _check(steps: list[Step]) -> list[Step]:
    return [(name, ALL[name].check(args)) for name, args in steps]


@alone()
def apply(steps: list[Step], goal: str, why: str, by: str, *, plan=None) -> Outcome:
    """Выполнить шаги как одно изменение с одним откатом.

    Заранее проверяем только первый шаг: служба из второго может появиться после первого.
    """
    _not_in_snapshot()
    recover_self()
    steps = _check(steps[:1]) + steps[1:]
    big = any(n in BIG for n, _ in steps)
    updating = any(n == "update_system" for n, _ in steps)
    if updating:
        try:
            steam = steam_plan(steps)
            if plan is None:
                plan, packages, _ = games.prepare(steam)
                if steam and packages != [a["package"] for _, a in steps[2:]]:
                    raise Refused("Состав установки Steam изменился. Запроси установку снова.")
            previous, modules = upgrade.files(), upgrade.modules()
            plan.check([a["package"] for _, a in steps[2:]] if steam else [], clean=True)
        except (OSError, ValueError) as error:
            raise Refused(str(error)) from error
    actions.download(steps)
    before = health.probe()
    try:
        pre = snap.pre(f"before {_label(steps)}")
    except (TropoError, OSError) as error:
        raise NoReturnPoint(str(error)) from error
    cid = journal.add(by, goal, why, steps, pre, "started")
    try:
        if any(name == "codex" for name, _ in steps):
            look.save(cid, codex.person())
        upgrade.begin()
    except (OSError, TropoError) as error:
        journal.finish(cid, "refused", note=str(error))
        raise TropoError(f"Не смог подготовить отмену. Ничего не менял. {error}") from error
    remember = on_start.get()
    if remember:
        remember(cid)
    units: dict[str, bool] = {}                # затронутые службы: работала ли каждая до изменения
    out: list[str] = []
    bad: list[str] = []
    later = False
    saved_only = False
    reboot_safe = True
    try:
        if big:
            snap.way_back(pre)
        if updating:
            journal.track(cid, upgrade.boot_id(), health.baseline(before))
            upgrade.mark().touch()
        for name, raw in steps:
            args = ALL[name].check(raw)
            # При откате не трогаем одноимённую системную службу вместо пользовательской.
            audio = name == "enable_unit" and args.get("unit") in SESSION_AUDIO
            if not audio and (u := args.get("unit")) and u not in units:
                units[u] = _active(u)
                journal.finish(cid, "started", units=units)     # убьют на полпути: undo будет знать, что поднимать
            if name == "update_system":
                if plan.keyring:
                    upgrade.progress.get()("Обновляю ключи Arch…")
                    keys = actions.keyring()
                    if not keys.ok:
                        bad.append("не удалось обновить ключи Arch")
                        out.append(keys.out)
                        break
                upgrade.progress.get()("Устанавливаю пакеты Arch…")
            if name == "power_behavior":
                with look.power_transaction(cid):
                    r = ALL[name].run(args)
            else:
                r = ALL[name].run(args)
            out.append(r.out)
            later |= r.later
            saved_only |= r.saved_only
            reboot_safe &= r.reboot_safe
            if not r.ok:
                bad.append(f"не вышло {describe(name, args)}")
                break
        else:
            if updating:
                upgrade.progress.get()("Проверяю систему…")
            time.sleep(SETTLE)
            after = health.probe()
            if updating:
                after = _revive(before, after)
            bad = health.worse(before, after)
            if updating and not bad:
                out.append(upgrade.changes(previous, modules, reboot_safe=reboot_safe))
    except (OSError, ValueError, Refused, TropoError) as e:
        bad.append(f"ошибка: {e}")
    except KeyboardInterrupt:
        bad.append("прервано с клавиатуры")
    post = None
    try:
        post = snap.post(pre, f"after {_label(steps)}")
    except TropoError as e:                     # чаще всего кончилось место. Без второго снимка потом не отменить
        bad.append("второй снимок не сделан, " + str(e).rpartition("snapper ответил: ")[2].partition("\n")[0])
    if bad:
        note = ", ".join(bad)
        if big:
            with suppress(OSError):            # возврат тоже может оборваться. Нет места на пункт меню: возвращаем без него
                snap.way_back(pre)
        try:
            power = _power_snapshot(cid, steps)
            if power:
                journal.finish(cid, "started", post, note, units)
            back = _revert_once(cid, pre, post or 0, units, power=power)
        except TropoError as e:
            raise TropoError(f"Изменение {cid} не удалось ({note}), и вернуть файлы сразу не вышло: {e}\n"
                             f"Исправь причину и набери: sudo tropo undo {cid}") from e
        snap.forget_way()
        if updating:
            _revive(before, health.probe())
        extra = _look_back(cid)
        back = back.rstrip(".") + extra if extra.startswith(".") else back + extra
        journal.finish(cid, "reverted", post, note, units)
        upgrade.mark("unfinished").unlink(missing_ok=True)
        return Outcome(cid, False, f"{note}. {back}\n" + "\n".join(out))
    text = "\n".join(filter(None, out))
    journal.finish(cid, "done", post, text if updating else session.LATER if later else "", units)
    if big:
        # Только после записи «готово»: оборвись всё между ними, загрузилось бы новое ядро, а файлы вернулись бы старые.
        snap.forget_way()
    upgrade.mark("unfinished").unlink(missing_ok=True)
    return Outcome(cid, True, text, later, saved_only)


def _reload() -> None:
    """Файлы служб сменились: пусть systemd их перечитает.

    Вернули другую версию самого systemd: запущенный ищет библиотеки прежней и не поднимет ничего, даже меню «Пуск»,
    пока не перезапустит сам себя. То же у systemd каждого вошедшего человека.
    """
    try:
        replaced = str((upgrade.PROC / "1/exe").readlink()).endswith(" (deleted)")
    except OSError:
        replaced = False
    if not replaced:
        sh("systemctl", "daemon-reload")
        return
    sh("systemctl", "daemon-reexec", timeout=120)
    sh("systemctl", "kill", "--kill-whom=main", "--signal=SIGRTMIN+25", "user@*.service")


def _revive(before: health.Health, after: health.Health) -> health.Health:
    """Поднять службы, упавшие за обновление, и посмотреть ещё раз.

    Пока pacman меняет systemd, не запускается ничего: служба пять раз подряд не находит библиотеку и упирается
    в предел запусков. Система при этом здорова. Сломанная по-настоящему упадёт снова.
    """
    if not (fallen := sorted(after.failed - before.failed)):
        return after
    if not (safe := [u for u in fallen if not session.closes(u, start=True)]):
        return after
    sh("systemctl", "reset-failed", *safe)
    sh("systemctl", "start", *safe, timeout=120)
    time.sleep(SETTLE)
    return health.probe()


def _active(unit: str) -> bool:
    return sh("systemctl", "is-active", unit).ok


def _revert(pre: int, post: int, units: dict[str, bool]) -> str:
    # Что появилось с изменением, гасим до возврата файлов: потом systemd забудет, как это делать.
    if False in units.values():
        snap.require_pair(pre, post)
    verbs = {u: session.verb(u) for u in units}
    for u, was in units.items():
        if not was and verbs[u] == "restart":
            sh("systemctl", "stop", u, timeout=120)
    snap.revert(pre, post)
    _reload()
    for u, was in units.items():
        sh("systemctl", "reset-failed", u)
        if was and verbs[u]:
            sh("systemctl", verbs[u], u, timeout=120)
    return "Вернул файлы как были."


def _power_snapshot(cid: int, steps: list[Step]) -> bool:
    return any(n == "power_behavior" for n, _ in steps) and look.power_snapshot_exists(cid)


def _revert_once(cid: int, pre: int, post: int, units: dict[str, bool], *, power: bool) -> str:
    # При повторе PowerDevil системные файлы уже могли вернуться. Не повторяем snapper после нового ручного выбора.
    if power and look.power_system_reverted(cid):
        return "Системные файлы уже вернул."
    text = _revert(pre, post, units)
    if power:
        look.power_remember_system_revert(cid)
    return text


@alone()
def undo(cid: int | None) -> str:
    """Отменить изменение агента. Перед отменой тоже делаем снимок.

    Не закончено тоже отменяем: замок у нас, значит, того, кто начинал, уже нет. Второго снимка у такого изменения нет,
    берём следующий по порядку: всё, что было позже, останется.
    """
    _not_in_snapshot()
    row = journal.get(cid)
    if row["status"] not in ("done", "started"):
        raise TropoError(f"Изменение {row['id']}: {journal.STATUS[row['status']]}, отменять нечего.")
    if row["pre"] is None:
        raise TropoError(f"У изменения {row['id']} нет снимка.")
    _not_entangled(row)
    before = snap.single(f"before undo {row['id']}")
    mark = upgrade.begin(row["id"])             # питание пропадёт посреди отмены: доделаем при загрузке
    steps = json.loads(row["steps"])
    if any(n in BIG for n, _ in steps):
        with suppress(OSError):
            snap.way_back(before)
    try:
        _revert_once(row["id"], *_pair(row), json.loads(row["units"]), power=_power_snapshot(row["id"], steps))
    except TropoError:
        mark.unlink(missing_ok=True)            # про это человек уже знает, при загрузке вышло бы то же самое
        snap.forget_way()
        raise
    snap.forget_way()
    lost = _look_back(row["id"])
    note = row["note"] if row["note"] != session.LATER else ""
    # После изменения уже перезагружались: служба сеанса работает по нему, и прежние настройки прочтёт только при загрузке.
    if row["at"] < session.booted() and any(
            n != "restart_unit" and a.get("unit") and not session.verb(a["unit"]) for n, a in steps):
        note = f"отмена {session.LATER}"
        lost += f". Файлы вернул, отмена {session.LATER}: сейчас нельзя, закроется твой сеанс"
    journal.finish(row["id"], "undone", note=note)
    journal.tweak_undone(row["id"])
    mark.unlink(missing_ok=True)
    return "; ".join(describe(n, a) for n, a in steps) + lost


def _look_back(cid: int) -> str:
    """Файлы системы уже вернулись. Из-за темы и обоев отмену не бросаем: иначе она повторялась бы при каждой загрузке."""
    try:
        note = look.restore(cid)
    except PowerRestorePending:
        raise  # журнал не должен сообщать «отменено» до подтверждения возврата питания
    except (TropoError, OSError, Refused, KeyError, subprocess.SubprocessError):
        return ". Тему и обои вернуть не вышло, поправь их сам в настройках"
    return note if isinstance(note, str) else ""


def _pair(row: journal.Row) -> tuple[int, int]:
    return row["pre"], row["post"] or snap.following(row["pre"])


def _not_entangled(row: journal.Row) -> None:
    """После этого изменения те же настройки правило другое. Вернуть старый файл значит молча стереть и его работу."""
    if not (later := journal.done_after(row["id"])):
        return
    mine = snap.settings_changed(*_pair(row))
    for other in later:
        if both := mine & snap.settings_changed(*_pair(other)):
            raise TropoError(f"После изменения {row['id']} файл {min(both)} правило ещё и изменение {other['id']}. "
                             f"Отмени сначала его: sudo tropo undo {other['id']}. "
                             f"Или всё сразу: sudo tropo undo --to {row['id'] - 1}")


@alone()
def back_to(cid: int) -> list[str]:
    """Вернуться к шагу cid: отменить всё, что сделано после него, от последнего к первому. 0: к самому началу."""
    if cid:
        journal.get(cid)
    return [undo(r["id"]) for r in journal.done_after(cid)]


def offer(steps: list[Step], goal: str, why: str, by: str) -> int:
    """Записать предложение: сам агент так делать не вправе."""
    return journal.add(by, goal, why, _check(steps), None, "offered")


@alone()
def decline(cid: int) -> None:
    if journal.get(cid)["status"] != "offered":
        raise TropoError("Предложение уже не ждёт ответа.")
    journal.finish(cid, "declined")


@alone()
def accept(cid: int) -> Outcome:
    """Человек согласился с предложением."""
    row = journal.get(cid)
    if row["status"] != "offered":
        raise TropoError(f"Изменение {cid} уже не ждёт ответа: {journal.STATUS[row['status']]}.")
    try:
        author = row["by"] + "/yes" if row["by"].startswith("crew/") else "человек"
        done = apply([(n, a) for n, a in json.loads(row["steps"])], row["goal"], row["why"], author)
    except Refused as e:
        raise TropoError(f"Предложение {cid} устарело: {e}") from e
    journal.finish(cid, "accepted", note=f"выполнено как изменение {done.id}")
    return done


@alone()
def recover(cid: int) -> bool:
    """True, если повторять нечего: изменение выполнено или его отменил человек. Повтор разрешён только после возврата."""
    _not_in_snapshot()
    row = journal.get(cid)
    if row["status"] in ("done", "undone"):
        return True
    if row["status"] == "reverted":
        return False
    if row["status"] != "started" or row["pre"] is None:
        raise TropoError(f"Нельзя повторить изменение {cid}.")
    if not row["post"] and journal.done_after(cid):
        raise TropoError(f"После сбоя изменения {cid} систему уже меняли. Нужна проверка человека.")
    try:
        post = row["post"] or snap.post(row["pre"], f"interrupted {cid}")
    except TropoError:
        if not any(n == "update_system" for n, _ in json.loads(row["steps"])):
            raise
        post = 0  # Даже если место кончилось, нужно вернуть базу вместе с пакетами.
    journal.finish(cid, "started", post)
    _revert_once(cid, row["pre"], post, json.loads(row["units"]), power=_power_snapshot(cid, json.loads(row["steps"])))
    snap.forget_way()
    note = _look_back(cid)
    journal.finish(cid, "reverted", post, CUT + note if _power_snapshot(cid, json.loads(row["steps"])) else CUT)
    return False


@alone()
def recover_boot() -> None:
    """При загрузке вернуть любое изменение, которое оборвало питание, и доделать прерванную отмену.
    Работу Codex не трогаем: её смотрит человек.

    Только при загрузке: позже в промежуток между снимками попало бы и то, что человек сделал сам.
    """
    for row in journal.recent(1, "started"):
        steps = [n for n, _ in json.loads(row["steps"])]
        if row["pre"] is not None and "codex" not in steps and not journal.done_after(row["id"]):
            upgrade.idle(clean=True)
            recover(row["id"])
    mark = upgrade.mark("unfinished")
    undoing = mark.read_text().strip() if mark.exists() else ""
    if undoing.isdigit() and journal.get(int(undoing))["status"] in ("done", "started"):
        undo(int(undoing))
    mark.unlink(missing_ok=True)


@alone()
def come_back(num: int) -> None:
    """Питание пропало посреди обновления, и меню загрузки само привело нас в снимок до него. Ставим его на место системы.

    Оборвалась отмена: возвращаемся к тому, что было до неё, метка остаётся, и после перезагрузки отмена пройдёт заново.
    """
    mark = upgrade.mark("unfinished")
    row = next((r for r in journal.recent(1, "started") if r["pre"] == num and not journal.done_after(r["id"])), None)
    if row or (mark.exists() and mark.read_text().strip().isdigit()):
        snap.rollback(num)
        if row:
            if _power_snapshot(row["id"], json.loads(row["steps"])):
                look.power_remember_system_revert(row["id"])
            else:
                journal.finish(row["id"], "reverted", note=CUT)
                mark.unlink(missing_ok=True)
    elif not snap.forget_way_outside():
        raise TropoError("Не смог убрать лишний пункт из меню загрузки. Выбери в меню первый.")
    os.sync()


@alone()
def recover_self() -> bool:
    """После обрыва вернуть Arch или Тропо до любых следующих изменений."""
    for row in journal.recent(1, "started"):
        steps = json.loads(row["steps"])
        if any(n == "update_system" for n, _ in steps):
            upgrade.idle(clean=True)
            recover(row["id"])
            return True
        if steps == [["update_self", {}]]:
            recover(row["id"])
            return True
    return False
