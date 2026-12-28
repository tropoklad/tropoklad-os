"""Ежедневный обход: найти поломки, починить, поставить одно улучшение, написать отчёт."""

from __future__ import annotations

import json
import re
import time

from . import agent, engine, games, health, journal, known, pantry, selfupdate, session, tweaks, upgrade
from .actions import ALL, Refused, proven
from .base import STATE, TropoError, load_config, sh, write_atomic
from .known import Problem

REPORT = STATE / "report.json"
AUTHOR = "агент"


def _about(unit: str) -> str:
    """Задание для нейросети. Всё, что можно узнать кодом, узнаём заранее: маленькой модели так легче."""
    log = ALL["unit_log"].run({"unit": unit}).out
    files = sorted(set(re.findall(r"/etc/[\w./@-]+\w", log)))
    hints = []
    for f in files:
        try:
            ALL["restore_file"].check({"path": f})
        except (Refused, OSError, ValueError):
            continue
        hints.append(f"The config file {f} is mentioned in the log and an earlier version of it exists in a snapshot, "
                     f"so restore_file(path={f}, unit={unit}) is possible.")
    return "\n".join([f"Service {unit} has failed. Fix the cause and make it run again.", *hints, "Its log:", log])


def _still_down(unit: str) -> str:
    if sh("systemctl", "is-active", unit).ok or unit not in health.failed_units():
        return ""
    return f"{unit} is still not running. If its config is fixed already, use restart_unit(unit={unit})."


def diagnose() -> list[Problem]:
    """Факты о системе. Нейросеть тут не нужна и ничего не придумывает."""
    return sorted(filter(known.worth_saying, known.scan()), key=lambda p: (p.requested_only, not p.steps))


def updates() -> int:
    r = sh("checkupdates", "--nocolor", timeout=180)
    return len(r.out.splitlines()) if r.code == 0 else 0


def _fix(p: Problem, auto: bool, screen: agent.Screen) -> str:
    if p.requested_only:
        return "оставил как есть, включу только по просьбе"
    if p.steps:
        return agent.repair(p, p.text, screen, AUTHOR, auto).summary.removeprefix(p.text + ". ")
    if not p.unit:
        return "не нашёл старых пакетов для очистки"
    r = agent.run(_about(p.unit), screen, AUTHOR, look_only=not auto, left=lambda: _still_down(p.unit), unit=p.unit)
    if not auto:
        return f"{r.summary}{f' Могу починить: sudo tropo yes {r.offers[0]}' if r.offers else ''}"
    did = "; ".join(f"{text} (изменение {n})" for text, n in zip(r.did, r.changes, strict=True))
    if r.changes and not all(proven(json.loads(journal.get(cid)["steps"])) is True for cid in r.changes):
        return f"не смог подтвердить результат: {did}."
    if r.later:
        return f"записал: {did}. {session.WHEN}"
    if r.solved:                               # рассказываем о сделанном сами, без фантазий нейросети
        return f"починил: {did}." if did else "уже работает."
    return f"пока не починил{', хотя попробовал ' + did if did else ''}. Нейросеть думает так: {r.summary}"


def _improve(auto: bool) -> str:
    todo = tweaks.pending()
    if not todo:
        return ""
    t = todo[0]
    if not auto:
        return f"Могу добавить: {t.title}. {t.why} Поставить: sudo tropo tweaks {t.name}"
    done = tweaks.apply(t, AUTHOR)
    if done.ok:
        when = f" {session.WHEN}" if done.later else ""
        return f"Добавил: {t.title}. {t.why}{when} Не понравится: sudo tropo undo {done.id}"
    return f"Пробовал добавить «{t.title}», не прижилось, вернул как было."


def fix(screen: agent.Screen) -> list[str]:
    """Починить сейчас, по просьбе человека: без улучшений и обновлений."""
    lines = []
    for p in diagnose()[:5]:
        screen.say(p.text)
        try:
            r = None
            if p.unit and not p.steps:
                r = agent.strong(f"Починить службу {p.unit}", screen, "Codex", p.unit, lambda u=p.unit: _still_down(u))
            answer = r.summary if r else _fix(p, True, screen)
        except (TropoError, ValueError, OSError, Refused) as e:
            answer = f"не починил: {e}. {known.NEED_KEY}"
        lines.append(f"{p.text[0].upper()}{p.text[1:]}: {answer}")
    return lines or ["Всё в порядке, чинить нечего."]


def run(screen: agent.Screen) -> dict:
    """Один обход. Возвращает отчёт и кладёт его туда, откуда его покажет tropo status."""
    conf = load_config()["agent"]
    if conf["mode"] == "off":
        return {}
    auto = conf["mode"] == "auto"
    lines: list[str] = []
    if engine.recover_self():
        lines.append("После прерванного обновления вернул прежние файлы и базу пакетов.")
    upgrade.review()
    problems = diagnose()
    for p in problems[:5]:
        screen.say(p.text)
        try:
            answer = _fix(p, auto, screen)
        except (TropoError, ValueError, OSError, Refused) as e:
            answer = f"не починил: {e}. {known.NEED_KEY}"
        lines.append(f"{p.text[0].upper()}{p.text[1:]}: {answer}")
    if len(problems) > 5:
        lines.append(f"Ещё поломок: {len(problems) - 5}. Возьмусь завтра.")
    # Улучшаем только здоровую систему: иначе не понять, что её сломало.
    if conf["improve"] and not health.failed_units():
        try:
            if said := _improve(auto):
                lines.append(said)
        except (TropoError, ValueError) as e:
            lines.append(f"Улучшение не поставил: {e}")
    n = updates()
    if n and auto and conf["update"]:
        notices = ""
        try:
            plan, _, _ = games.prepare()
            notices = upgrade.advisories(plan.since)
            if upgrade.news(plan.since):
                lines.append("Arch просит ручного вмешательства. Проверь новости через tropo update.")
            else:
                done = engine.apply([("update_system", {})], "обновление", "ежедневное обновление", AUTHOR, plan=plan)
                lines.append(f"Обновил пакеты: {plan.count}. {done.text}".strip() if done.ok else
                             "Обновление не прижилось. " + " ".join(done.text.splitlines()[:2]))
        except (TropoError, ValueError, OSError, Refused) as error:
            lines.append(f"Обновление отложено. {error}")
        if notices:
            lines.append(notices)
    elif n:
        lines.append(f"Обновлений: {n}. Поставить: tropo update")
        if notices := upgrade.advisories(upgrade.last_update()):
            lines.append(notices)
    check = selfupdate.update()
    if not check.ok:
        lines.append(check.out)
    elif check.out:
        lines.append(f"Вышла новая версия Тропо {check.out}. Обновить вместе с Arch: tropo update")
    waiting = [r["id"] for r in journal.recent(50, "offered")]
    lines = lines or ["Всё в порядке, чинить нечего."]
    # Отчёт попадает в системный журнал. Предложения показываем только человеку в status.
    pantry.daily_check()
    if said := pantry.warning(offers=False):
        lines.append(said)
    report = {"at": time.time(), "problems": len(problems), "lines": lines, "waiting": waiting}
    write_atomic(REPORT, json.dumps(report, ensure_ascii=False, indent=1) + "\n")
    return report


def last() -> dict | None:
    try:
        return json.loads(REPORT.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return None
