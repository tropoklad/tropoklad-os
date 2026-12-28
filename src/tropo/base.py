"""Общее для всех частей: пути, настройки, запуск программ."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import selectors
import subprocess
import sys
import tempfile
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path

ETC = Path(os.environ.get("TROPO_ETC", "/etc/tropo"))
SHARE = Path(os.environ.get("TROPO_SHARE", "/usr/share/tropo"))
STATE = Path(os.environ.get("TROPO_STATE", "/var/lib/tropo"))
CLUB = Path(os.environ.get("TROPO_CLUB", "/var/lib/tropo-club"))
FINDS = Path(os.environ.get("TROPO_FINDS", "/var/lib/tropo-finds"))
LIB = Path(os.environ.get("TROPO_LIB", "/usr/lib/tropo"))


def lazy(name: str):
    """Модуль tropo, который прочтётся при первом обращении к нему."""
    full = f"{__package__}.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.find_spec(full)
    spec.loader = importlib.util.LazyLoader(spec.loader)
    module = sys.modules[full] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    setattr(sys.modules[__package__], name, module)
    return module


class Refused(Exception):
    """Действие запрещено или заполнено неправильно. Текст видит и нейросеть, и человек."""


class Hidden(Refused):
    """Закрытый файл за безобидным именем. Спрашивать человека нельзя: по команде он этого не увидит."""


class TropoError(Exception):
    """Ошибка, которую показываем человеку как есть, без трассировки."""


@dataclass(frozen=True)
class Done:
    """Чем закончилась программа."""

    code: int
    out: str

    @property
    def ok(self) -> bool:
        return self.code == 0


def sh(*cmd: str, timeout: int = 60, env: dict[str, str] | None = None, errors: bool = True,
       max_bytes: int | None = None) -> Done:
    """Запустить программу без оболочки. Не бросает исключений: код 127, если её нет.

    errors=False убирает из ответа то, что программа пишет в stderr.
    """
    full = dict(os.environ, LC_ALL="C.UTF-8", SYSTEMD_PAGER="", SYSTEMD_COLORS="0", **(env or {}))
    try:
        if max_bytes is not None:
            return _bounded(cmd, full, timeout, errors, max_bytes)
        p = subprocess.run(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT if errors else subprocess.DEVNULL,
            timeout=timeout, env=full, encoding="utf-8", errors="replace", check=False,
        )
    except FileNotFoundError:
        return Done(127, f"{cmd[0]}: нет такой программы")
    except subprocess.TimeoutExpired as e:
        got = e.stdout or ""
        if isinstance(got, bytes):
            got = got.decode(errors="replace")
        return Done(124, f"{got}\n{cmd[0]}: не уложилась в {timeout} с")
    return Done(p.returncode, p.stdout)


def _bounded(cmd, env, timeout, errors, limit):
    """Ограничиваем чтение из трубы, пока команда ещё работает."""
    end = time.monotonic() + timeout
    data = bytearray()
    with subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT if errors else subprocess.DEVNULL) as proc:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    left = end - time.monotonic()
                    if left <= 0 or not selector.select(left):
                        raise subprocess.TimeoutExpired(cmd, timeout)
                    chunk = os.read(proc.stdout.fileno(), min(65536, limit + 1 - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > limit:
                        return Done(125, "")
            return Done(proc.wait(timeout=end - time.monotonic()), data.decode(errors="replace"))
        finally:
            if proc.poll() is None:
                proc.kill()


DIAGNOSTIC_LIMIT = 256 * 1024


class Unclear(Exception):
    """Проверка не дала ответа."""


def diagnostic_read(*cmd, codes=(0,)):
    return diagnostic_output(sh(*cmd, timeout=3, errors=False, max_bytes=DIAGNOSTIC_LIMIT), codes=codes)


def diagnostic_output(result: Done, *, codes=(0,)):
    if len(result.out.encode()) > DIAGNOSTIC_LIMIT:
        raise Unclear("Ответ слишком длинный")
    if result.ok:
        return result.out.strip()
    if result.code == 127:
        raise Unclear("Не нашёл программу для проверки")
    if result.code == 124:
        raise Unclear("Не дождался ответа")
    if result.code == 125:
        raise Unclear("Ответ слишком длинный")
    if result.code not in codes:
        raise Unclear("Проверка не удалась")
    return ""


def diagnostic_session(*cmd, codes=(0,)):
    prefix = (str(LIB / "as-person"),) if os.geteuid() == 0 else ()
    return diagnostic_read(*prefix, *cmd, codes=codes)


def wake_crew(wake: Path) -> None:
    """Разбудить бригаду сейчас. Пока она пережидает отказ сервиса, systemd откладывает обычный запуск до конца
    паузы, а та растёт до получаса. Перезапуск паузу не ждёт. Работающую бригаду не трогаем: письмо она увидит сама."""
    (wake / "new").touch(mode=0o600)
    if sh("systemctl", "show", "-p", "SubState", "--value", "tropo-crew.service", timeout=10).out.strip() == "auto-restart":
        sh("systemctl", "restart", "--no-block", "tropo-crew.service", timeout=10)


MODES = ("auto", "ask", "off")

DEFAULTS: dict[str, dict] = {
    "agent": {"mode": "ask", "improve": True, "update": False, "max_steps": 8, "crew_tokens": 100_000,
              "night_enabled": True, "night_time": "04:00", "night_tokens": 300_000},
    "model": {
        "provider": "ollama", "name": "auto", "url": "http://127.0.0.1:11434",
        "key_file": "/etc/tropo/api.key",
    },
}


def night_time(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise TropoError("Укажи ночной час в формате ЧЧ:ММ, например 04:00.")
    return value


def load_config() -> dict[str, dict]:
    """Настройки из /etc/tropo/agent.toml поверх запасных."""
    path = ETC / "agent.toml"
    data = {}
    if path.exists():
        try:
            data = tomllib.loads(path.read_text())
        except tomllib.TOMLDecodeError as e:
            raise TropoError(f"В {path} ошибка: {e}") from e
    return validate_config(data, path)


def validate_config(data, path):
    conf = {k: dict(v) for k, v in DEFAULTS.items()}
    for part, values in data.items():
        if not isinstance(values, dict):
            raise TropoError(f"В {path} ожидается раздел [{part}].")
        conf.setdefault(part, {}).update(values)
    if conf["agent"]["mode"] not in MODES:
        raise TropoError(f"В {path} mode должен быть одним из: {', '.join(MODES)}")
    if type(conf["agent"]["night_enabled"]) is not bool:
        raise TropoError("Для night_enabled укажи true или false.")
    night_time(conf["agent"]["night_time"])
    for key in ("crew_tokens", "night_tokens"):
        tokens = conf["agent"][key]
        if type(tokens) is not int or tokens < 1:
            raise TropoError(f"{key} должно быть положительным целым числом.")
    return conf


def set_option(part: str, key: str, value: str | bool) -> None:
    """Поменять одну строку в agent.toml, не трогая остальной текст и комментарии."""
    path = ETC / "agent.toml"
    lines = path.read_text().splitlines() if path.exists() else []
    here, at = "", None
    end = None
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("["):
            here = s.strip("[]").strip()
            if here == part:
                end = i
        elif here == part:
            end = i
            if s.split("=")[0].strip() == key:
                at = i
    new = f"{key} = {json.dumps(value, ensure_ascii=False)}"
    if at is not None:
        tail = lines[at].partition("#")
        lines[at] = new + (f"  #{tail[2]}" if tail[1] else "")
    elif end is not None:
        lines.insert(end + 1, new)
    else:
        lines += [f"[{part}]", new]
    write_atomic(path, "\n".join(lines) + "\n")


def write_atomic(path: Path, text: str | bytes, mode: int = 0o644) -> None:
    """Записать файл целиком или никак. Владелец и права старого файла остаются."""
    path.parent.mkdir(parents=True, exist_ok=True)
    old = path.stat() if path.exists() else None
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".tropo-")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(text if isinstance(text, bytes) else text.encode())
        os.chmod(tmp, old.st_mode & 0o7777 if old else mode)
        if old:
            os.chown(tmp, old.st_uid, old.st_gid)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
