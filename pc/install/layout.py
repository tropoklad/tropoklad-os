"""Pure layout planner. Byte sizes from lsblk, inclusive sector bounds from sfdisk JSON."""

import re
from dataclasses import dataclass

MIB = 1024**2
GIB = 1024**3
MIN = 20
ESP_MIB = 512
ESP_TYPE = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
LINUX_TYPES = ("0fc63daf-8483-4772-8e79-3d69d8477de4", "4f68bce3-e8cd-4db1-96e7-fbcaf984b709")


class Unsafe(ValueError):
    pass


def require(test, reason):
    if not test:
        raise Unsafe(reason)


def node(disk, index):
    return disk + ("p" if disk[-1].isdigit() else "") + str(index)


def part_number(disk, path):
    match = re.fullmatch(re.escape(disk) + ("p" if disk[-1].isdigit() else "") + r"([1-9]\d*)", path)
    require(match, "Не удалось определить номер раздела.")
    return int(match[1])


@dataclass(frozen=True)
class Extent:
    start: int
    stop: int  # exclusive
    unit: int

    @property
    def size(self):
        return (self.stop - self.start) * self.unit

    def allocate(self, amount):
        require(amount > 0 and amount % self.unit == 0 and self.size >= amount, "Выбранный участок слишком мал.")
        boundary = self.start + amount // self.unit
        return Extent(self.start, boundary, self.unit), Extent(boundary, self.stop, self.unit)


@dataclass(frozen=True)
class Partition:
    number: int
    role: str
    space: Extent


@dataclass(frozen=True)
class Plan:
    mode: str
    disk: str
    unit: int
    uefi: bool
    additions: tuple
    root: str
    esp: str
    fresh_esp: bool
    old: tuple

    @property
    def confirmation(self):
        return "INSTALL " + self.disk

    def summary(self):
        lines = ["Диск  " + self.disk, "Существующая GPT сохраняется"]
        for p in self.additions:
            span = p.space
            lines.append(
                f"+ {node(self.disk, p.number)}   {p.role}   {span.size / MIB:,.0f} МиБ   секторы {span.start}–{span.stop - 1}"
            )
        lines.append("Форматировать в Btrfs  " + self.root)
        lines.append(("Создать и форматировать EFI  " if self.fresh_esp else "Сохранить EFI без форматирования  ") + self.esp)
        lines.append("Загрузчик будет в отдельной папке EFI/Tropoklad. Другие EFI-файлы сохранятся.")
        return lines


def bounds(size, unit, table):
    require(unit in (512, 4096) and size % unit == 0, "Неподдерживаемая геометрия диска.")
    align = MIB // unit
    if table is None:
        return align, size // unit - align, []
    require(table.get("label") == "gpt" and table.get("unit") == "sectors", "Для совместной установки нужна GPT.")
    require(table.get("sectorsize", unit) == unit, "Размер логического сектора изменился.")
    start, stop = int(table["firstlba"]), int(table["lastlba"]) + 1
    require(1 < start < stop < size // unit, "Границы GPT не соответствуют размеру диска.")
    intervals = []
    for p in table.get("partitions", []):
        a, b = p["start"], p["start"] + p["size"]
        require(start <= a < b <= stop, "Раздел выходит за границы GPT.")
        intervals.append((a, b))
    return start, stop, sorted(intervals)


def gaps(size, unit, table):
    cursor, end, used = bounds(size, unit, table)
    out = []
    align = MIB // unit
    for start, stop in [*used, (end, end)]:
        require(start >= cursor, "В таблице есть пересекающиеся разделы.")
        a = (cursor + align - 1) // align * align
        b = start // align * align
        if b > a:
            out.append(Extent(a, b, unit))
        cursor = stop
    return out


def snapshot(table):
    if not table:
        return ()
    return tuple(
        sorted(
            (
                p["node"],
                p["start"],
                p["size"],
                p.get("type", "").lower(),
                p.get("uuid", "").lower(),
                p.get("name", ""),
                p.get("attrs", ""),
            )
            for p in table.get("partitions", [])
        )
    )


def plan(disk, size, unit, table, mode, uefi, extent=None, amount=0, esp="", existing="", pristine=False):
    require(
        re.fullmatch(r"/dev/(?:[sv]d[a-z]+|xvd[a-z]+|nvme[0-9]+n[0-9]+|mmcblk[0-9]+)", disk),
        "Нужен обычный физический диск или виртуальный диск гостевой системы.",
    )
    require(mode == "alongside" and not existing and not pristine, "Только установка в свободное место GPT.")
    require(table, "Требуется диск с разметкой GPT.")
    require(uefi, "Для установки рядом с другой ОС загрузите флешку в режиме UEFI.")
    require(table and table.get("label") == "gpt", "Для установки рядом с другой ОС нужна исправная таблица GPT.")
    require(table.get("device", disk) == disk, "Таблица не относится к выбранному диску.")
    data = table
    ranges = gaps(size, unit, data)
    parts = data.get("partitions", []) if data else []
    by_path = {p["node"]: p for p in parts}
    occupied = {part_number(disk, p["node"]) for p in parts}
    require(len(occupied) == len(parts), "Повторяющийся номер раздела.")
    if esp:
        require(esp in by_path and by_path[esp]["type"].lower() == ESP_TYPE, "Это не системный раздел EFI.")
    new = []

    def add(role, space):
        num = next((x for x in range(1, 129) if x not in occupied), None)
        require(num is not None, "Для нового раздела не хватает записей GPT.")
        occupied.add(num)
        new.append(Partition(num, role, space))
        return node(disk, num)

    fresh_esp = not esp
    require(extent in ranges, "Свободное место изменилось. Выберите его заново.")
    if not esp:
        e, extent = extent.allocate(ESP_MIB * MIB)
        esp = add("EFI", e)
    require(
        type(amount) is int and amount >= MIN * GIB and amount <= extent.size and amount % MIB == 0,
        f"Нужно от {MIN} ГиБ до размера свободного участка.",
    )
    root = add("Linux", extent.allocate(amount)[0])
    return Plan(mode, disk, unit, uefi, tuple(new), root, esp, fresh_esp, snapshot(data))


def verify_after(plan, table):
    rows = snapshot(table)
    require(all(r in rows for r in plan.old), "Изменились старые разделы. Форматирование отменено.")
    require(len(rows) == len(plan.old) + len(plan.additions), "Список разделов не совпал с планом.")
    for p in plan.additions:
        path = node(plan.disk, p.number)
        target = {"EFI": ESP_TYPE, "Linux": LINUX_TYPES[1]}[p.role]
        require(
            any(r[:4] == (path, p.space.start, p.space.stop - p.space.start, target) for r in rows),
            "Не совпали тип или границы нового раздела.",
        )
