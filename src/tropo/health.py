"""Проверка здоровья: сравниваем систему до изменения и после."""

from __future__ import annotations

import ipaddress
import re
import shutil
import time
from dataclasses import dataclass, field

from .base import Unclear, sh


@dataclass(frozen=True)
class Health:
    failed: frozenset[str] = field(default_factory=frozenset)
    network: bool = True
    dns: bool = True
    packages_ok: bool = True
    free_gb: float = 0.0


def failed_units() -> list[str]:
    """Имена упавших служб. systemd может замолчать на пару секунд, пока перечитывает сам себя после обновления.
    Его сообщение об этом не имя службы: иначе мы откатили бы хорошее изменение."""
    for wait in (2, 3, 0):
        r = sh("systemctl", "list-units", "--state=failed", "--plain", "--no-legend", "--all")
        if r.ok:
            return sorted(line.split()[0] for line in r.out.splitlines() if line.strip())
        time.sleep(wait)
    return ["systemd"]


def default_route(read, *, allow_gateway_name=False, errors=None) -> bool | None:
    """True для маршрута хотя бы одного семейства, False для двух пустых ответов, None при неясном выводе."""
    unclear = False
    for family in ((), ("-6",)):
        try:
            output = read("ip", *family, "route", "show", "default")
        except (Unclear, OSError):
            if errors is not None:
                errors.append("IPv6" if family else "IPv4")
            unclear = True
            continue
        if not output.strip():
            continue
        for line in output.splitlines():
            fields = line.split()
            if len(fields) < 3 or fields[0] != "default" or "linkdown" in fields:
                continue
            if fields[1] == "via":
                try:
                    ipaddress.ip_address(fields[2])
                except ValueError:
                    if not allow_gateway_name or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9.-]*", fields[2]):
                        continue
                return True
            if fields[1] == "dev" or (fields[1] == "nhid" and fields[2].isdecimal()):
                return True
        # Неожиданный ответ или отключённый интерфейс. Не предлагать перезапуск.
        unclear = True
    return None if unclear else False


def has_route(run, *, allow_gateway_name=False) -> bool:
    def read(*cmd):
        result = run(*cmd, timeout=3, errors=False, max_bytes=262144)
        return result.out if result.ok else ""

    return bool(default_route(read, allow_gateway_name=allow_gateway_name))


def arch_address(output: str) -> bool:
    if not output.strip():
        return False
    for line in output.strip().splitlines():
        fields = line.lower().split()
        if "archlinux.org" not in fields[1:]:
            return False
        try:
            address = ipaddress.ip_address(fields[0])
            if not address.is_global or address.is_multicast or "localhost" in fields[1:]:
                return False
        except ValueError:
            return False
    return True


def probe() -> Health:
    route = has_route(sh)
    hosts = sh("getent", "hosts", "archlinux.org", timeout=15, errors=False, max_bytes=262144) if route else None
    return Health(
        failed=frozenset(failed_units()),
        network=route,
        dns=bool(hosts and hosts.ok and arch_address(hosts.out)),
        packages_ok=sh("pacman", "-Dk", timeout=120).ok,
        free_gb=shutil.disk_usage("/").free / 1e9,
    )


def worse(before: Health, after: Health) -> list[str]:
    """Что стало хуже. Пустой список значит, что изменение можно оставить."""
    bad = [f"упала служба {u}" for u in sorted(after.failed - before.failed)]
    if before.network and not after.network:
        bad.append("пропала сеть")
    elif before.dns and not after.dns:
        bad.append("перестали открываться сайты (DNS)")
    if before.packages_ok and not after.packages_ok:
        bad.append("сломались зависимости пакетов")
    if after.free_gb < 1 <= before.free_gb:
        bad.append("кончилось место на диске")
    return bad


def baseline(value: Health) -> dict:
    return vars(value) | {'failed': sorted(value.failed)}


def restore(raw: str | dict) -> Health:
    import json

    values = json.loads(raw) if isinstance(raw, str) else raw
    return Health(**(values | {'failed': frozenset(values['failed'])}))
