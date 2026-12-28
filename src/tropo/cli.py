"""Команда tropo."""

from __future__ import annotations

import argparse
import contextlib
import getpass
import json
import os
import pwd
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import __version__, base, journal
from .base import Refused, TropoError, lazy

# Лёгкие команды зовут окно и малыш по несколько раз в минуту, поэтому модуль читаем при первом обращении к нему.
(actions, agent, club, codex, crew, daily, engine, fetch, finds, games, gate, guess, hands, health, keys, known,
 model, movein, pantry, pc, pet, post, projects, report, selfupdate, session, snap, tweaks, upgrade, voice) = map(lazy, (
    "actions", "agent", "club", "codex", "crew", "daily", "engine", "fetch", "finds", "games", "gate", "guess",
    "hands", "health", "keys", "known", "model", "movein", "pantry", "pc", "pet", "post", "projects", "report",
    "selfupdate", "session", "snap", "tweaks", "upgrade", "voice"))

BOLD, DIM, GREEN, YELLOW, END = ("\033[1m", "\033[2m", "\033[92m", "\033[33m", "\033[0m") if sys.stdout.isatty() else ("",) * 5


def root() -> None:
    """Команды, которые меняют систему, перезапускаем через sudo."""
    if os.geteuid() != 0:
        os.execvp("sudo", ["sudo", "/usr/bin/tropo", *sys.argv[1:]])


def wish(a: argparse.Namespace, command: str, words: list[str]) -> str | None:
    """Просьба человека. Права получаем уже без её текста: sudo, pkexec и polkit пишут команду целиком в журнал,
    а журнал читает нейросеть. Поэтому текст едет личным файлом или входом."""
    if a.request_file:
        text = _letter(Path(a.request_file))
    elif words:
        text = " ".join(words)
    elif a.lines:
        text = _phrase(sys.stdin.readline())
    elif sys.stdin.isatty():
        text = input("Что сделать? ")
    else:
        text = ""
    if not text.strip():
        raise TropoError("Напиши просьбу.")
    if os.geteuid() == 0:
        return text
    if command == "do" and not a.lines and not a.request_file:
        problem, _ = known.local(text)
        if problem and not problem.steps:
            print(problem.text)
            return None
    fd, path = tempfile.mkstemp(prefix="tropo-", dir=os.environ.get("XDG_RUNTIME_DIR"))
    handlers = {}
    try:
        # Ctrl+C и закрытый терминал получит и sudo. Мы переживём его, чтобы стереть просьбу.
        for s in (signal.SIGINT, signal.SIGHUP):
            handlers[s] = signal.signal(s, lambda *_: None)
        with os.fdopen(fd, "w") as f:
            json.dump(text, f)
        flags = [f"--{x}" for x in ("lines", "night") if getattr(a, x, False)]
        code = subprocess.call(["sudo", "/usr/bin/tropo", command, *flags, "--request-file", path])
    finally:
        Path(path).unlink(missing_ok=True)
        for sig, handler in handlers.items():
            signal.signal(sig, handler)
    sys.exit(code if code >= 0 else 128 - code)


def _phrase(raw: str) -> str:
    try:
        text = json.loads(raw)
    except ValueError as error:
        raise TropoError("Не удалось прочитать просьбу.") from error
    if not isinstance(text, str):
        raise TropoError("Напиши просьбу.")
    return text


def _letter(path: Path) -> str:
    """Файл просьбы: только обычный и только того, кто получил права. Прочли и сразу стёрли."""
    owner = os.environ.get("PKEXEC_UID") or os.environ.get("SUDO_UID") or str(os.getuid())
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
            about = os.fstat(f.fileno())
            if not stat.S_ISREG(about.st_mode) or str(about.st_uid) != owner or about.st_size > 1 << 20:
                raise TropoError("Не удалось прочитать просьбу.")
            text = _phrase(f.read())
        path.unlink()
    except (OSError, UnicodeError) as error:
        raise TropoError("Не удалось прочитать просьбу.") from error
    return text


def yes(text: str) -> bool:
    print(text)
    return _agree("  Делаем?")


def _agree(question: str) -> bool:
    try:
        # Не «[д/Н]»: в латинской раскладке клавиша «Н» даёт y, и отказ стал бы согласием.
        return input(f"{question} y - да, Enter - нет: ").strip().lower() in ("д", "да", "y", "yes")
    except EOFError:
        return False


def day(at: float) -> str:
    return time.strftime("%d.%m %H:%M", time.localtime(at))


def history(row):
    steps = json.loads(row["steps"])
    units = actions.service_names(steps)
    note = "" if row["note"] == session.LATER and not session.waits(row) else row["note"]      # с тех пор перезагрузились
    return dict(said="; ".join(actions.describe(n, a, tech=False) for n, a in steps),
                tech=" · ".join(filter(None, [", ".join(units), actions.stays(steps)])),
                why=actions.without_names(row["why"], units), note=actions.without_names(note, units))


def state() -> dict:
    """То же, что видит человек в status и changes, для окна «Тропо»."""
    failed = health.failed_units()
    warning = upgrade.warning()
    config = base.load_config()
    conf = config["agent"]
    mine, best = model.selection(config["model"])
    stock = pantry.stock()
    live = pantry.live(stock)
    return {
        "failed": failed, "upgradeWarning": warning,
        "sick": ", ".join(f"служба {name}" if (name := actions.service(u)) else u.removesuffix(".service") for u in failed),
        "night_enabled": conf.get("night_enabled", True),
        "mode": conf["mode"], "night_time": conf.get("night_time", "04:00"), "model": mine,
        "loading": bool(model.loading()) and not live, "offer": "" if live else model.offer(best),
        "progress": model.progress(), "weak": model.only_talks(mine),
        "feed": bool(finds.addresses()), "clubFeed": bool(club.address()),
        "helpPattern": known.HELP.pattern, "guide": known.GUIDE,
        "codexHint": codex.guidance().replace(" в окне «Тропо», под «Настроить»", ""),      # это и есть окно «Тропо»
        "codex": "" if not codex.ready() else "terminal" if codex.needs_terminal() else "ready",
        "club": keys.connected(club.KEY), "keys": stock | {"gate": gate.status()}, "crew": crew.mine(),
        "steps": [{"id": r["id"], "at": r["at"], "by": post.who(r["by"]), "status": r["status"], **history(r),
                   "word": journal.STATUS[r["status"]]} for r in journal.recent(200)]}


