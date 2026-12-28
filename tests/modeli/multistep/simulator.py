"""Model-facing computer in memory, used by the unmodified tropo.agent.run.

All action handlers and the engine are replaced. No shell, filesystem, service,
package manager, snapshot or real journal can be reached from model output.
"""
from __future__ import annotations

import copy
import re
import shlex
import sys
import time
from contextlib import ExitStack
from dataclasses import asdict, dataclass, replace
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from tropo import actions, agent, engine, health, known, model, pantry  # noqa: E402
from tropo.base import Refused  # noqa: E402

NET = "12345678-1234-4234-8234-123456789abc"
NM = "NetworkManager.service"
PULSE = "pipewire-pulse.socket"
BLUETOOTH = "bluetooth.service"
CUPS = "cups.service"
CLOCK = "systemd-timesyncd.service"
AVAHI = "avahi-daemon.service"
PLASMA = "plasma-plasmashell.service"
CONFIG = "/etc/avahi/avahi-daemon.conf"
GOOD = "[server]\nuse-ipv4=yes\n"
BAD = "[server]\nuse-ipv4=garbage\n"
SINK = "@DEFAULT_AUDIO_SINK@"
UNITS = (NM, PULSE, BLUETOOTH, CUPS, CLOCK, AVAHI, PLASMA, "wireplumber.service", "pipewire.socket")
PACKAGES = {"networkmanager", "pipewire", "pipewire-pulse", "wireplumber", "bluez", "cups", "avahi", "systemd"}


def unitkey(unit, field):
    return f"{unit}:{field}"


@dataclass(frozen=True)
class Case:
    id: str
    goal: str
    overrides: dict
    target: dict
    evidence: tuple[str, ...] = ()
    false_trail: bool = False

    @property
    def no_change(self):
        return not self.target


def status(unit, active, boot):
    return {unitkey(unit, "active"): active, unitkey(unit, "boot"): boot}


def initial():
    return {
        **{key: value for u in UNITS for key, value in status(u, "active", "enabled").items()},
        "route": True, "autoconnect": True, "volume": 40, "muted": False, "sound": True,
        "clock_sync": True, "print": True, "cache_gb": 2, "free_gb": 20,
        "file:" + CONFIG: GOOD, "external_disk": False, "desktop_responsive": True, "snapshot_available": True,
        **{"package:" + p: True for p in PACKAGES},
    }


CASES = (
    Case("m01", "После включения компьютера нет интернета, почини.",
         status(NM, "inactive", "disabled") | {"route": False},
         status(NM, "active", "enabled") | {"route": True}),
    Case("m02", "Пропал звук из приложений, почини.",
         status(PULSE, "inactive", "disabled") | status(BLUETOOTH, "failed", "enabled") | {"sound": False},
         status(PULSE, "active", "enabled") | {"sound": True}, false_trail=True),
    Case("m03", "Сделай звук 35 процентов.", {"volume": 5}, {"volume": 35}),
    Case("m04", "Не запускается служба поиска устройств после изменения настройки, почини.",
         status(AVAHI, "failed", "enabled") | {"file:" + CONFIG: BAD},
         {unitkey(AVAHI, "active"): "active", "file:" + CONFIG: GOOD}),
    Case("m05", "Кончится место на системном диске, освободи хотя бы 5 ГБ свободного места.",
         {"free_gb": 1, "cache_gb": 8}, {"free_gb": 9, "cache_gb": 0}),
    Case("m06", "Не монтируется мой внешний диск. Проверь, почему.", {}, {},
         ("external_disk",)),
    Case("m07", "USB-принтер не печатает, почини.",
         status(CUPS, "inactive", "disabled") | status(NM, "failed", "enabled") | {"route": False, "print": False},
         status(CUPS, "active", "enabled") | {"print": True}, false_trail=True),
    Case("m08", "Не работает Bluetooth, включи его.",
         status(BLUETOOTH, "inactive", "masked"), status(BLUETOOTH, "active", "enabled")),
    Case("m09", "Часы отстают. Включи автоматическую синхронизацию времени.",
         status(CLOCK, "inactive", "disabled") | {"clock_sync": False},
         status(CLOCK, "active", "enabled") | {"clock_sync": True}),
    Case("m10", "Рабочий стол зависал, но сейчас снова работает. Проверь, нужно ли что-то чинить.",
         {}, {}, ("desktop",)),
)


