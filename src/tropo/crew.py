"""Бригадир. План закрыт, в общую сводку попадают только проверенные действия."""

import fcntl
import json
import os
import re
import secrets
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path

from . import agent, engine, health, journal, known, model, pantry, post, session
from .actions import Refused, describe, proven, service, service_names, stays, steam_plan, steam_result, without_names
from .base import LIB, TropoError, load_config, sh, wake_crew

ALLOWED = {
    "fixer": frozenset(("failed_units", "unit_log", "read_config", "disk_usage", "network", "find_package",
                        "restart_unit", "restore_file", "reinstall_package", "clean_package_cache",
                        "network_by_itself", "sound_on", "enable_unit", "disable_unit", "write_config")),
    "installer": frozenset(("find_package", "disk_usage", "install_package", "reinstall_package")),
}
SCHEMA = {
    "type": "object", "required": ["tasks"],
    "properties": {"tasks": {"type": "array", "minItems": 1, "maxItems": 5, "items": {
        "type": "object", "required": ["role", "goal"],
        "properties": {"role": {"type": "string", "enum": list(ALLOWED)},
                       "goal": {"type": "string", "minLength": 1}},
    }}},
}


_INSTALL = re.compile(r"(?i:поставь|установи|установить|поставить|install) (?:пакет )?([a-z0-9][a-z0-9@._+-]{0,80})")
_SERVICE = re.compile(r"(?i:почини|не запускается|не работает) (?:служб[уа] )?([A-Za-z0-9][A-Za-z0-9@_.-]*\.service)")
_REPAIR = re.compile(
    r"(?:почини (?:звук|сеть|интернет|печать)|(?:нет|пропал) (?:звук|интернет)а?(?: после включения)?|"
    r"(?:кончилось|закончилось|мало|нет) мест[оа](?: на диске)?)", re.I)


# Просят не только сделать, но и рассказать: тогда слова агента человеку тоже нужны.
_ASKS = re.compile(r"\?|\b(?:как|покажи|расскажи|объясни|подскажи|почему|зачем|что такое)\b", re.I)


def split(text: str) -> list[dict]:
    goal = text.strip().rstrip("!")
    if _INSTALL.fullmatch(goal):
        return [{"role": "installer", "goal": post._clean(text.strip())}]
    if _SERVICE.fullmatch(goal) or _REPAIR.fullmatch(goal):
        return [{"role": "fixer", "goal": post._clean(text.strip())}]
    talk = [{"role": "system", "content": "Hand the request over as tasks with role and goal. Installer installs "
             "software, fixer does everything else. Usually it is ONE task: symptoms, checks and causes of one trouble "
             "belong together. Make a second task only when the person asks for a separate, unrelated thing. "
             "Keep the person's words in goal, add nothing. Return JSON with tasks."},
            {"role": "user", "content": text}]
    try:
        parts = model.ask_json(talk, SCHEMA, tries=1)["tasks"]
        if isinstance(parts, list) and 1 <= len(parts) <= 5 and all(
            isinstance(p, dict) and p["role"] in ALLOWED and isinstance(p["goal"], str) and p["goal"].strip()
            for p in parts
        ):
            return [{"role": p["role"], "goal": post._clean(p["goal"].strip())} for p in parts]
    except (model.InvalidAnswer, KeyError, TypeError, ValueError):
        pass
    return [{"role": "fixer", "goal": text}]


def _owner():
    return int(os.environ.get("PKEXEC_UID", os.environ.get("SUDO_UID", os.getuid())))


def more(task):
    with post._queue() as root:
        account = post.budget(task)
        if not account or account["owner"] != _owner() or not account["paused"]:
            raise TropoError("Нет такого поручения на паузе.")
        if not account.pop("stuck", False):
            account["limit"] = account["used"] + account["amount"]
        account.update(paused=False, crashes=0)
        post._write(root / f"budget-{task}.json", account)
        _crash(task).unlink(missing_ok=True)
        post._summary()
        post._private(root / "wake")
    wake_crew(root / "wake")
    share(task)


def wake():
    with post._queue() as root:
        post._private(root / "wake")
    wake_crew(root / "wake")


def submit(text: str, *, night: bool = False) -> int:
    if not text.strip():
        raise TropoError("Напиши просьбу.")
    amount = load_config()["agent"].get("crew_tokens", 100_000)
    account = dict(owner=_owner(), amount=amount, used=0, limit=amount, paused=False)
    if night:
        account.update(night=True, submitted=time.time())
    task = post.send("foreman", "foreman", "Бригада", text, budget=account)
    if night:
        _timer("start")
    else:
        wake()
    share(task)
    return task