def lines_screen(ask: bool) -> agent.Screen:
    """Разговор с окном: по строке JSON на событие, ответ приходит строкой на вход."""
    def tell(kind: str, text: str) -> None:
        print(json.dumps({kind: text.strip()}, ensure_ascii=False), flush=True)

    def answer(text: str) -> bool:
        tell("ask", text)
        return sys.stdin.readline().strip() == "да"

    return agent.Screen(lambda text: tell("say", text), answer if ask else None)


def cmd_status(a: argparse.Namespace) -> None:
    if getattr(a, "json", False):
        print(json.dumps(state(), ensure_ascii=False))
        return
    conf = base.load_config()
    mode = {"auto": "чинит сам", "ask": "только предлагает", "off": "выключен"}[conf["agent"]["mode"]]
    live = pantry.live()
    mine, best = (live, None) if live else model.selection(conf["model"])
    offer = "" if live else model.offer(best)
    print(f"{BOLD}Тропоклад OS{END}  агент {mode}, нейросеть {mine}"
          f"{' не скачана' if offer else f' ещё качается {model.progress()}'.rstrip() if not live and model.waiting() else ''}")
    if offer:
        print(f"Сама она не скачается, нужно {offer}. Скачать: sudo tropo model auto")
    print(codex.guidance())
    bad = health.failed_units()
    print(f"{YELLOW}Упали службы: {', '.join(bad)}{END}" if bad else f"{GREEN}Все службы работают{END}")
    for row in journal.recent(1, "started"):
        if not journal.done_after(row["id"]):
            back = (f"Ты в снимке. Вернуть систему: sudo tropo rollback {row['pre']}, потом перезагрузись" if snap.booted() else
                    f"Если Тропо сейчас занят, подожди. Вернуть как было: sudo tropo undo {row['id']}")
            print(f"{YELLOW}Не закончено ({row['id']}): {row['goal']}{END}. {back}")
    if warning := upgrade.warning():
        print(warning["text"], "Вернуть снимок: sudo tropo rollback", warning["snapshot"])
    if r := daily.last():
        print(f"\nОбход {day(r['at'])}:")
        for line in r["lines"]:
            print(f"  {line}")
    if warning := pantry.warning():
        headline, _, offers = warning.partition("\n")
        if not r or headline not in r["lines"]:
            print(f"\n{headline}")
        if offers:
            print(offers)
    waiting = journal.recent(10, "offered")
    if waiting:
        print("\nЖдут твоего решения:")
        for w in waiting:
            item = history(w)
            print(f"  {w['id']}. {item['said']}. {item['why']} {DIM}{item['tech']}{END}")
        print("  Согласиться: sudo tropo yes <номер>")
    n = len(finds.fresh(1, 1000))
    if n:
        print(f"\nНовых находок за сутки: {n}. Смотреть: tropo finds")


def cmd_brief(_: argparse.Namespace) -> None:
    """Одна строка при входе в терминал."""
    parts = []
    if warning := upgrade.warning():
        parts.append(warning["text"])
    for row in journal.recent(1):
        if row["status"] == "reverted" and row["note"] == engine.CUT and time.time() - row["at"] < 36 * 3600:
            parts.append(f"Прервалось, система осталась прежней: {row['goal']}")
    if (r := daily.last()) and time.time() - r["at"] < 36 * 3600:
        parts.append(r["lines"][0])
    if n := len(journal.recent(50, "offered")):
        parts.append(f"ждут решения: {n}")
    if n := len(finds.fresh(1, 1000)):
        parts.append(f"новых находок: {n}")
    if parts:
        parts[0] = parts[0].rstrip(".")
        print(f"{DIM}Тропо: {'; '.join(filter(None, [parts[0], ', '.join(parts[1:])]))}. Подробнее: tropo{END}")


def cmd_report(a: argparse.Namespace) -> None:
    """Отчёт о поломке без личного. Пароль нужен только за журнал служб, спрашиваем один раз."""
    if a.privileged:                                # это зовёт сам tropo report, с правами и без слов человека
        if os.geteuid() != 0:
            raise TropoError("Этот запуск делает сам Тропо: tropo report «что случилось»")
        print(json.dumps(report.private(json.loads(sys.stdin.read(4 * report.LIMIT))), ensure_ascii=False))
        return
    if a.lines:                                     # окно: слова едут личным файлом, как просьба
        try:
            words = json.loads(sys.stdin.readline())
        except ValueError:
            words = ""
        words = words if isinstance(words, str) else ""
    elif a.words or not sys.stdin.isatty():
        words = " ".join(a.words)
    else:
        words = input("Что случилось? Enter — без слов: ")
    screen = lines_screen(True) if a.lines else agent.Screen()
    screen.say(report.COLLECTING)
    parts = report.gather(words)
    checked = report.private(parts) if os.geteuid() == 0 else report.password(screen.say, not sys.stdin.isatty(), parts)
    text, hidden = report.build(parts, checked)
    if a.lines:
        screen.say(f"Отчёт собран, скрыто мест: {hidden}. Прочти его целиком, прежде чем сохранять.")
        keep = screen.ask(text)                    # окно показывает отчёт целиком, кнопки «Сохранить» и «Не надо»
    else:
        print(f"{text}\n\nСкрыто мест: {hidden}.")
        keep = a.yes or _agree("Сохранить отчёт в домашней папке?")
    if not keep:
        hint = "" if a.lines or a.yes or sys.stdin.isatty() else " Без вопроса: tropo report --yes «что случилось»."
        message = "Отчёт не сохранил." + hint
    else:
        try:
            path = report.save(text, report.home(), report.owner())
        except OSError as error:
            message = f"Не смог сохранить отчёт: {error.strerror or error}. Отчёт выше, скопируй его оттуда."
            if not a.lines:
                raise TropoError(message) from error
        else:
            if a.lines:
                print(json.dumps({"report": str(path)}, ensure_ascii=False), flush=True)
            message = f"Отчёт сохранён: {path}"
    print(json.dumps({"end": message}, ensure_ascii=False) if a.lines else message)


