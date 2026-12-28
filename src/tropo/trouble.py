"""Короткие проверки по жалобе. Слова человека не попадают в команды."""

import json
import re

from .base import Unclear
from .base import diagnostic_read as _read
from .base import diagnostic_session as _session
from .known import check, complaint_text, manual


def _slow():
    memory = _read("free", "-b")
    row = next((line.split() for line in memory.splitlines() if line.startswith("Mem:")), [])
    if len(row) != 7 or not all(value.isdecimal() for value in row[1:]):
        raise Unclear
    total, available = int(row[1]), int(row[-1])
    if total <= 0 or not 0 <= available <= total:
        raise Unclear
    if available * 10 < total:
        return manual("Доступно меньше десятой части памяти", "Сохрани работу и закрой лишние вкладки")
    pressure = _read("cat", "/proc/pressure/cpu")
    match = re.search(r"^some avg10=(\d+\.\d+)(?=\s|$)", pressure, re.MULTILINE)
    if not match or float(match[1]) > 100:
        raise Unclear
    if float(match[1]) > 50:
        return manual("Программы часто ждут процессор", MONITOR)
    return manual("Явной нехватки памяти и процессорного времени не вижу", MONITOR)


def _usb():
    data = json.loads(_read("lsblk", "-J", "-o", "NAME,TYPE,TRAN,MOUNTPOINT"))
    if not isinstance(data, dict) or not isinstance(data.get("blockdevices"), list):
        raise Unclear
    drives = data["blockdevices"]
    if not drives or not all(isinstance(d, dict) and "tran" in d and d.get("type") for d in drives):
        raise Unclear
    usb = [d for d in drives if d["type"] == "disk" and d["tran"] == "usb"]
    if not usb:
        return manual("В списке нет диска с пометкой USB", "Проверь список устройств в Dolphin")
    while usb:
        device = usb.pop()
        if not isinstance(device, dict) or "mountpoint" not in device:
            raise Unclear
        mount = device["mountpoint"]
        if isinstance(mount, str) and mount.startswith("/"):
            return manual("Есть подключённый USB-диск", "Проверь раздел «Устройства» в Dolphin")
        parts = device.get("children", [])
        if mount is not None or not isinstance(parts, list):
            raise Unclear
        usb.extend(parts)
    return manual("Вижу USB-диск, но не вижу открытых разделов", "Выбери диск в Dolphin, не форматируй")


def _screen():
    info = _session("kscreen-doctor", "-o")
    info = re.sub(r"\033\[[0-9;]*m", "", info)
    scales, missing = [], []
    outputs = re.split(r"(?=^Output:)", info, flags=re.M)
    for output in outputs[1:] or outputs:
        if re.search(r"^[ \t]*(?:disabled|disconnected)[ \t]*$", output, re.M):
            continue
        name = output.split("\n", 1)[0].removeprefix("Output:").strip()[:40] if len(outputs) > 1 else ""
        values = re.findall(r"^[ \t]*Scale:[ \t]*(\d+(?:[.,]\d+)?)[ \t]*$", output, re.M)
        if not values:
            missing.append(name)
        for value in values:
            scale = float(value.replace(",", "."))
            if scale <= 0 or scale >= 100:
                raise Unclear
            scales.append((name, round(scale * 100)))
    if not scales:
        raise Unclear
    if missing:
        read = ", ".join(f"{name} — {percent} %" for name, percent in scales[:2])
        return manual(f"Масштаб {read}. Не удалось узнать масштаб для {', '.join(missing[:2])}", SCALE)
    if len(scales) > 1:
        return manual("Вижу несколько настроек масштаба", "Выбери нужный экран в параметрах и проверь его масштаб")
    return manual(f"Масштаб экрана {scales[0][1]} %", SCALE)


MONITOR = "Открой «Системный монитор» и посмотри нагрузку программ"
SCALE = "Проверь масштаб нужного экрана в параметрах системы"

CHECKS = (
    (r"(?:все|компьютер|ноутбук) (?:очень )?тормозит|(?:очень )?тормозит (?:все|компьютер|ноутбук)", _slow, MONITOR),
    (r"не (?:видит|вижу) флешку|флешку не (?:видит|вижу)|флешка не видна", _usb,
     "Проверь список устройств в Dolphin, не форматируй диск"),
    (r"все мелкое|экран мелкий|мелкий (?:экран|шрифт)|(?:на экране все|все на экране) мелкое", _screen, SCALE),
)


HINTS = (
    (r"(?:компьютер |ноутбук )?выключился сам", "Причину отключения не знаю",
     "Проверь питание и не закрыты ли отверстия вентиляции"),
    (r"буквы не те печатает|печатает не те буквы", "Причину пока не знаю", "Проверь раскладку клавиатуры и Caps Lock"),
    (r"экран мигает|мигает экран", "Причину мигания не знаю", "Уточни, мигает весь экран или одно окно"),
    (r"наушники не подключаются|не подключаются наушники", "Не знаю тип наушников", "Уточни, они проводные или Bluetooth"),
)


def diagnose(goal):
    text = complaint_text(goal)
    for pattern, reason, advice in HINTS:
        if re.fullmatch(pattern, text):
            return manual(reason, advice)
    for pattern, run, advice in CHECKS:
        if re.fullmatch(pattern, text):
            return check(run, advice)
    return None