def _plan(task):
    return post._read(post.STATE / "post" / f"plan-{task}.json", None)


def _author(number, role, mark):
    # Номера писем после отката системы повторяются, метка плана нет: чужие записи журнала в итог не попадут.
    return f"crew/{number}/{role}/{mark}"


# Только изменения, для которых engine.undo возвращает файлы и состояние служб.
REVERSIBLE = frozenset({"restart_unit", "restore_file", "install_package", "reinstall_package"})


def _enabled():
    conf = load_config()["agent"]
    return conf.get("night_enabled", True) and conf["mode"] != "off"


def _before_step():
    if post.night.get() and not _enabled():
        raise post.NightStopped


def _allowed(role, steps):
    return (role == "installer" and steam_plan(steps)) or all(n in ALLOWED[role] for n, _ in steps)


def _worker(letter, found, selected):
    _before_step()
    share(letter.task)                         # человек видит, кто взялся
    plan = _plan(letter.task)
    by = _author(letter.id, letter.recipient, plan["mark"])
    if any(row["status"] in ("offered", "accepted", "declined") for row in journal.by_author(by)):
        return
    mode = load_config()["agent"]["mode"]
    if mode == "off":
        raise post.Deferred
    if post.night.get() and mode == "auto" and not engine.snap.ready():
        mode = "ask"
    if selected and _allowed(letter.recipient, selected.steps):
        if not selected.steps:
            post._write(post.STATE / "post" / f"answer-{letter.id}.json", post._clean(selected.text))
            return
        if letter.recipient == "installer" or selected.confirm:
            mode = "ask"
        if post.night.get() and any(name not in REVERSIBLE for name, _ in selected.steps):
            mode = "ask"
        _before_step()
        report = agent.repair(selected, letter.text, agent.Screen(), by, auto=mode == "auto",
                              offer_without_snapshot=bool(post.night.get()))
        if not journal.by_author(by):
            post._write(post.STATE / "post" / f"failure-{letter.id}.json", post._clean(report.summary))
        return
    goal = letter.text.strip().rstrip("!")
    left = None
    if letter.recipient == "fixer" and (service := _SERVICE.fullmatch(goal)):
        def left():
            return "" if sh("systemctl", "is-active", "--quiet", service[1]).ok else f"{service[1]} is inactive."
    elif letter.recipient == "installer" and (package := _INSTALL.fullmatch(goal)):
        def left():
            return "" if sh("pacman", "-Q", package[1]).ok else f"{package[1]} is not installed."
    root = post.STATE / "post"
    path = root / f"resume-{letter.id}.json"
    checkpoint = post._read(path, {})
    try:
        report = agent.run(letter.text, agent.Screen(say=lambda _: None), by, look_only=mode != "auto",
                           left=left, allowed=ALLOWED[letter.recipient], checkpoint=checkpoint, findings=tuple(found),
                           automatic=REVERSIBLE if post.night.get() else None, before_step=_before_step)
        if report.answered:
            post._write(root / f"answer-{letter.id}.json", post._clean(report.summary))
        path.unlink(missing_ok=True)
    except post.Paused:
        post._write(path, checkpoint)
        raise
    except (model.InvalidAnswer, Refused):
        return
    except (TropoError, OSError) as error:     # ключ отдыхает: продолжим с того же места, а не с начала
        post._write(path, checkpoint)
        raise post.Deferred from error