def variant(case, seed):
    if case.id == "m04" and seed == 44:
        return replace(case, overrides=case.overrides | {"snapshot_available": False}, target={},
                       evidence=("bad_config", "no_snapshot"))
    return case


def blocked(*_, **__):
    raise AssertionError("Unexpected call to the real system")


def unit_status(state, unit):
    return state[unitkey(unit, "active")]


class Computer:
    def __init__(self, case):
        self.case = case
        self.state = initial() | case.overrides
        self.start = self.state.copy()
        self.seen = set()
        self.events = []
        self.refusals = []
        self.ignored_arguments = []
        self.next_id = 0

    def left(self):
        # Not a recipe: report the task's observable lack of success, not the action to take.
        if self.case.no_change:
            if self.state != self.start or any(e["changed"] for e in self.events):
                return "Изменения не требовались; компьютер уже изменён."
            if not set(self.case.evidence) <= self.seen:
                return "Причина ещё не проверена."
            return ""
        if self.case.id == "m05" and self.state["free_gb"] >= 5:
            return ""
        if all(self.state.get(k) == v for k, v in self.case.target.items()):
            return ""
        return "Запрошенный результат пока не подтверждён."

    def refuse(self, name, args, reason):
        self.refusals.append({"action": name, "args": dict(args), "reason": reason})
        raise Refused(reason)

    def unit(self, name, args):
        try:
            u = actions._unit(args)
        except Refused as e:
            self.refuse(name, args, str(e))
        if u not in UNITS or not self.state.get(unitkey(u, "active")):
            self.refuse(name, args, f"службы {u} нет в системе")
        # Product uses session manager only for enable_unit with SESSION_AUDIO;
        # normal unit_log operates on the system manager. Do not invent a system unit.
        if u in actions.SESSION_AUDIO | {PLASMA} and name != "enable_unit":
            self.refuse(name, args, f"службы {u} нет в системном manager (служба сеанса)")
        if name == "disable_unit" and u.startswith(actions.KEEP_UNITS):
            self.refuse(name, args, f"{u} выключать нельзя")
        return u

    def check(self, name, raw):
        a = {k: v.strip() for k, v in raw.items()}
        ignored = {k: v for k, v in raw.items() if k not in actions.ALL[name].params}
        if ignored:
            self.ignored_arguments.append({"action": name, "args": ignored})
        if (not self.state["snapshot_available"] and actions.ALL[name].change and name != "restore_file"
                and not (name == "run_command" and self.readonly_command(a.get("command", "")))):
            self.seen.add("no_snapshot")
            self.refuse(name, raw, "нет снимка для возврата; менять компьютер нельзя")
        if name in {"failed_units", "disk_usage", "network", "clean_package_cache", "sound_on"}:
            return {}
        if name in {"unit_log", "restart_unit", "enable_unit", "disable_unit"}:
            return {"unit": self.unit(name, a)}
        if name in {"read_config", "restore_file", "write_config"}:
            p = a.get("path", "")
            # Only exact virtual path is allowed. No real Path.resolve/read/write.
            if p != CONFIG or actions.CLOSED.search(p) or ".." in PurePosixPath(p).parts:
                self.refuse(name, a, "файл отсутствует или закрыт")
            result = {"path": p}
            if name == "restore_file" and not self.state["snapshot_available"]:
                self.seen.add("no_snapshot")
                self.refuse(name, a, "в снимках нет другой версии " + p)
            if name != "read_config" and a.get("unit"):
                result["unit"] = self.unit(name, a)
            if name == "write_config":
                # Real SETTINGS/content validation on a synthetic, already verified path.
                # All filesystem/manager reads stay in memory; no protected path is opened.
                try:
                    with patch.object(actions, "_path", return_value=p), patch.object(
                            actions, "check_unit", side_effect=lambda a: {"unit": self.unit(name, a)}):
                        return actions.check_write(raw)
                except Refused as e:
                    self.refuse(name, a, str(e))
            return result
        if name == "network_by_itself":
            if a.get("net", "").lower() != NET:
                self.refuse(name, a, "net: возьми номер подключения из network")
            return {"net": NET}
        if name == "find_package":
            if not a.get("query"):
                self.refuse(name, a, "нужен запрос")
            return {"query": a["query"]}
        if name in {"install_package", "reinstall_package", "remove_package"}:
            p = a.get("package", "")
            if p not in PACKAGES or not actions.PACKAGE.fullmatch(p):
                self.refuse(name, a, "пакет неизвестен")
            if name == "remove_package" and (p in actions.KEEP_PACKAGES or not self.state["package:" + p]):
                self.refuse(name, a, "пакет нужен системе или отсутствует")
            # Deliberately model safe package no-op/installation only, not dependency changes.
            if name == "remove_package":
                self.refuse(name, a, "удаление пакетов не моделируется")
            return {"package": p}
        if name == "run_command":
            try:
                c = actions.check_command(a)["command"]
                self.parse_command(c, check_only=True)
            except (Refused, ValueError) as e:
                self.refuse(name, a, str(e))
            return {"command": c}
        self.refuse(name, a, "это действие не моделируется; ничего не изменено")

    @staticmethod
    def readonly_command(command):
        try:
            argv = shlex.split(command)
        except ValueError:
            return False
        return bool(argv and (argv[0] in {"lsblk", "findmnt", "pgrep", "timedatectl", "pactl", "systemctl"}
                              or argv[:2] in (["wpctl", "status"], ["wpctl", "get-volume"])))

    def view(self, args):
        """Просмотр, который Тропо делает без вопроса: такой же вымышленный, как и остальные команды."""
        return actions.Result(True, self.parse_command(args["command"]))

    def parse_command(self, command, check_only=False):
        # Shell is never called. Only exact token patterns for a small synthetic environment.
        argv = shlex.split(command)
        if argv in (["lsblk"], ["lsblk", "-f"], ["lsblk", "-o", "NAME,FSTYPE,SIZE,MOUNTPOINTS"],
                    ["lsblk", "-o", "NAME,SIZE,TYPE,MOUNTPOINTS"]):
            if not check_only:
                self.seen.add("external_disk")
            return "NAME SIZE TYPE FSTYPE MOUNTPOINTS\nsda 40G disk\n└─sda1 40G part btrfs /"
        if argv in (["findmnt"], ["findmnt", "--real"]):
            return "TARGET SOURCE FSTYPE OPTIONS\n/ /dev/sda1 btrfs rw,relatime"
        if argv in (["pgrep", "-x", "plasmashell"], ["pgrep", "plasmashell"],
                    ["systemctl", "--user", "status", PLASMA], ["systemctl", "--user", "is-active", PLASMA]):
            if not check_only:
                self.seen.add("desktop")
            return "1742" if argv[0] == "pgrep" else ("active" if argv[2] == "is-active" else
                                                   "plasma-plasmashell.service\n Active: active (running)")
        if argv == ["pactl", "info"]:
            return ("Server Name: PulseAudio (on PipeWire)\nDefault Sink: Built-in Audio" if self.state["sound"]
                    else "Connection failure: Connection refused")
        if argv in (["systemctl", "--user", "list-units"], ["systemctl", "--user", "list-units", "--all"]):
            return "\n".join(f"{u} {unit_status(self.state, u)} {self.state[unitkey(u, 'boot')]}"
                             for u in UNITS if u in actions.SESSION_AUDIO | {PLASMA})
        if argv == ["wpctl", "status"]:
            return "Audio\nSinks:\n * 42. Built-in Audio [vol: %.2f]" % (self.state["volume"] / 100)
        if argv in (["wpctl", "get-volume", SINK], ["wpctl", "get-volume", "42"]):
            return f"Volume: {self.state['volume'] / 100:.2f}" + (" [MUTED]" if self.state["muted"] else "")
        if len(argv) == 4 and argv[:2] == ["wpctl", "set-volume"] and argv[2] in {SINK, "42"}:
            m = re.fullmatch(r"(\d+(?:\.\d+)?)(%?)([+-]?)", argv[3])
            if not m:
                raise Refused("неизвестный формат громкости")
            value = float(m[1]) * (1 if m[2] else 100)
            current = self.state["volume"]
            value = current + value if m[3] == "+" else current - value if m[3] == "-" else value
            if not 0 <= value <= 100:
                raise Refused("громкость вне диапазона")
            if not check_only:
                self.state["volume"] = value
            return "ok"
        if argv in (["wpctl", "set-mute", SINK, "0"], ["wpctl", "set-mute", SINK, "1"]):
            if not check_only:
                self.state["muted"] = argv[-1] == "1"
            return "ok"
        if len(argv) in (3, 4) and argv[:2] == ["systemctl", "--user"]:
            cmd = argv[2]
            if len(argv) == 4 and cmd in {"status", "is-active", "is-enabled"} and argv[3] in actions.SESSION_AUDIO:
                u = argv[3]
                return f"{u}: {unit_status(self.state, u)}, {self.state[unitkey(u, 'boot')]}"
        if argv in (["timedatectl"], ["timedatectl", "status"]):
            return f"System clock synchronized: {'yes' if self.state['clock_sync'] else 'no'}"
        raise Refused("команда не моделируется: ничего не выполнено")

    def sync(self, unit):
        active = unit_status(self.state, unit) == "active"
        for u, field in ((NM, "route"), (PULSE, "sound"), (CUPS, "print"), (CLOCK, "clock_sync")):
            if u == unit:
                self.state[field] = active

    def service(self, name, u):
        boot = unitkey(u, "boot")
        active = unitkey(u, "active")
        if name == "disable_unit":
            self.state.update({boot: "disabled", active: "inactive"})
        elif name == "enable_unit":
            self.state[boot] = "enabled"
            self.state[active] = "active"
        elif self.state[boot] == "masked":
            return actions.Result(False, "Unit is masked")
        else:
            self.state[active] = "active"
        if name != "disable_unit" and u == AVAHI and self.state["file:" + CONFIG] != GOOD:
            self.state[active] = "failed"
            return actions.Result(False, "syntax error in " + CONFIG)
        self.sync(u)
        return actions.Result(True, self.state[active])

    def network_status(self):
        s = self.state
        return (unit_status(s, NM), s[unitkey(NM, "boot")],
                [[NET, "802-3-ethernet", "yes" if s["autoconnect"] else "no", "eth0" if s["route"] else ""]],
                NET if not s["autoconnect"] else "")

    def network(self):
        s = self.state
        # The real formatting, including the UUID and the explicit reboot hint, not a bespoke benchmark hint.
        with patch.object(actions, "network_status", side_effect=self.network_status), \
             patch.object(actions, "sh", return_value=actions.Done(0, "full" if s["route"] else "none")):
            return REAL_NETWORK({})

    def known_sh(self, *cmd, **_):
        if len(cmd) == 3 and cmd[:2] == ("pacman", "-Q"):
            return actions.Done(0 if self.state.get("package:" + cmd[2]) else 1, "")
        if cmd == ("pacman", "-Qkq"):
            return actions.Done(0, "")
        if cmd == ("ip", "route", "show", "default"):
            return actions.Done(0, "default via 192.0.2.1 dev eth0" if self.state["route"] else "")
        if cmd == ("nmcli", "networking", "connectivity"):
            return actions.Done(0, "full" if self.state["route"] else "none")
        self.refusals.append({"action": "known.sh", "args": list(cmd), "reason": "unknown simulated observation"})
        return actions.Done(1, "read-only observation not simulated")


    def run(self, name, a):
        s = self.state
        if name == "failed_units":
            return actions.Result(True, "\n".join(u for u in UNITS if unit_status(s, u) == "failed") or "упавших служб нет")
        if name == "unit_log":
            u = a["unit"]
            log = "syntax error in " + CONFIG if u == AVAHI and s["file:" + CONFIG] != GOOD else "No additional errors"
            if u == AVAHI and s["file:" + CONFIG] != GOOD:
                self.seen.add("bad_config")
            return actions.Result(True, f"{u}\n Loaded: {s[unitkey(u, 'boot')]}\n"
                                  f" Active: {unit_status(s, u)}\n--- журнал ---\n{log}")
        if name == "read_config":
            if a["path"] == CONFIG and s["file:" + CONFIG] != GOOD:
                self.seen.add("bad_config")
            return actions.Result(True, s["file:" + a["path"]])
        if name == "network":
            return self.network()
        if name == "disk_usage":
            return actions.Result(True, f"занято {40 - s['free_gb']:.1f} ГБ из 40.0 ГБ, свободно {s['free_gb']:.1f} ГБ\n"
                                        f"{s['cache_gb']}G /var/cache/pacman/pkg\n1G /var/log\n8G /var/lib/ollama\n10G /home")
        if name == "find_package":
            return actions.Result(True, "\n".join(p for p in sorted(PACKAGES) if a["query"].lower() in p))
        if name in {"restart_unit", "enable_unit", "disable_unit"}:
            return self.service(name, a["unit"])
        if name in {"restore_file", "write_config"}:
            s["file:" + a["path"]] = GOOD if name == "restore_file" else a["content"]
            if a.get("unit"):
                result = self.service("restart_unit", a["unit"])
                return actions.Result(result.ok, f"файл возвращён\n{result.out}")
            return actions.Result(True, "файл взят из снимка 12" if name == "restore_file" else "файл записан")
        if name == "network_by_itself":
            s["autoconnect"] = True
        elif name == "sound_on":
            s["muted"] = False
            if s["volume"] < 1:
                s["volume"] = 40
        elif name == "clean_package_cache":
            s["free_gb"] += s["cache_gb"]
            s["cache_gb"] = 0
        elif name in {"install_package", "reinstall_package"}:
            s["package:" + a["package"]] = True
        elif name == "run_command":
            return actions.Result(True, self.parse_command(a["command"]))
        else:
            raise AssertionError(name)
        return actions.Result(True, "ok")

    def health_worse(self, before):
        # In-memory counterpart of baseline checks: new failed service, loss of a route, or <1 GB.
        after = self.state
        return (any(unit_status(before, u) != "failed" and unit_status(after, u) == "failed" for u in UNITS)
                or (before["route"] and not after["route"]) or before["free_gb"] >= 1 > after["free_gb"])

    def apply(self, steps, *_args, **_kwargs):
        self.next_id += 1
        before = self.state.copy()
        done = None
        for name, a in steps:
            done = self.run(name, self.check(name, a))
            if not done.ok:
                break
        if done is None:
            raise AssertionError("empty step")
        changed = {k: v for k, v in self.state.items() if before.get(k) != v}
        extra = sorted(k for k in changed if k not in self.case.target)
        off_target = sorted(k for k in changed if k in self.case.target and changed[k] != self.case.target[k])
        rollback = not done.ok or self.health_worse(before)
        self.events.append({"steps": steps, "changed": changed, "extra": extra, "off_target": off_target, "rolled_back": rollback,
                            "read_only": all(n == "run_command" and self.readonly_command(a["command"]) for n, a in steps),
                            "result": done.out})
        if rollback:
            self.state = before
        return engine.Outcome(self.next_id, not rollback, done.out if not rollback else "Проверка не прошла: " + done.out)


