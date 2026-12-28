#!/usr/bin/env python3
"""Проверка ISO и безопасная запись на USB носитель в Linux и macOS."""
import argparse
import errno
import fcntl
import hashlib
import json
import os
import plistlib
import re
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

BUSY = "Флешка открыта. Отключи её в проводнике, из компьютера не вынимай."
UNVERIFIED = "Записано, перечитать с самой флешки не удалось."
UNSIGNED = "Подписи нет: сумма ловит битый файл, но не докажет, кто выпустил образ."


class FlashError(Exception):
    pass


def run(*args):
    try:
        return subprocess.run(args, check=True, capture_output=True, text=True).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise FlashError(f"Команда не выполнилась: {args[0]}") from exc


@contextmanager
def verified_image(image, checksum, signature=None, allowed_signers=None, signer=None):
    proof = (signature, allowed_signers, signer)
    if any(value is not None for value in proof) and not all(proof):
        raise FlashError("Для подписи нужны все три: сама подпись, доверенный ключ и имя подписанта")
    paths = [Path(value) for value in (image, checksum, *proof[:2]) if value is not None]
    for path in paths:
        if not path.is_file():
            raise FlashError(f"Укажи путь к файлу на компьютере: {path}")
    signed = paths[1].read_bytes()
    if signer:
        verify_signature(signed, *paths[2:], signer)
    match = re.fullmatch(rb"([a-fA-F0-9]{64}) [ *][^\r\n]+\r?\n?", signed)
    if not match:
        raise FlashError("Неверный формат файла суммы")
    expected = match[1].decode("ascii").lower()
    with paths[0].open("rb") as source:
        digest = hashlib.sha256()
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
        if not source.tell() or digest.hexdigest() != expected:
            raise FlashError("SHA-256 образа не совпал")
        source.seek(0)
        yield source, expected


def verify(image, checksum, signature=None, allowed_signers=None, signer=None):
    with verified_image(image, checksum, signature, allowed_signers, signer):
        return True