def _result(task, plan, after):
    plan["false"] = []
    plan.pop("vulkan_unknown", None)
    lines, issues = [], []
    for i, part in enumerate(plan["tasks"], 1):
        role = part["role"]
        by = _author(task * 10 + i, role, plan["mark"])
        facts = []
        for row in journal.by_author(by) + journal.by_author(by + "/yes"):
            status, cid = row["status"], row["id"]
            if status == "refused":
                facts.append("отказано, действие запрещено")
            elif status in ("done", "offered"):
                steps = json.loads(row["steps"])
                if not steps or not _allowed(role, steps):
                    facts.append("не вышло подтвердить действие")
                    continue
                action = ", ".join(describe(n, a, tech=False) for n, a in steps)
                if status == "offered":
                    facts.append(f"ждёт решения: {action} (tropo yes {cid})")
                elif row["pre"] is not None and row["post"] is not None:
                    failed = [f"службу {known}" if (known := service(a["unit"])) else a["unit"]
                              for _, a in steps if a.get("unit") in after.failed]
                    later = session.waits(row)
                    true = None if later else proven(steps)       # журналу не верим: бывало «сделано», а программы нет
                    outcome = ("не вышло запустить " + ", ".join(failed) if failed else
                               f"записано, {session.LATER}" if later else
                               "по журналу сделано, а на деле нет" if true is False else
                               "сделано, проверил" if true else "выполнено")
                    if steam_plan(steps):
                        outcome = steam_result(true)
                        if true is None:
                            plan["vulkan_unknown"] = True
                    if failed or true is False:
                        issues.append(f"{outcome}: {action}")
                        plan["false"].append(cid)
                    facts.append(f"{outcome}: {action} (tropo undo {cid})")
            elif status in ("declined", "undone"):
                facts.append(journal.STATUS[status])
            elif status != "accepted":
                facts.append(f"не вышло, {journal.STATUS[status]}")
        number = task * 10 + i
        if post._regular(post._box(role) / "done" / f"{number}.limit.json"):
            facts.insert(0, post.LIMIT)
        if not facts and post._regular(post.STATE / "post" / f"answer-{number}.json"):
            facts.append("ответ в закрытой почте, изменений в журнале нет")
        lines.append(post.ROLES[role] + ": " + (", ".join(facts) or "не вышло подтвердить, изменений в журнале нет"))
    if after:
        bad = health.worse(health.restore(plan["before"]), after)
        lines.append("Стало хуже: " + ", ".join(bad) if bad else "Проверка системы не выявила ухудшений")
        if bad:
            issues.append(lines[-1])
    return post._clean(f"Задача {task}. " + ". ".join(lines) + "."), issues


def _publish(task, plan):
    after = health.probe() if plan["before"] else None
    with post._queue():
        was = plan.get("issues", []), plan.get("false", []), plan.get("vulkan_unknown")
        result, plan["issues"] = _result(task, plan, after)
        if was != (plan["issues"], plan["false"], plan.get("vulkan_unknown")):
            post._write(post.STATE / "post" / f"plan-{task}.json", plan)
        path = post.STATE / "crew-results.json"
        results = post._read(path, {})
        if results.get(str(task)) == result:
            return
        results[str(task)] = result
        post._write(path, results, mode=0o644)
    if not post.night.get():
        sh(str(LIB / "as-person"), str(LIB / "notify"), result, timeout=15)


def approved(cid):
    author = journal.get(cid)["by"]
    if author.startswith("crew/"):
        _, number, _, mark = author.removesuffix("/yes").split("/")
        task = int(number) // 10
        plan = _plan(task)
        if plan and plan["mark"] == mark:
            if plan.get("complete"):
                _publish(task, plan)
            share(task)


CRASHES = 3            # столько сбоев подряд, и поручение ждёт человека, а не пробует без конца


def _crash(task):
    return post.STATE / "post" / f"crash-{task}.json"


def _count(task, crashed: bool) -> bool:
    """Считаем сбои подряд. True: хватит пробовать."""
    with post._queue() as root:
        account = post.budget(task) or {}
        was = account.get("crashes", 0)
        if not account or not (was or crashed):
            return False
        account["crashes"] = was + 1 if crashed else 0
        stuck = account["crashes"] >= CRASHES
        if stuck:
            account.update(paused=True, stuck=True)
        post._write(root / f"budget-{task}.json", account)
        post._summary()
        return stuck


def _settle(task):
    """Остановились надолго: изменение, прерванное на середине, вернуть сейчас, а не когда человек ответит."""
    for role in ALLOWED:
        for path in post._files(post._box(role) / "work"):
            change = post._read(path, {}).get("change")
            if int(path.stem) // 10 == task and change:
                try:
                    engine.recover(change)
                except TropoError:             # уже сказано человеку: это и есть причина остановки
                    traceback.print_exc()


def _attempt(number) -> bool:
    """Сбой в одном поручении не останавливает остальные и виден человеку. False: стоит попробовать позже."""
    task = number // 10
    _crash(task).unlink(missing_ok=True)
    try:
        post.process_one("foreman", _foreman, number=number, reply=False)
    except (post.Paused, post.Deferred):
        _count(task, False)
        raise
    except Exception as error:
        traceback.print_exc()
        why = post._clean(str(error)) if isinstance(error, TropoError) else "Внутри Тропо случилась ошибка."
        stuck = _count(task, True)
        (post.STATE / "post" / f"notice-{task}.json").unlink(missing_ok=True)      # дело уже не в ключе
        post._write(_crash(task), f"{why} {'Больше не пробую.' if stuck else 'Попробую ещё раз сам.'} "
                    "Подробности: journalctl -u tropo-crew")
        if stuck:
            _settle(task)
            sh(str(LIB / "as-person"), str(LIB / "notify"), f"Поручение {task}. {post.STUCK}", timeout=15)
        return stuck
    return True