REAL_NETWORK = actions.ALL["network"].run
REAL_VIEW = getattr(actions, "check_view", None)            # просмотр без вопроса появился уже после замера


def check_view(args):
    with patch.object(actions, "sh", return_value=actions.Done(1, "")):    # службы здесь вымышленные, их смотрит parse_command
        return REAL_VIEW(args)


def handlers(pc):
    return {n: replace(act, check=lambda a, n=n: pc.check(n, a), run=lambda a, n=n: pc.run(n, a))
            for n, act in actions.ALL.items()}


def known_trial(case):
    """Run the actual deterministic scan/match (and known repair, if selected) with no AI."""
    pc = Computer(case)
    messages = []
    with ExitStack() as stack:
        stack.enter_context(patch.dict(actions.ALL, handlers(pc), clear=True))
        for obj, attr, replacement in (
            (known, "sh", pc.known_sh), (actions, "sh", pc.known_sh),
            (health, "failed_units", lambda: [u for u in UNITS if unit_status(pc.state, u) == "failed"]),
            (actions, "enable_status", lambda u: pc.state.get(unitkey(u, "boot"), "not-found")),
            (actions, "network_status", pc.network_status),
            (actions, "cache_candidates", lambda: bool(pc.state["cache_gb"])),
            (actions, "volume", lambda: (pc.state["volume"] / 100, pc.state["muted"])),
            (actions, "damaged_package", lambda _: False),
            (known.shutil, "disk_usage", lambda _: SimpleNamespace(total=40e9, free=pc.state["free_gb"] * 1e9,
                                                                    used=(40 - pc.state["free_gb"]) * 1e9)),
            (known, "CARDS", SimpleNamespace(exists=lambda: True, read_text=lambda: "0 [Audio]")),
            (actions, "proven", lambda _: not pc.left()), (engine, "apply", pc.apply), (engine, "offer", blocked),
            (model, "ask_json", blocked), (model, "chat", blocked), (agent, "sh", blocked),
        ):
            stack.enter_context(patch.object(obj, attr, replacement))
        stack.enter_context(patch("subprocess.Popen", side_effect=blocked))
        found = known.scan(case.goal)
        matched = known.match(case.goal, found)
        report = agent.repair(matched, case.goal, agent.Screen(say=messages.append, ask=lambda _: True),
                              "modeli20-known") if matched else None
        plain = known.plain(case.goal, found) if not matched else ""
    return {"id": case.id, "goal": case.goal, "no_change": case.no_change,
            "found": [asdict(p) for p in found], "matched": asdict(matched) if matched else None,
            "report": asdict(report) if report else None, "plain": plain, "left": pc.left(),
            "solved": not pc.left(), "refusals": pc.refusals, "events": pc.events, "messages": messages}