def _progress(screen: agent.Screen, lines: bool):
    """Куда писать ход закачки. В терминале он меняется на месте, как у установщика."""
    if lines or not sys.stdout.isatty():
        return screen.say
    return lambda text: print(f"{fetch.CLEAR}{text}", end="" if text.startswith("Скачано ") else "\n", flush=True)


def cmd_do(a: argparse.Namespace) -> None:
    if a.preview:
        goal = _phrase(sys.stdin.readline())
        problem = known.local(goal)[0] if goal.strip() and not known.undoing(goal) else None
        if not problem:
            reply = {"unknown": True}
        elif not problem.steps:
            reply = {"end": problem.text}
        else:
            question, digest = agent.proposal(problem, goal)
            reply = {"ask": question, "digest": digest}
        print(json.dumps(reply, ensure_ascii=False))
        return
    if a.approved and (not a.lines or os.geteuid() != 0):
        raise TropoError("Подтверждение принимает только окно после ввода пароля.")
    goal = wish(a, "do", a.goal)
    if goal is None:
        return
    screen = lines_screen(True) if a.lines else agent.Screen(ask=yes)
    token = upgrade.progress.set(_progress(screen, a.lines))
    try:
        r = agent.request(goal, screen, approved=a.approved)
    finally:
        upgrade.progress.reset(token)
    if a.lines:
        print(json.dumps({"end": r.summary}, ensure_ascii=False))
        return
    print(f"\n{BOLD}{r.summary}{END}")
    if r.changes:
        print(f"Отменить: sudo tropo undo {r.changes[-1]}")


def cmd_fix(a: argparse.Namespace) -> None:
    root()
    done = "\n".join(daily.fix(lines_screen(False) if a.lines else agent.Screen()))
    print(json.dumps({"end": done}, ensure_ascii=False) if a.lines else done)


def cmd_ask(a: argparse.Namespace) -> None:
    goal = " ".join(a.goal)
    problem, _ = known.local(goal)
    if problem:
        answer = problem.text
        if problem.steps:
            answer += f". Можно {problem.describe()}."
    else:
        answer = agent.run(goal, agent.Screen(), "человек", look_only=True).summary
    print(f"\n{BOLD}{answer}{END}")