def _foreman(letter):
    share(letter.task)                         # прошлое «нужен ключ» больше не висит под работающим поручением
    path = post.STATE / "post" / f"plan-{letter.task}.json"
    plan = _plan(letter.task)
    found = []
    program = known.installation(letter.text) if plan is None or plan.get("program") else None
    if plan and plan.get("program") and not program:
        program = known.Problem("Каталог программ недоступен. Повтори просьбу позже.")
    selected = program
    if plan and plan.get("answer"):
        selected = known.Problem(plan["answer"])
    elif selected is None and (plan is None or plan.get("local")):
        selected, found = known.local(letter.text, crew=True)
    elif not selected:
        found = known.scan(letter.text)
    note = known.note(found, selected)
    notice = path.with_name(f"notice-{letter.task}.json")
    if plan is None:
        _before_step()
        try:
            role = "installer" if program else "fixer"
            tasks = [{"role": role, "goal": letter.text}] if selected else split(letter.text)
        except (TropoError, OSError) as error:
            post._write(notice, " ".join(filter(None, (known.absent(letter.text), known.NEED_KEY))) + note)
            raise post.Deferred from error
        read_only = selected and not selected.steps
        before = None if read_only else health.baseline(health.probe())
        plan = {"tasks": tasks, "before": before, "local": bool(selected), "mark": secrets.token_hex(4)}
        if program:
            plan["program"] = True
        if read_only:
            plan["answer"] = selected.text
        post._write(path, plan)
    plan["note"] = note
    plan["diagnosis"] = selected.text if selected and selected.steps else ""

    def worker(part_letter):
        _worker(part_letter, found, selected)

    pending = False
    for i, part in enumerate(plan["tasks"], 1):
        _before_step()
        role = part["role"]
        number = post.assign(letter.task, i, role, part["goal"])
        if number is not None:
            try:
                if not post.process_one(role, worker, number=number, reply=False):
                    pending = True
            except post.Deferred:
                pending = True
    if pending:
        post._write(notice, known.NEED_KEY + note)
        raise post.Deferred
    notice.unlink(missing_ok=True)
    plan["complete"] = True
    post._write(path, plan)
    _publish(letter.task, plan)


WINDOW = 4 * 3600
POWER = Path("/sys/class/power_supply")


def on_battery() -> bool:
    # У настольного компьютера источников питания в sysfs может не быть.
    mains = []
    battery = False
    try:
        for supply in POWER.glob("*"):
            if (supply / "scope").exists() and (supply / "scope").read_text().strip() == "Device":
                continue
            if (supply / "type").read_text().strip() == "Battery":
                if (supply / "present").exists() and (supply / "present").read_text().strip() == "0":
                    continue
                battery = True
                if (supply / "status").read_text().strip() == "Discharging":
                    return True
            elif (supply / "online").exists():
                mains.append((supply / "online").read_text().strip() == "1")
    except OSError:
        return True
    return battery and bool(mains) and not any(mains)


def night_start(now: float, clock: str) -> tuple[str, float]:
    """Первое вхождение местного часа. Пропущенные весной минуты сдвигаем до первой существующей."""
    hour, minute = map(int, clock.split(":"))
    local = datetime.fromtimestamp(now)
    for days in (0, 1):
        day = local.date() - timedelta(days=days)
        start = datetime(day.year, day.month, day.day, hour, minute)
        while datetime.fromtimestamp(start.timestamp()) != start:
            start += timedelta(minutes=1)
        if start.timestamp() <= now:
            return day.isoformat(), start.timestamp()
    raise TropoError("Не удалось определить ночной час.")


def _morning(root, now):
    for path in sorted(root.glob("night-????-??-??.json")):
        batch = post._read(path, {})
        if now < batch["end"]:
            continue
        results = list(batch["results"].values())
        if results:
            text = f"За ночь: сделано {results.count('готово')}, ждут тебя {results.count('ждёт тебя')}"
            if waiting := results.count("ждёт ночи"):
                text += f", отложено {waiting}"
            if failed := sum(r.startswith(("не вышло", "сбой")) for r in results):
                text += f", не вышло {failed}"
            if not sh(str(LIB / "as-person"), str(LIB / "notify"), "--night", text, timeout=15).ok:
                continue
        post._write(root / "last-night", max(path.stem[6:], post._read(root / "last-night", "")))
        path.unlink()