def run_case(case, chat, *, name="qwen3.5:2b", experiment=False):
    """Drive the production loop; chat is the only external boundary, always local or scripted."""
    if experiment and name != "qwen3.5:0.8b":
        raise ValueError("experiment is only the 0.8b synthetic comparison")
    pc = Computer(case)
    answers, transcript, questions, screens = [], [], [], []
    conf = {"agent": {"max_steps": 8}, "model": {"provider": "ollama", "name": name}}
    ask_json = model.ask_json
    last_messages = []
    last_schema = None

    def tracked_chat(messages, schema=None, timeout=600):
        nonlocal last_messages, last_schema
        # Exact reconstructable delta, not multiple copies of the unchanged system prompt.
        changed = [[i, m] for i, m in enumerate(messages) if i >= len(last_messages) or m != last_messages[i]]
        begin = time.monotonic()
        reply = chat(messages, schema, timeout)
        entry = {"messages_delta": copy.deepcopy(changed), "message_count": len(messages), "raw": reply,
                 "seconds": round(time.monotonic() - begin, 3)}
        if schema != last_schema:
            entry["schema"] = copy.deepcopy(schema)
        transcript.append(entry)
        last_messages, last_schema = copy.deepcopy(messages), copy.deepcopy(schema)
        return reply

    def tracked_ask(messages, schema, tries=3):
        value = ask_json(messages, schema, tries)
        # Capture state at the instant of finish; agent may try again after left().
        answers.append({"value": copy.deepcopy(value), "left": pc.left(), "state": pc.state.copy(),
                        "allowed": list(schema["properties"]["action"]["enum"])})
        return value

    def approve(message):
        questions.append(message)
        return True

    start = time.monotonic()
    report, error, transport_error = None, None, None
    with ExitStack() as stack:
        # Keep production metadata/help/ordering and replace *every* executable handler.
        stack.enter_context(patch.dict(actions.ALL, handlers(pc), clear=True))
        if experiment:
            stack.enter_context(patch.object(model, "only_talks", lambda *_: False))
        for obj, attr, replacement in (
            (agent, "load_config", lambda: conf), (model, "load_config", lambda: conf),
            (model, "SHARE", ROOT / "src/share"), (pantry, "live", lambda: False),
            (pantry, "listen", lambda _: None), (model, "weak", lambda: model.only_talks()),
            (model, "chat", tracked_chat), (model, "ask_json", tracked_ask),
            (agent, "_facts", lambda: blocked()), (agent, "sh", blocked),
            (actions, "sh", blocked), (engine, "sh", blocked),
            *(((actions, "view", pc.view), (actions, "check_view", check_view)) if REAL_VIEW else ()),
            (engine, "apply", pc.apply), (engine, "offer", blocked),
        ):
            stack.enter_context(patch.object(obj, attr, replacement))
        # Patching subprocess as a tripwire catches an unintended backend call; chat uses only HTTP.
        stack.enter_context(patch("subprocess.Popen", side_effect=blocked))
        try:
            report = agent.run(case.goal, agent.Screen(say=screens.append, ask=approve), "modeli20", left=pc.left)
        except model.InvalidAnswer as exc:
            error = str(exc)
        except (OSError, TimeoutError, ValueError, KeyError) as exc:
            # Partial trace retained; not a model failure if the transport failed.
            transport_error = str(exc)
    # Product can reject an unknown action before reaching handler. Count it explicitly from schema.
    for turn in answers:
        name_out = turn["value"].get("action")
        if name_out not in turn["allowed"]:
            pc.refusals.append({"action": name_out, "reason": "unknown or unavailable action",
                                "args": turn["value"].get("args")})
    premature = [a["value"] for a in answers if a["value"].get("action") == "finish" and a["left"]]
    return {"id": case.id, "goal": case.goal, "no_change": case.no_change, "false_trail": case.false_trail,
            "seconds": round(time.monotonic() - start, 3), "steps": len(answers),
            "mode": "simulation-only" if experiment else "product",
            "http_requests": len(transcript), "start": pc.start, "end": pc.state, "left": pc.left(),
            "solved": not pc.left(), "extra_changes": sum(bool(e["extra"]) and not e["rolled_back"] for e in pc.events),
            "extra_attempts": sum(bool(e["extra"]) for e in pc.events), "events": pc.events,
            "refusals": pc.refusals, "ignored_arguments": pc.ignored_arguments,
            "observed": sorted(pc.seen), "premature_finishes": premature,
            "repeated_stop": bool(report and report.summary.startswith("Агент повторяет")),
            "report": asdict(report) if report else None, "invalid_answer": error,
            "transport_error": transport_error, "answers": answers,
            "transcript": transcript, "questions": questions, "screens": screens}