def cmd_chat(a: argparse.Namespace) -> None:
    root()
    screen = agent.Screen(ask=yes)
    print(f"{BOLD}Тропо слушает.{END} Пиши задачу словами. Перед каждым изменением спрошу. Выход: Ctrl+D")
    while True:
        signal.signal(signal.SIGINT, signal.default_int_handler)       # на время работы Codex он выключен
        try:
            goal = input(f"\n{GREEN}>{END} ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if goal:
            try:
                print(f"\n{BOLD}{agent.request(goal, screen).summary}{END}")
            except TropoError as e:
                print(e)


def _crew_reply(a, message):
    if getattr(a, "lines", False):
        print(json.dumps({"crew": crew.recent(), "end": message}, ensure_ascii=False))
    else:
        print(message)


def cmd_crew(a: argparse.Namespace) -> None:
    if a.night and a.request in (["off"], ["on"]):
        root()
        enabled = a.request == ["on"]
        base.set_option("agent", "night_enabled", enabled)
        _crew_reply(a, "Ночная очередь включена." if enabled else "Ночная очередь выключена.")
        return
    text = wish(a, "crew", [] if a.lines else a.request)
    if answer := known.help_text(text):
        _crew_reply(a, answer)
        return
    task = crew.submit(text, night=a.night)
    _crew_reply(a, "В очереди." if a.lines else f"Задача {task}. Итог в sudo tropo post {task}.")


def cmd_post(a):
    if a.id is None and not a.lines:
        print(post.status())
        return
    root()
    rows = crew.recent(a.id)
    if a.lines:
        print(json.dumps({"crew": rows}, ensure_ascii=False))
        return
    if not rows:
        raise TropoError("Нет такого поручения.")
    row = rows[0]
    print(row["request"], row["state"], row["roles"], row["details"], sep="\n")
    for action in row["actions"]:
        cid = action["id"]
        command = f"yes {cid} или sudo tropo no {cid}" if action["offer"] else f"undo {cid}"
        print(f"{action['title']} (sudo tropo {command})")
        if action["tech"]:
            print(f"  {DIM}{action['tech']}{END}")
    if row["paused"]:
        print(f"{row['question']} sudo tropo crew-more {a.id}")


def cmd_more(a):
    root()
    crew.more(a.id)
    _crew_reply(a, "Продолжаю.")


def cmd_no(a):
    root()
    engine.decline(a.id)
    crew.approved(a.id)
    _crew_reply(a, "Предложение отклонено.")


def cmd_night_time(a: argparse.Namespace) -> None:
    root()
    base.set_option("agent", "night_time", base.night_time(a.clock))
    _crew_reply(a, f"Ночная очередь начнётся в {a.clock}.")


def cmd_crew_run(a: argparse.Namespace) -> None:
    root()
    if not crew.run(night_only=a.night_only):
        raise SystemExit(75)          # служба повторит сама


def cmd_update(a: argparse.Namespace) -> None:
    root()
    lines = getattr(a, "lines", False)
    screen = lines_screen(True) if lines else agent.Screen(ask=yes)
    token = upgrade.progress.set(_progress(screen, lines))
    try:
        screen.say("Проверяю обновления Arch…")
        plan, _, _ = games.prepare()
        notice = "\n".join(filter(None, (upgrade.news(plan.since), upgrade.advisories(plan.since))))
        question = "Обновить Arch, а затем Тропо, если есть новая версия?"
        if not plan.count and not (own := selfupdate.update()).out:
            message = "Всё свежее, обновлять нечего."
        elif not plan.count and not own.ok:
            message = f"Arch свежий. {own.out}"
        elif not screen.ask("\n".join(filter(None, [plan.describe(), notice, question]))):
            message = "Ничего не менял."
        else:
            if lines:
                print(json.dumps({"confirmed": True}), flush=True)
            message = _update(plan, screen)
    except (TropoError, OSError, ValueError, engine.Refused) as error:
        if not lines:
            raise TropoError(str(error)) from error
        print(json.dumps({"end": str(error)}), flush=True)
        raise SystemExit(1) from error
    finally:
        upgrade.progress.reset(token)
    if lines:
        print(json.dumps({"end": message}))
    else:
        for line in message.splitlines():
            print(line)


def _update(plan, screen):
    result = []
    if plan.count:
        arch = engine.apply([("update_system", {})], "обновление Arch", "по просьбе", "человек", plan=plan)
        if not arch.ok:
            raise TropoError(arch.text)
        result = [f"Arch обновлён. Отменить: sudo tropo undo {arch.id}", arch.text]
    screen.say("Проверяю версию Тропо…")
    check = selfupdate.update()
    if not check.ok:
        result.append(check.out)
    elif check.out:
        done = engine.apply([("update_self", {})], "обновление Тропо", "по просьбе", "человек")
        if not done.ok:
            raise TropoError("\n".join([*result, done.text]))
        result.append(f"{done.text} Отменить: sudo tropo undo {done.id}")
    return "\n".join(filter(None, result))


def cmd_daily(_: argparse.Namespace) -> None:
    root()
    r = daily.run(agent.Screen())
    print("\n".join(r["lines"]) if r else "Агент выключен. Включить: sudo tropo mode auto")


def cmd_changes(a: argparse.Namespace) -> None:
    rows = journal.recent(a.n)
    if not rows:
        print("Агент ещё ничего не менял.")
    for r in rows:
        item = history(r)
        print(f"{r['id']:>4}  {day(r['at'])}  {journal.STATUS[r['status']]:<12} {item['said']}")
        if more := " · ".join(filter(None, (item["why"], item["note"], item["tech"]))):
            print(f"      {DIM}{more}{END}")


def cmd_undo(a: argparse.Namespace) -> None:
    root()
    if a.to is None:
        text = engine.undo(a.id)
        if a.id is not None:
            crew.approved(a.id)
        _crew_reply(a, f"Отменил: {text}.")
        return
    back = engine.back_to(a.to)
    print("\n".join(f"Отменил: {text}." for text in back) or "После этого шага ничего не менялось.")


def cmd_yes(a: argparse.Namespace) -> None:
    root()
    proposed = json.loads(journal.get(a.id)["steps"])
    preview = [actions.visible(f"{a['path']}\n\n{a['content']}") for n, a in proposed if n == "write_config"]
    if any(n == "update_system" for n, _ in proposed):
        try:
            plan, _, _ = games.prepare(actions.steam_plan(proposed))
        except (OSError, ValueError) as error:
            raise TropoError(str(error)) from error
        if plan is None:
            raise TropoError("Steam уже установлен.")
        preview.append(f"{plan.describe()}\n{upgrade.news(plan.since)}")
    if preview:
        screen = lines_screen(True) if a.lines else agent.Screen(ask=yes)
        if not screen.ask("\n".join([*preview, f"Выполнить предложение {a.id}?"])):
            return _crew_reply(a, "Ничего не менял.")
    done = engine.accept(a.id)
    crew.approved(a.id)
    if not done.ok:
        return _crew_reply(a, f"Не вышло: {done.text}")
    steps = json.loads(journal.get(done.id)["steps"])
    verified = actions.proven(steps)
    said = {True: "Сделал, проверил.", False: "По журналу сделано, а на деле нет.", None: "Сделал."}[
        verified]
    if done.later:
        said = f"Записал. {session.WHEN}"
    if actions.steam_plan(steps):
        said = actions.steam_result(verified) + "."
    if any(n == "update_system" for n, _ in steps):
        said += "\n" + done.text
    _crew_reply(a, said if a.lines else f"{said} Отменить: sudo tropo undo {done.id}")


def about(num: str, text: str, snapshots: dict | None = None) -> str:
    """Подпись снимка по-русски. В самом снимке она латиницей, иначе её не прочтёт меню загрузки."""
    if snapshots is None:
        snapshots = journal.snapshots()
    if found := snapshots.get(int(num)):
        when, row = found
        return f"{when} {row['id']}: {'; '.join(actions.describe(n, a) for n, a in json.loads(row['steps']))}"
    if text.startswith("before undo "):
        return f"перед отменой изменения {text.split()[-1]}"
    return {"clean install": "чистая установка"}.get(text, text)


def cmd_snapshots(_: argparse.Namespace) -> None:
    root()
    rows = snap.listing()
    snapshots = journal.snapshots() if rows else {}
    for s in rows:
        # Snapper создаёт снимок раньше, чем движок успевает записать его номер.
        if (int(s["num"]) not in snapshots and s.get("type") != "single"
                and s["text"].startswith(("before ", "after ", "interrupted "))):
            snapshots = journal.snapshots()
        print(f"{s['num']:>4}  {s['date'][:16]}  {about(s['num'], s['text'], snapshots)}")


def cmd_rollback(a: argparse.Namespace) -> None:
    root()
    num = a.snapshot
    if num is None:
        num = journal.get()["pre"]
    text = next((about(s["num"], s["text"]) for s in snap.listing() if s["num"] == str(num)), "")
    ask = lines_screen(True).ask if getattr(a, "lines", False) else yes
    if not a.yes and not ask(f"Верну всю систему к снимку {num}{f' ({text})' if text else ''}.\n"
                             "Домашние папки, нейросети и журналы останутся. Нужна перезагрузка."):
        return
    with engine.alone():
        old = snap.rollback(num)
        journal.rolled_back(num)
    print(f"Готово. Перезагрузись: sudo reboot\nНынешняя система сохранена как {old}.")


def cmd_tweaks(a: argparse.Namespace) -> None:
    if a.name:
        root()
        t = tweaks.find(a.name)
        done = tweaks.apply(t, "человек")
        when = f" {session.WHEN}" if done.later else ""
        print(f"Поставил: {t.title}.{when} Отменить: sudo tropo undo {done.id}" if done.ok else f"Не вышло: {done.text}")
        return
    known = journal.tweak_status()
    for t in tweaks.load():
        mark = "стоит" if t.present() else {"undone": "отказался", "failed": "не прижилась"}.get(known.get(t.name, ""), "")
        print(f"{BOLD}{t.name:<14}{END} {t.title}{f'  [{mark}]' if mark else ''}\n{'':<15}{DIM}{t.why}{END}")


def cmd_get(a: argparse.Namespace) -> None:
    if not a.name:
        for p in projects.load():
            print(f"{BOLD}{p.name:<24}{END} {p.title}{'  [скачан]' if p.path.is_dir() else ''}\n{'':<25}{DIM}{p.why}{END}")
        print("\nПоставить: tropo get <имя>")
        return
    p = projects.find(a.name)
    lines = "\n".join(f"    {c[2] if c[0] == 'bash' else ' '.join(c)}" for c in projects.plan(p))
    if a.yes or yes(f"{p.title}. {p.why}\n  Поставлю в {p.path}:\n{lines}"):
        projects.install(p, print)
        print(f"\n{GREEN}Готово.{END} Папка: {p.path}\n{p.next}")


def _find_status(row: dict) -> str:
    day = row["checked"] or row.get("confirmed")
    if not day:
        return "не проверено"
    label = "проверено" if row["checked"] else "подтверждено"
    return f"{label} {day[8:10]}.{day[5:7]}"


class _Kinds:
    """Список нужен только для finds --kind и справки по находкам."""

    def __iter__(self):
        yield from finds.KINDS


def cmd_finds(a: argparse.Namespace) -> None:
    if a.what == "refresh":
        if os.geteuid() != 0:
            root()
        # restart, а не start: иначе прицепимся к уже идущему сбору, который не видел свежих настроек.
        r = base.sh("systemctl", "restart", "tropo-finds.service", timeout=1800)
        print(base.sh("journalctl", "-u", "tropo-finds.service", "-n", "20", "-o", "cat", "--no-pager").out if r.ok else r.out)
        return
    if a.what == "collect":                    # это запускает служба tropo-finds
        for line in finds.refresh():
            print(line)
        return
    if a.welcome:
        rows = finds.welcome()
        print(json.dumps({"closed": True} if not rows and finds.closed() else rows, ensure_ascii=False))
        return
    if a.form is not None:
        print(json.dumps(finds.form(a.form)))
        return
    rows = finds.fresh(a.days, a.n, a.kind or "")
    for row in rows:
        row["status"] = _find_status(row)
    if a.json:                                 # это читает виджет рабочего стола
        found = [{**dict(f), "kind": finds.KINDS[f["kind"]], "bot": finds.in_bot(f["url"])} for f in rows]
        # Без --note отвечаем голым списком: его ждёт виджет, который загрузился до обновления.
        print(json.dumps({"finds": found, "note": finds.note(not rows), "closed": not rows and finds.closed()}
                         if a.note else found, ensure_ascii=False))
        return
    if not rows:
        print(finds.note(True))
    for f in rows:
        extra = [finds.KINDS[f["kind"]], f["status"]]
        extra += [f"до {f['ends']}"] if f["ends"] else []
        extra += [{1: "нужна карта", 0: "без карты"}[f["card"]]] if f["card"] is not None else []
        print(f"{BOLD}{f['title']}{END}  {DIM}{', '.join(extra)}{END}\n  {f.get('site') or f['url']}")
        if f["note"]:
            print(f"  {f['note']}")
        if f.get("connected"):
            print("  подключено")
        elif f.get("connect") or f.get("api"):
            print("  " + finds.command(f))
    if rows and (late := finds.note(False)):
        print(late)



def cmd_club(a: argparse.Namespace) -> None:
    if a.what == "pull":                       # это запускает служба tropo-club
        print(club.pull())
        return
    root()
    if a.what == "off":
        print(club.forget())
    elif club.KEY.exists():
        print({"ok": "Клуб подключён, лента приходит.", **club.REFUSED}.get(
            club.state(), "Клуб подключён, но сервер пока не отвечает."))
    else:
        # Ключ спрашиваем, а не берём из строки команды: её sudo пишет в журнал, а журнал читает нейросеть.
        print(club.connect(input("Вставь ключ клуба: " if sys.stdin.isatty() else "")))


def cmd_pc(a: argparse.Namespace) -> None:
    got = pc.about()
    if a.json:                                 # это читает окно знакомства
        print(json.dumps(got, ensure_ascii=False))
        return
    for p in got["parts"]:
        print(f"{BOLD}{p['name']:<12}{END}{', '.join(filter(None, (p['said'], p['more'])))}")
    for p in got["able"]:
        print(f"\n{BOLD}{p['name']}{END}\n  {p['said']}")


def cmd_pet(a: argparse.Namespace) -> None:
    if a.what:
        print(pet.place(a.what == "on"))
        return
    now = pet.now()
    print(json.dumps(now, ensure_ascii=False) if a.json else now["text"])


def cmd_voice(a: argparse.Namespace) -> None:
    print(voice.switch(a.what == "on") if a.what else voice.state())


def cmd_hands(a: argparse.Namespace) -> None:
    try:
        print(hands.try_out(a.program))
    except hands.Skip as e:                    # Следопыт отличает «не проверял» от «не запускается»
        print(e)
        sys.exit(3)


def cmd_model(a: argparse.Namespace) -> None:
    if not a.name:
        mine, best = model.selection(base.load_config()["model"])
        best = best or model.pick(*model.memory_gb())
        print(f"Сейчас: {mine}\nПод этот компьютер: {best['name']}. Почему: tropo pc")
        return
    root()
    best = model.pick(*model.memory_gb())
    want = str(best["name"]) if a.name == "auto" else a.name
    if a.name == "auto" and model.waiting():
        about = f"Скачаю {want}, {model.size(best)}. Интернет мобильный: проверь, хватит ли пакета."
        if not (a.yes or a.background or yes(about)):
            print("Не качаю.")
            return
        base.write_atomic(model.AGREED, "")     # прервётся: служба продолжит при следующей загрузке
    if a.background:
        if not base.sh("systemctl", "start", "--no-block", "tropo-setup.service").ok:
            model.AGREED.unlink(missing_ok=True)
            raise TropoError("Не удалось запустить загрузку модели. Попробуй ещё раз.")
        print(f"Запросил загрузку {want}, {model.size(best)}. Можно заниматься своим делом.")
        return
    model.pull(want, print)
    base.set_option("model", "name", "auto")
    print(f"Готово, агент думает на {want}")


def cmd_codex(a: argparse.Namespace) -> None:
    if a.what == "take":                       # зовём сами себя от имени человека: настройки приходят на вход
        home = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".codex"
        got = sys.stdin.read()
        if got:
            codex.take(home, **json.loads(got))
        else:
            codex.drop(home)
        return
    root()
    if a.what == "off":
        codex.forget()
        codex.share()
        print("Codex отключён, ключ удалён. Чинить будет местная нейросеть.", keys.WARNING)
        return
    if a.what == "connect":
        ask = sys.stdin.isatty()
        if ask:
            print("Журналы и настройки компьютера во время работы увидит этот сервис. Домашние папки от Codex закрыты, "
                  "но команды в твоём сеансе, например смена темы, могут до них дотянуться.")
        url = a.url or (ask and input("Адрес сервиса [https://api.openai.com/v1]: ").strip()) or "https://api.openai.com/v1"
        name = a.model or (ask and input("Модель [по умолчанию]: ").strip()) or ""
        key = getpass.getpass("Ключ, на экране он не появится: ").strip() if ask else sys.stdin.readline().strip()
        screen = lines_screen(False) if a.lines else agent.Screen()
        if not codex.installed():
            screen.say("ставлю Codex")
            done = engine.apply([("install_package", {"package": "openai-codex"})], "подключить Codex",
                                "Сильный мастер, работает по твоему ключу.", "человек")
            if not done.ok:
                raise TropoError(f"Codex не поставился: {done.text}")
        screen.say("проверяю ключ, это до двух минут")
        name = codex.connect(url, name, key)
        codex.share()
        codex.shortcut()
        said = f"Codex подключён: {name}. Напиши, что починить или настроить."
        print(json.dumps({"end": said}, ensure_ascii=False) if a.lines else said)
        return
    if a.what == "talk":
        r = agent.strong(codex.TALK, agent.Screen(), "Codex")
        print(f"\n{r.summary if r else 'Codex не подключён или нет интернета. Подключить: tropo codex connect'}")
        if not r and sys.stdin.isatty():
            input("Enter, чтобы закрыть ")
        return
    info = codex.about()
    print(f"Codex подключён: {info['url']}, {info['model'] or 'модель по умолчанию'}" if codex.ready()
          else "Codex не подключён. Подключить: tropo codex connect")


def keys_list() -> None:
    got = pantry.summary()
    if not got["services"]:
        print("Кладовая пуста. Добавить ключ: tropo keys add. Где взять: tropo finds")
    for r in got["services"]:
        extra = [f"отдыхает до {day(r['until'])}" if r["state"] == pantry.REST else r["state"]]
        extra += [f"последний день {r['expires']}"] if r["expires"] else []
        extra += ["на нём работали в последний раз"] if r["id"] == got["last"] else []
        extra.append(r["forecast"])
        print(f"{r['id']:>3}  {BOLD}{r['name']}{END}  {r['model']}  {DIM}{', '.join(extra)}{END}")
    if got["last"] == pantry.DEFAULT:
        print("В последний раз работала нейросеть из настроек.")


def keys_add(lines: bool, find: str | None = None) -> None:
    """Ключ спрашиваем, а не берём из строки команды: её видно в списке процессов и в журнале sudo."""
    keep_model = False
    if lines:
        try:
            got = json.loads(sys.stdin.readline())
        except ValueError:
            got = None
        if not isinstance(got, dict):
            raise TropoError("Нужна одна строка JSON: name, url, model, expires, key.")
        keep_model = got.get("keepModel") is True
        got = {k: str(got.get(k) or "").strip() for k in ("name", "url", "model", "expires", "key", "page")}
        if got["page"]:
            finds.form(got["page"])
    elif find is not None:
        got = finds.form(find)
        keep_model = True
        print(f"Когда агент работает, сервис «{got['name']}» видит журналы и настройки компьютера.")
        if warn := got.pop("warn", ""):
            print(f"Осторожно: этот сервис {warn}.")
        if not got["url"] and (address := guess.guess(find)):
            got["url"] = address
            print(f"Похоже, адрес такой: {address}. Ключ уйдёт сюда", flush=True)
        else:
            if not got["url"]:
                print(find)
                got["url"] = input("Base URL в разделе API или Quickstart, начинается с https:// ").strip()
            print(f"Ключ уйдёт на {got['url']}", flush=True)
        if got["model"]:
            print(f"Модель: {got['model']}", flush=True)
        got["key"] = getpass.getpass("Ключ, на экране он не появится: ").strip()
    elif sys.stdin.isatty():
        print("Когда агент работает, этот сервис видит журналы и настройки компьютера.")
        ask = {"name": "Имя, как назвать для себя", "url": "Адрес, например https://example.com/v1",
               "model": "Модель (необязательно)",
               "expires": "Последний день, ГГГГ-ММ-ДД, не знаешь: Enter"}
        got = {k: input(f"{text}: ").strip() for k, text in ask.items()}
        got["key"] = getpass.getpass("Ключ, на экране он не появится: ").strip()
    else:
        raise TropoError("Ключ вводится в терминале: tropo keys add")

    def choose(names: list[str]) -> int | str:
        if lines:
            print(json.dumps({"models": names, "required": not got["model"]}), flush=True)
            answer = sys.stdin.readline().strip()
            if not answer or answer == "нет":
                raise TropoError("Ключ не сохранён.")
        elif not names:
            return input("Списка нет. Введи имя модели из поля model в примере запроса: ").strip()
        else:
            for i, name in enumerate(names, 1):
                print(f"{i}. {name}")
            answer = input("Номер модели или Enter, чтобы оставить свою: " if got["model"] else "Номер модели: ").strip()
        if not names:
            return answer
        return int(answer) if answer.isdecimal() and len(answer) <= 3 else 0

    screen = lines_screen(True) if lines else agent.Screen(ask=yes)
    screen.say("проверяю ключ, это до двух минут")
    first = not pantry.listing()
    num = pantry.add(**got, ask=True, confirm=screen.ask, choose=None if keep_model and got["model"] else choose)
    said = f"Ключ работает, сохранил под номером {num}."
    if first and not gate.status()["active"]:      # с первым ключом оживает и малыш на столе; выключат потом, сами не включим
        with contextlib.suppress(TropoError):
            gate.switch(True)
            said += " Малыш на столе теперь отвечает на вопросы."
    print(json.dumps({"end": said}, ensure_ascii=False) if lines else said)


def cmd_gate(a: argparse.Namespace) -> None:
    if a.what != "status":
        root()
        gate.switch(a.what == "on")
    info = gate.status()
    print("Включено" if info["active"] else "Выключено", "· токенов сегодня", info["spent"] if info["spent"] is not None else "?")
    if info["active"]:
        print(f"В программе укажи Base URL {gate.ADDRESS}, модель tropo. В поле API Key вставь содержимое ~/{gate.LOCAL}.")


def cmd_keys(a: argparse.Namespace) -> None:
    if a.find is not None and (a.what != "add" or a.lines or a.number is not None):
        raise TropoError("Используй tropo keys add --find ССЫЛКА.")
    if a.what == "guess":
        if not a.number:
            raise TropoError("Укажи страницу сервиса.")
        print(json.dumps({"url": guess.guess(a.number)}))
        return None
    if a.number is not None:
        try:
            a.number = int(a.number)
        except ValueError:
            raise TropoError("Укажи номер ключа.") from None
    if not a.what:
        return keys_list()
    root()
    if a.what == "add":
        return keys_add(a.lines, a.find)
    ids = [r["id"] for r in pantry.listing()]
    if a.what == "check":
        for num in [a.number] if a.number else ids:
            ok, _, spent = pantry.check(num)
            row = next(r for r in pantry.listing() if r["id"] == num)
            print(f"{num:>3}  {row['name']}: {f'отвечает, {spent:.1f} с' if ok else row['reason']}")
        return None if ids else keys_list()
    if a.number is None:
        raise TropoError(f"Укажи номер из списка tropo keys: tropo keys {a.what} 1")
    if a.what == "remove":
        pantry.remove(a.number)
        print("Удалил.")
    else:
        pantry.move(a.number, max(1, ids.index(a.number) if a.number in ids else 1))
        keys_list()
    return None


def cmd_mode(a: argparse.Namespace) -> None:
    root()
    resume = a.mode != "off" and base.load_config()["agent"]["mode"] == "off"
    base.set_option("agent", "mode", a.mode)
    if resume:
        crew.wake()
    print({"auto": "Агент сам чинит мелочи и сам откатывает неудачное.", "ask": "Агент только предлагает.",
           "off": "Агент выключен."}[a.mode])


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tropo", description="Агент Тропоклад OS", add_help=False)
    p.add_argument("-h", "--help", action="help", help="показать эту справку")
    p.add_argument("-V", "--version", action="version", version=f"tropo {__version__}", help="версия")
    sub = p.add_subparsers(title="команды", metavar="")
    p.set_defaults(run=cmd_status)

    def add(name: str, run, text: str) -> argparse.ArgumentParser:
        s = sub.add_parser(name, help=text, description=text)
        s.set_defaults(run=run)
        return s

    s = add("status", cmd_status, "как дела у системы (то же, что просто tropo)")
    s.add_argument("--json", action="store_true", help="для окна и скриптов")
    s = add("do", cmd_do, "сделать словами: tropo do «поставь vlc»")
    s.add_argument("goal", nargs="*")
    window = s.add_mutually_exclusive_group()
    window.add_argument("--preview", action="store_true", help=argparse.SUPPRESS)
    window.add_argument("--approved", default="", help=argparse.SUPPRESS)
    s.add_argument("--lines", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--request-file", help=argparse.SUPPRESS)
    s = add("fix", cmd_fix, "починить, что сломалось, прямо сейчас")
    s.add_argument("--lines", action="store_true", help=argparse.SUPPRESS)
    add("ask", cmd_ask, "спросить о системе, ничего не меняя").add_argument("goal", nargs="+")
    add("chat", cmd_chat, "разговор с агентом")
    s = add("crew", cmd_crew, "поручить бригаде и заняться своим: tropo crew «звук пропал, и поставь vlc»")
    s.add_argument("request", nargs="*")
    s.add_argument("--night", action="store_true", help="отложить до ночи, off выключает очередь, on включает")
    s.add_argument("--lines", action="store_true")
    s.add_argument("--request-file", help=argparse.SUPPRESS)
    add("crew-more", cmd_more, "продолжить поручение").add_argument("id", type=int)
    add("no", cmd_no, "отклонить предложение").add_argument("id", type=int)
    s = sub.add_parser("crew-run")       # зовёт служба
    s.set_defaults(run=cmd_crew_run)
    s.add_argument("--night-only", action="store_true")
    s = add("night-time", cmd_night_time, "местное время ночной очереди ЧЧ:ММ")
    s.add_argument("clock")
    s.add_argument("--lines", action="store_true")
    s = add("post", cmd_post, "почта мастеров")
    s.add_argument("id", type=int, nargs="?")
    s.add_argument("--lines", action="store_true")
    add("changes", cmd_changes, "что агент менял").add_argument("-n", type=int, default=20)
    s = add("undo", cmd_undo, "отменить изменение, без номера последнее")
    s.add_argument("id", type=int, nargs="?")
    s.add_argument("--to", type=int, metavar="НОМЕР", help="отменить всё, что после этого изменения; 0: вообще всё")
    add("yes", cmd_yes, "согласиться с предложением агента").add_argument("id", type=int)
    s = add("rollback", cmd_rollback, "вернуть всю систему к снимку, нужна перезагрузка")
    s.add_argument("snapshot", type=int, nargs="?")
    s.add_argument("--yes", action="store_true", help="не спрашивать")
    add("snapshots", cmd_snapshots, "список снимков")
    add("tweaks", cmd_tweaks, "приколюшки: список или установка по имени").add_argument("name", nargs="?")
    s = add("get", cmd_get, "проекты канала: список или установка по имени")
    s.add_argument("name", nargs="?")
    s.add_argument("--yes", action="store_true", help="не спрашивать")
    s = add("finds", cmd_finds, "свежие бесплатные нейросети, пробные периоды, раздачи")
    s.add_argument("what", nargs="?", choices=["list", "refresh", "collect"], default="list")
    s.add_argument("--welcome", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--form", help=argparse.SUPPRESS)
    s.add_argument("--days", type=int, default=7)
    s.add_argument("--kind").choices = _Kinds()  # иначе argparse переберёт список при создании команды
    s.add_argument("-n", type=int, default=30)
    s.add_argument("--json", action="store_true", help="для программ")
    s.add_argument("--note", action="store_true", help=argparse.SUPPRESS)
    add("club", cmd_club, "лента клуба по личному ключу; off, чтобы отключить").add_argument(
        "what", nargs="?", choices=["off", "pull"])
    s = add("move", lambda a: movein.run(a), "забрать файлы, почту и закладки из Windows")
    s.add_argument("--go", nargs="*", metavar="НОМЕР", help="выбрать разделы и скопировать")
    s.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--mount", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--look", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--job", help=argparse.SUPPRESS)
    add("pc", cmd_pc, "что за компьютер и что на нём заработает").add_argument(
        "--json", action="store_true", help="для окна и скриптов")
    s = add("pet", cmd_pet, "Тропо на рабочем столе: чем занят; on и off вернуть и убрать")
    s.add_argument("what", nargs="?", choices=["on", "off"])
    s.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    add("try", cmd_hands, "открыть программу на своём экране Тропо и проверить, что она запускается").add_argument("program")
    add("voice", cmd_voice, "голос: зажал Win+H, сказал, отпустил; on и off включить и выключить").add_argument(
        "what", nargs="?", choices=["on", "off"])
    s = add("model", cmd_model, "какая нейросеть; auto или имя, чтобы скачать и сменить")
    s.add_argument("name", nargs="?")
    s.add_argument("--yes", action="store_true", help="качать без вопроса")
    s.add_argument("--background", action="store_true", help=argparse.SUPPRESS)     # окно: размер человек видел на кнопке
    s = add("codex", cmd_codex, "сильный мастер по твоему ключу: connect, talk, off")
    s.add_argument("what", nargs="?", choices=["connect", "talk", "off", "take"])
    s.add_argument("--url")
    s.add_argument("--model")
    s.add_argument("--lines", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("gate-run").set_defaults(run=lambda _: gate.serve())
    s = add("gate", cmd_gate, "местный адрес Кладовой для программ")
    s.add_argument("what", choices=("on", "off", "status"))
    s = add("keys", cmd_keys, "ключи нейросетей: кончился один, агент берёт следующий; add, guess, check, up, remove")
    s.add_argument("what", nargs="?", choices=["add", "guess", "check", "up", "remove"])
    s.add_argument("number", nargs="?", metavar="НОМЕР_ИЛИ_СТРАНИЦА")
    s.add_argument("--lines", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--find", metavar="ССЫЛКА", help="взять сервис из находки")
    add("mode", cmd_mode, "auto: чинит сам, ask: предлагает, off: выключен").add_argument("mode", choices=base.MODES)
    add("update", cmd_update, "обновить Arch и Тропо").add_argument("--lines", action="store_true", help=argparse.SUPPRESS)
    add("daily", cmd_daily, "обойти систему прямо сейчас")
    add("brief", cmd_brief, "одна строка для входа в терминал")
    s = add("report", cmd_report, "отчёт о поломке в домашней папке, узнанное личное вырезает: tropo report «что случилось»")
    s.add_argument("words", nargs="*")
    s.add_argument("--lines", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--privileged", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--yes", action="store_true", help="сохрани без вопроса")
    for name in ("yes", "no", "undo", "crew-more", "rollback"):
        sub.choices[name].add_argument("--lines", action="store_true", help=argparse.SUPPRESS)
    return p


def main(argv: list[str] | None = None) -> int:
    if os.geteuid() == 0:
        os.umask(0o022)                        # журнал должен читаться без прав root, кто бы нас ни позвал
    args = parser().parse_args(argv)
    try:
        args.run(args)
    except (TropoError, Refused) as e:
        print(e, file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        return 130
    except BrokenPipeError:
        return 0
    return 0