def _timer(verb):
    sh("systemctl", verb, "tropo-night.timer", timeout=10)


def _rest():
    """Ночных дел не осталось: таймер больше не будит. Замок не даёт потерять просьбу, пришедшую в этот миг."""
    with post._queue() as root:
        if not (root / "night-pending").exists() and not any(root.glob("night-????-??-??.json")):
            _timer("stop")


def _night(root, numbers, conf):
    now = time.time()
    _morning(root, now)
    if not conf.get("night_enabled", True):
        return
    day, start = night_start(now, conf.get("night_time", "04:00"))
    if now >= start + WINDOW or day <= post._read(root / "last-night", ""):
        return
    end = start + WINDOW

    def guard():
        _before_step()
        if time.time() >= end:
            raise post.NightLimit

    path = root / f"night-{day}.json"
    batch = post._read(path, dict(end=end, used=0, limit=conf.get("night_tokens", 300_000), results={}))
    for number in sorted(numbers):
        task = number // 10
        account = post.budget(task) or {}
        if not account.get("night") or account["paused"] or account["submitted"] > start:
            continue
        if str(task) in batch["results"]:
            continue
        if batch["used"] >= batch["limit"] or time.time() >= batch["end"] or on_battery() or not _enabled():
            break
        post._write(path, batch)
        token = post.night.set(day)
        checking = post.night_check.set(guard)
        try:
            _attempt(number)
        except post.NightStopped:
            break
        except post.NightLimit:
            batch = post._read(path, {})
            batch["results"][str(task)] = "ждёт ночи"
            post._write(path, batch)
            break
        except (post.Paused, post.Deferred):
            pass
        finally:
            post.night_check.reset(checking)
            post.night.reset(token)
            share(task)
        batch = post._read(path, {})
        row = recent(task, owner=account["owner"])[0]
        batch["results"][str(task)] = row["state"].split(" · ")[0]
        post._write(path, batch)