def verify_signature(signed, sig_path, key_path, signer):
    try:
        subprocess.run(["ssh-keygen", "-Y", "verify", "-f", str(key_path), "-I", signer,
                        "-n", "file", "-s", str(sig_path)], input=signed, check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise FlashError("Подпись не подтверждена доверенным ключом") from exc


def skipped(path, name, size, reason):
    title = f"{path} ({name})" if name else path
    safe = "".join(c if c.isprintable() else "?" for c in title)
    print(f"{safe}, {int(size) / 1e9:.1f} ГБ. {reason}.")


def exclusion(removable, usb, system, readonly=False):
    if system:
        return "Диск занят системой, возьми другую флешку"
    if not removable:
        return "Нужен внешний съёмный диск, возьми другую флешку"
    if not usb:
        return "Диск подключён не по USB, подключи флешку по USB"
    if readonly:
        return "Диск только для чтения, сними защиту от записи"
    return ""


def linux_disks(explain=False):
    data = json.loads(run("lsblk", "--json", "--bytes", "--output",
                          "NAME,TYPE,SIZE,RM,TRAN,MODEL,SERIAL,MOUNTPOINTS,LABEL,FSTYPE,RO"))
    result = []

    def descendants(node):
        yield node
        for child in node.get("children") or []:
            yield from descendants(child)

    for item in data["blockdevices"]:
        if item.get("type") != "disk":
            continue
        removable = item.get("rm") in (1, "1")
        usb = (item.get("tran") or "").lower() == "usb"
        if not (usb or removable):
            continue
        nodes = list(descendants(item))
        mounts = [m for node in nodes for m in node.get("mountpoints") or [] if m]
        system = any(m in {"/", "/boot", "/boot/efi", "/efi", "/usr", "/var", "/home", "[SWAP]"} for m in mounts)
        if reason := exclusion(removable, usb, system, item.get("ro") in (1, "1")):
            if explain:
                skipped("/dev/" + item["name"], item.get("model"), item["size"], reason)
            continue
        content = [v for node in nodes for v in (node.get("label"), node.get("fstype")) if v]
        result.append({"path": "/dev/" + item["name"], "name": (item.get("model") or item["name"]).strip(),
                       "size": int(item["size"]), "serial": item.get("serial") or "",
                       "removable": True, "usb": True, "root": False, "mounted": bool(mounts),
                       "content": ", ".join(content + mounts) or "меток нет"})
    return result


def mac_disks(explain=False):
    info = plistlib.loads(subprocess.run(["diskutil", "list", "-plist"], check=True,
                                         capture_output=True).stdout)
    result = []
    root_info = plistlib.loads(subprocess.run(["diskutil", "info", "-plist", "/"],
        check=True, capture_output=True).stdout)
    root_id = root_info.get("DeviceIdentifier", "")
    if not root_id:
        raise FlashError("Не удалось определить системный диск")
    stores = root_info.get("APFSPhysicalStores", [])
    protected = {root_id, *(p["APFSPhysicalStore"] for p in stores)}
    if root_info.get("APFSContainerReference") and not stores:
        container = plistlib.loads(subprocess.run(["diskutil", "apfs", "list", "-plist"],
                                                  check=True, capture_output=True).stdout)
        protected.update(p["DeviceIdentifier"] for c in container["Containers"] for p in c["PhysicalStores"])
        if len(protected) == 1:
            raise FlashError("Не удалось определить носитель APFS")
    for entry in info.get("AllDisksAndPartitions", []):
        ident = entry.get("DeviceIdentifier", "")
        if not re.fullmatch(r"disk[0-9]+", ident):
            continue
        try:
            details = plistlib.loads(subprocess.run(["diskutil", "info", "-plist", ident],
                check=True, capture_output=True).stdout)
        except (OSError, subprocess.CalledProcessError):
            continue
        removable = details.get("RemovableMedia") is True
        usb = str(details.get("BusProtocol", "")).upper() == "USB"
        if not (usb or removable):
            continue
        system = any(d == ident or d.startswith(ident + "s") for d in protected)
        if reason := exclusion(removable and details.get("Internal") is False, usb, system):
            if explain:
                skipped("/dev/" + ident, details.get("MediaName"), details.get("TotalSize", 0), reason)
            continue
        parts = entry.get("Partitions", [])
        labels = [part.get("VolumeName", "") for part in parts if part.get("VolumeName")]
        result.append({"path": "/dev/" + ident, "name": details.get("MediaName", ident),
                       "size": int(details.get("TotalSize", 0)),
                       "serial": str(details.get("SerialNumber") or details.get("DeviceTreePath") or ""), "removable": True,
                       "usb": True, "root": False, "content": ", ".join(labels) or "разделы/данные"})
    return result


def disks(explain=False):
    if sys.platform == "darwin":
        return mac_disks(explain)
    if sys.platform.startswith("linux"):
        return linux_disks(explain)
    raise FlashError("Поддерживаются только Linux и macOS")


def same_disk(before, after):
    fields = ("path", "name", "size", "serial", "removable", "usb", "root", "mounted")
    return all(before.get(field) == after.get(field) for field in fields)


def write_image(image, checksum, signature, allowed_signers, signer, device,
                inventory=disks, opener=os.open, input_fn=input, stdin=None):
    if stdin is None:
        stdin = sys.stdin
    if not stdin.isatty():
        raise FlashError("Подтверждение возможно только в настоящем терминале")
    devices = inventory()
    initial = [item for item in devices if item["path"] == device]
    if len(initial) != 1:
        raise FlashError("Устройство не найдено или неоднозначно")
    selected = initial[0]
    if selected.get("root") or not selected.get("removable") or not selected.get("usb"):
        raise FlashError("Разрешён только съёмный USB диск")
    if sum(item.get("name") == selected.get("name") for item in devices) != 1:
        raise FlashError("Названия дисков совпадают, безопасно подтвердить выбор нельзя")
    if not selected.get("serial") or not selected["name"] or not selected["name"].isprintable():
        raise FlashError("Нет надёжного идентификатора флешки")
    if selected.get("mounted"):
        raise FlashError(BUSY)
    before = Path(device).stat()
    if not signer:
        print(UNSIGNED)
    print(f"Всё сотрётся! Диск: {selected['name']} ({selected['size']} байт), устройство {device}")
    if input_fn(f"Для записи набери название диска {selected['name']}: ") != selected["name"]:
        raise FlashError("Название не совпало, запись отменена")
    with verified_image(image, checksum, signature, allowed_signers, signer) as (image_file, expected):
        if os.fstat(image_file.fileno()).st_size > selected["size"]:
            raise FlashError("Образ больше флешки")

        def recheck():
            devices = inventory()
            matches = [item for item in devices if item["name"] == selected["name"]]
            if (len(matches) != 1 or not same_disk(selected, matches[0])
                    or not os.path.samestat(before, Path(device).stat())):
                raise FlashError("Флешка изменилась. Начни заново.")

        recheck()
        if sys.platform == "darwin":
            try:
                run("diskutil", "unmountDisk", device)
            except FlashError as exc:
                raise FlashError(BUSY) from exc
            recheck()
        try:
            flags = os.O_RDWR | os.O_NOFOLLOW
            if sys.platform.startswith("linux"):
                flags |= os.O_EXCL
            fd = opener(device, flags)
        except OSError as exc:
            if exc.errno == errno.EBUSY:
                raise FlashError(BUSY) from exc
            raise FlashError("Не удалось открыть флешку для записи. Проверь права доступа.") from exc
        with os.fdopen(fd, "r+b", closefd=True) as disk:
            opened = os.fstat(disk.fileno())
            try:
                current_stat = Path(device).stat()
            except OSError as exc:
                raise FlashError("Устройство исчезло после открытия") from exc
            if not (os.path.samestat(before, opened) and os.path.samestat(opened, current_stat) and stat_is_device(opened)):
                raise FlashError("Открытое устройство не совпадает с выбранной флешкой")
            recheck()
            disk.seek(0)
            while chunk := image_file.read(1024 * 1024):
                count = disk.write(chunk)
                if count != len(chunk):
                    raise FlashError("Запись оборвалась")
            disk.flush()
            os.fsync(disk.fileno())
            try:
                if sys.platform == "darwin":
                    fcntl.fcntl(fd, getattr(fcntl, "F_NOCACHE", 48), 1)
                elif sys.platform.startswith("linux"):
                    fcntl.ioctl(fd, 0x1261)  # BLKFLSBUF
                else:
                    raise FlashError(UNVERIFIED)
            except OSError as exc:
                raise FlashError(UNVERIFIED) from exc
            remaining = image_file.tell()
            disk.seek(0)
            digest = hashlib.sha256()
            while remaining > 0:
                chunk = disk.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise FlashError("Чтение оборвалось")
                if len(chunk) > remaining:
                    raise FlashError("Прочитано больше данных, чем осталось в образе")
                digest.update(chunk)
                remaining -= len(chunk)
            if digest.hexdigest() != expected:
                raise FlashError("Проверка после записи не совпала")
    print("Запись завершена, прочитанные данные совпали с образом.")


def stat_is_device(info):
    import stat

    return stat.S_ISBLK(info.st_mode) or stat.S_ISCHR(info.st_mode)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Проверить ISO и записать его на USB")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list", help="показать съёмные USB диски")
    for action in ("check", "write"):
        command = sub.add_parser(action)
        command.add_argument("--image", required=True, help="путь к файлу ISO")
        command.add_argument("--checksum", required=True, help="файл суммы SHA-256")
        command.add_argument("--signature", help="подпись ssh-keygen, если она есть в выпуске")
        command.add_argument("--allowed-signers", help="доверенный открытый ключ")
        command.add_argument("--signer", help="имя подписанта")
        if action == "write":
            command.add_argument("--device", required=True, help="устройство из команды list")
    args = parser.parse_args(argv)
    try:
        if args.action == "list":
            found = disks(explain=True)
            for disk in found:
                if not disk["serial"]:
                    skipped(disk["path"], disk["name"], disk["size"], "Нет серийного номера, возьми другую флешку")
                    continue
                print(f"{disk['path']} | {disk['name']} | {disk['size']} байт | {disk['content']}")
            if not any(d["serial"] for d in found):
                print("Подходящих флешек нет. Подключи съёмную флешку по USB.")
        elif args.action == "check":
            verify(args.image, args.checksum, args.signature, args.allowed_signers, args.signer)
            print("Подпись и SHA-256 совпали." if args.signer else f"SHA-256 совпал. {UNSIGNED}")
        else:
            write_image(args.image, args.checksum, args.signature, args.allowed_signers,
                        args.signer, args.device)
        return 0
    except (FlashError, OSError, ValueError, KeyError, EOFError, subprocess.CalledProcessError) as exc:
        print(f"ОТКАЗ: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