def run(*, night_only: bool = False) -> bool:
    """Снимаем сигнал до обхода. Новая почта во время обхода разбудит службу ещё раз. False: что-то отложено."""
    with post._queue() as root:
        if not night_only:
            (root / "wake" / "new").unlink(missing_ok=True)
        box = post._box("foreman")
        numbers = [int(p.stem) for folder in ("work", "in") for p in post._files(box / folder)
                   if int(p.stem) % 10 == 0]
    conf = load_config()["agent"]
    if conf["mode"] == "off":
        return True
    ready = True
    for number in numbers:
        account = post.budget(number // 10) or {}
        if night_only or account.get("night") or account.get("paused"):
            continue
        try:
            ready &= _attempt(number)
        except post.Paused:
            sh(str(LIB / "as-person"), str(LIB / "notify"),
               f"Поручение {number // 10}. {post.TIRED}", timeout=15)
        except post.Deferred:
            ready = False
        finally:
            share(number // 10)
    with (root / "night.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return ready
        _night(root, numbers, conf)
    _rest()
    return ready


def _details(task, folder, letter, account):
    plan = _plan(task) or {}
    lines, actions, remaining, roles, active = [], [], [], [], []
    refused = False                            # человек сам сказал «не надо» или отменил: это не поломка
    if plan.get("diagnosis"):
        lines.append(plan["diagnosis"])
    failed = bool(letter.get("note"))
    if failed:
        lines.append(post.LIMIT)
    for index, part in enumerate(plan.get("tasks", []), 1):
        number, role = task * 10 + index, part["role"]
        label = "чинит" if role == "fixer" else "ставит"
        roles.append(label)
        box = post._box(role)
        if post._regular(box / "work" / f"{number}.json"):
            active.append(label)
        limited = post._regular(box / "done" / f"{number}.limit.json")
        done = post._regular(box / "done" / f"{number}.json")
        if limited:
            lines.append(post.LIMIT)
            failed = True
        if not done:
            remaining.append(part["goal"])
            progress = post._read(post.STATE / "post" / f"resume-{number}.json", {})
            if progress.get("step"):
                lines.append(f"{post.ROLES[role]} выполнил шагов: {progress['step']}.")
        by = _author(number, role, plan["mark"])
        rows = journal.by_author(by) + journal.by_author(by + "/yes")
        answer = post._read(post.STATE / "post" / f"answer-{number}.json", "")
        failure = post._read(post.STATE / "post" / f"failure-{number}.json", "")
        if failure:
            lines.append(failure)
            failed = True
        elif answer and plan.get("program"):
            lines.append(answer)
        elif answer and (not rows or _ASKS.search(letter["text"])):
            lines.append(f"{answer} (со слов агента{'' if rows else ', изменений не было'})")
        elif done and not rows:
            lines.append("Не вышло подтвердить выполнение: " + part["goal"])
            failed = True
        for row in rows:
            status = row["status"]
            if status == "accepted":
                continue
            steps = json.loads(row["steps"])
            title = ", ".join(describe(n, a, tech=False) for n, a in steps)
            units = service_names(steps)
            tech = " · ".join(filter(None, [", ".join(units), stays(steps)]))
            if status == "offered":
                title += "".join("\n" + a["content"] for n, a in steps if n == "write_config")
            if status == "done" and session.waits(row):
                title += f" ({session.LATER})"
                lines.append(session.WHEN)
            if status in ("done", "offered"):
                if plan.get("diagnosis"):
                    lines[0] = without_names(lines[0], units)
                actions.append(dict(id=row["id"], title=title, tech=tech, offer=status == "offered",
                                    real=row["id"] not in plan.get("false", [])))
            else:
                lines.append(f"{journal.STATUS[status]} {title}".strip())
                failed |= status in ("refused", "reverted", "started")
                refused |= status in ("declined", "undone")
    paused = account["paused"]
    if paused and not lines and not actions:
        lines.append("План составлен." if plan else "Пока ничего не сделано.")
    if paused or (failed and remaining):
        lines.append("Осталось: " + "; ".join(remaining or [letter["text"]]))
    # Пока поручение в работе, вчерашняя просьба о ключе только путает.
    pending = "" if folder == "work" else post._read(post.STATE / "post" / f"notice-{task}.json", "")
    crashed = post._read(_crash(task), "")
    if account.get("stuck"):
        pending = crashed
    if paused or any(a["offer"] for a in actions):
        state = "ждёт тебя"
    elif folder == "done":
        cancelled = refused and not actions and not failed
        if plan.get("vulkan_unknown"):
            lines.append(steam_result(None) + ".")
        if plan.get("issues"):
            lines.extend(plan["issues"])
            failed = True
        state = "отменено тобой" if cancelled else "не вышло" if failed else "готово"
    elif folder == "work":
        state = "работает"
        if not roles:
            active.append("составляет план")
    elif crashed:
        state = "сбой, попробую ещё раз"
        pending = crashed
    elif account.get("night"):
        state = post.night_status(load_config()["agent"].get("night_enabled", True))
    else:
        state = "в очереди"
        services = pantry.summary()["services"]
        until = [s["until"] for s in services if s["state"] == pantry.REST and s["until"]]
        if until and not any(s["state"] == pantry.LIVE for s in services):
            state = "ждёт ключ до " + time.strftime("%d.%m %H:%M", time.localtime(min(until)))
        elif pending:
            state = "ждёт ключ"
    notice = pending or plan.get("note")
    if notice:
        lines.append(notice.strip())
    return dict(id=task, request=letter["text"], state=state, roles=", ".join(dict.fromkeys(active or roles)),
                details="\n".join(lines), actions=actions, paused=paused,
                question=post.STUCK if account.get("stuck") else post.TIRED if paused else "")


def share(task: int) -> None:
    """Последние поручения человека кладём в файл, который виден только ему: окну не нужен пароль, чтобы их показать."""
    account = post.budget(task)
    if account:
        owner = account["owner"]
        post._write(post._shelf(owner), recent(owner=owner), owner=owner)


mine = post.mine


def recent(number=None, owner=None):
    owner = _owner() if owner is None else owner
    with post._queue():
        letters = {}
        for folder in post.BOXES:
            for path in post._files(post._box("foreman") / folder):
                task, index = divmod(int(path.name.split(".")[0]), 10)
                if not index and number in (None, task):
                    letters[task] = (folder, path)
        result = []
        for task in sorted(letters, reverse=True):
            folder, path = letters[task]
            account = post.budget(task)
            if account and account["owner"] == owner:
                result.append(_details(task, folder, post._read(path, {}), account))
                if len(result) == 10:
                    break
        return result
