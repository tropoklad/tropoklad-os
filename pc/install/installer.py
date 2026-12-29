#!/usr/bin/python3 -I
"""Установка рядом с Windows на GPT из Live-образа Тропоклад PC."""

import contextlib
import fcntl
import getpass
import hashlib
import json
import os
import re
import shutil
import subprocess as sp
import sys
import tempfile
import time
from pathlib import Path

from layout import ESP_MIB, ESP_TYPE, GIB, MIB, MIN, Unsafe, gaps, part_number, plan, require, verify_after

SOURCE = Path("/run/archiso/airootfs")
UEFI = Path("/sys/firmware/efi").is_dir()
ENV = dict(os.environ, LC_ALL="C.UTF-8", PATH="/usr/local/sbin:/usr/local/bin:/usr/bin", NO_COLOR="1")
NO_SPACE = """Не найдено достаточно неразмеченного места. Установщик не уменьшает существующие разделы.
В Windows откройте «Управление дисками» (diskmgmt.msc), выберите том и «Сжать том».
Оставьте от 24 ГиБ нераспределённого пространства, без нового тома. Затем снова загрузите флешку через UEFI."""


def run(*cmd, stdin=None, optional=False, quiet=False):
    p = sp.run(
        list(map(str, cmd)),
        input=stdin,
        stdout=sp.PIPE if quiet else None,
        stderr=sp.PIPE if quiet else None,
        env=ENV,
        text=True,
        errors="replace",
    )
    if p.returncode and not optional:
        raise Unsafe(f"Ошибка при выполнении {cmd[0]} ({p.returncode}). " + ((p.stderr or "")[-320:]).strip())
    return p.stdout.strip() if quiet and not p.returncode else "" if quiet else p.returncode


def out(*cmd, optional=False):
    return run(*cmd, quiet=True, optional=optional)


def clean(text):
    return "".join(c for c in str(text or "").strip() if c.isprintable())[:100]


def size(n):
    return f"{n / GIB:.1f} ГиБ" if n >= GIB else f"{n / MIB:.0f} МиБ"


def step(s):
    print("\n  ▸ " + s, flush=True)


def source_ok():
    require(os.geteuid() == 0, "Для установки наберите sudo tropo-install.")
    require(
        SOURCE.is_mount() and out("findmnt", "-no", "FSTYPE", SOURCE) == "squashfs", "Запустите установщик с загрузочной флешки."
    )
    require(
        all((SOURCE / f).is_file() for f in ("etc/tropoklad/edition", "etc/tropoklad/login.toml", "etc/tropoklad/greetd.pam")),
        "Нужен подготовленный Live-образ Тропоклад PC.",
    )
    for tool in (
        "sfdisk",
        "sgdisk",
        "btrfs",
        "mkfs.btrfs",
        "mkfs.fat",
        "rsync",
        "arch-chroot",
        "genfstab",
        "blkid",
        "efibootmgr",
    ):
        require(shutil.which(tool), f"Нет необходимой команды {tool}.")


def disks():
    data = json.loads(
        out(
            "lsblk",
            "--tree",
            "-b",
            "-J",
            "-p",
            "-o",
            "PATH,KNAME,TYPE,PARTTYPE,PARTUUID,SIZE,FSTYPE,PTTYPE,MODEL,SERIAL,LABEL,LOG-SEC,RO,RM,MOUNTPOINTS",
        )
    )
    result = []
    for d in data["blockdevices"]:
        if (
            d["type"] != "disk"
            or d["ro"]
            or not re.fullmatch(r"/dev/(?:[sv]d[a-z]+|xvd[a-z]+|nvme[0-9]+n[0-9]+|mmcblk[0-9]+)", d["path"])
        ):
            continue
        reason = ""
        if d["size"] < MIN * GIB:
            reason = "меньше минимального размера"
        if d["fstype"] in ("linux_raid_member", "crypto_LUKS", "LVM2_member", "zfs_member", "mpath_member"):
            reason = "часть другого хранилища"
        for part in [d, *d.get("children", [])]:
            if any(part["mountpoints"] or []) or (part != d and part.get("children")):
                reason = "устройство занято"
            if part != d and part["type"] != "part":
                reason = "необычное устройство"
            holders = Path("/sys/class/block") / Path(part["path"]).name / "holders"
            if holders.is_dir() and any(holders.iterdir()):
                reason = "устройство используется"
            if part.get("ro"):
                reason = "есть раздел только для чтения"
        d["reason"] = reason
        d["seq"] = out("blockdev", "--getdiskseq", d["path"], optional=True)
        result.append(d)
    return result


def raw_table(d):
    if not d.get("pttype"):
        return None
    return json.loads(out("sfdisk", "--json", d["path"]))["partitiontable"]


def inventory(d):
    table = raw_table(d)
    pristine = not (
        table or d.get("fstype") or d.get("children") or json.loads(out("wipefs", "-n", "-J", d["path"])).get("signatures")
    )
    return table, pristine


def fingerprint(d, table):
    identities = sorted((p["path"], p["size"], p.get("partuuid"), p.get("fstype")) for p in d.get("children", []))
    raw = (d["path"], d["size"], d["log-sec"], d.get("serial"), d.get("seq"), d.get("pttype"), d.get("fstype"), table, identities)
    return hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest()


def describe(d):
    return "   ".join(
        filter(
            None,
            [
                d["path"],
                clean(d["model"]),
                size(d["size"]),
                clean(d["serial"]),
                (d["pttype"] or "без разметки").upper(),
                "съёмный" if d["rm"] else "",
                d.get("reason"),
            ],
        )
    )


def info(p):
    return "   ".join(filter(None, [p["path"], clean(p.get("label")), p["fstype"] or "—", size(p["size"])]))


def same_disk(d, tag):
    now = next((x for x in disks() if x["path"] == d["path"]), None)
    require(now is not None and not now["reason"], "Устройство занято или отключено.")
    table = raw_table(now)
    require(tag == fingerprint(now, table), "Диск или его разметка изменились. Составьте новый план.")
    return now


def candidates(d, table, pristine, mode):
    require(mode == "alongside" and not pristine, "Нужен существующий диск GPT.")
    require(UEFI, "Существующий диск можно дополнить при загрузке флешки через UEFI.")
    require(table and table.get("label") == "gpt", "Совместная установка поддерживает GPT. Текущий диск не изменён.")
    require(
        out("sfdisk", "--verify", d["path"], optional=True)
        or run("sfdisk", "--verify", d["path"], quiet=False, optional=True) == 0,
        "Сначала проверьте состояние таблицы GPT.",
    )
    require("No problems found" in out("sgdisk", "--verify", d["path"]), "Проверка GPT не пройдена. Запись заблокирована.")
    esps = []
    for p in d.get("children", []):
        kind = (p["parttype"] or "").lower()
        if kind == ESP_TYPE and p["fstype"] == "vfat":
            esps.append(p)
    return esps, gaps(d["size"], d["log-sec"], table)


def available(box, esp):
    return (box.size - (0 if esp else ESP_MIB * MIB)) // GIB


def title(box):
    return f"с {box.start * box.unit / GIB:.2f} до {box.stop * box.unit / GIB:.2f} ГиБ    свободно {size(box.size)}"


def select(prompt, items):
    require(items, "Нечего выбрать.")
    print("\n" + prompt)
    for i, desc in enumerate(items, 1):
        print(f"   {i:>2}. {desc}")
    while True:
        reply = input("  Номер или q для выхода  › ").strip()
        if reply.lower() in ("q", "й", "exit"):
            raise KeyboardInterrupt
        if reply.isascii() and reply.isdigit() and 1 <= int(reply) <= len(items):
            return int(reply) - 1
        print("  Укажите один из номеров.")


def pick(devices):
    usable = [d for d in devices if not d["reason"]]
    require(usable, "Подходящих дисков нет. Отключите занятые разделы и повторите.")
    d = usable[select("На какой диск установить?", [describe(d) for d in usable])]
    table, pristine = inventory(d)
    for p in d.get("children", []):
        print("        " + info(p))
    mode = "alongside"
    esps, ranges = candidates(d, table, pristine, mode)
    esp = existing = ""
    if esps:
        entries = ["Сохранить без форматирования    " + info(p) for p in esps]
        entries.append("Создать новый EFI в свободной области (512 МиБ)")
        index = select("Раздел загрузчика EFI", entries)
        if index < len(esps):
            esp = esps[index]["path"]
    ranges = [r for r in ranges if available(r, esp) >= MIN]
    require(ranges, NO_SPACE)
    extent = ranges[select("В какой области создать систему?", [title(r) for r in ranges])]
    mx = available(extent, esp)
    while True:
        val = input(f"  Размер Тропоклада в ГиБ ({MIN}…{mx}, Enter = {min(mx, 64)})  › ").strip() or str(min(mx, 64))
        if val.lower() == "q":
            raise KeyboardInterrupt
        if val.isascii() and val.isdigit() and MIN <= int(val) <= mx:
            amount = int(val) * GIB
            break
    print("  Останется неразмеченным в этой области   " + size(mx * GIB - amount))
    target = plan(d["path"], d["size"], d["log-sec"], table, mode, UEFI, extent, amount, esp, existing, pristine)
    return d, fingerprint(d, table), target


@contextlib.contextmanager
def empty_folder(prefix, parent):
    # Never recursively clean a mount point, including on an error path.
    Path(parent).mkdir(parents=True, exist_ok=True)
    name = tempfile.mkdtemp(prefix=prefix, dir=parent)
    try:
        yield name
    finally:
        with contextlib.suppress(OSError):
            Path(name).rmdir()


@contextlib.contextmanager
def efivol(device):
    with empty_folder("tropo-efi-", "/run") as temp:
        run("mount", "-t", "vfat", "-o", "ro,nodev,nosuid,noexec,umask=0077", device, temp)
        try:
            yield Path(temp)
        finally:
            run("umount", temp)


def esp_preflight(target):
    if target.fresh_esp:
        return
    with efivol(target.esp) as folder:
        require(
            not (folder / "EFI/Tropoklad").exists(),
            "На этом EFI уже есть Tropoklad. Выберите новый EFI, чтобы сохранить прежний загрузчик.",
        )
        require(shutil.disk_usage(folder).free > 16 * MIB, "На EFI нужно 16 МиБ свободного места. Выберите новый раздел EFI.")


def windows_loaders():
    # Only FAT EFI volumes, mounted read-only. Never mount a Windows data or BitLocker volume.
    options = []
    for disk in disks():
        for part in disk.get("children", []):
            if (part.get("parttype") or "").lower() != ESP_TYPE or part.get("fstype") != "vfat" or any(part["mountpoints"] or []):
                continue
            uuid = out("blkid", "-s", "UUID", "-o", "value", part["path"], optional=True)
            if not re.fullmatch(r"[a-fA-F0-9]{4}-[a-fA-F0-9]{4}", uuid):
                continue
            try:
                with efivol(part["path"]) as p:
                    if (p / "EFI/Microsoft/Boot/bootmgfw.efi").is_file():
                        options.append(("Windows Boot Manager", uuid, "/EFI/Microsoft/Boot/bootmgfw.efi"))
            except Unsafe:
                print("  Не прочитан EFI " + part["path"] + ". Его загрузчик доступен из меню прошивки.")
    return options


def prepare(d, tag, target):
    # No disk-writing command occurs before final identity and occupied-sector checks.
    current = same_disk(d, tag)
    require(target.disk == current["path"] and current["log-sec"] == target.unit, "Выбранный диск изменился.")
    table = raw_table(current)
    require(table and table.get("id"), "Нет идентификатора GPT.")
    original_id = table["id"]
    efi, free = candidates(current, table, False, target.mode)
    esp = "" if target.fresh_esp else target.esp
    require(not esp or any(p["path"] == esp for p in efi), "EFI недоступен.")
    require(target.additions, "Нужен новый раздел Linux.")
    extent = next((r for r in free if r.start == target.additions[0].space.start), None)
    rebuilt = plan(
        target.disk, current["size"], target.unit, table, target.mode, UEFI, extent, target.additions[-1].space.size, esp
    )
    require(rebuilt == target, "План разметки изменился. Запись отменена.")
    backup = Path("/run/tropoklad-layout")
    backup.mkdir(mode=0o700, exist_ok=True)
    run("sgdisk", "--backup=" + str(backup / "original.gpt"), target.disk, quiet=True)
    if target.additions:
        args = ["sgdisk", "--set-alignment=1"]
        for p in target.additions:
            code = {"EFI": "ef00", "Linux": "8304"}[p.role]
            args.extend(
                [
                    f"--new={p.number}:{p.space.start}:{p.space.stop - 1}",
                    f"--typecode={p.number}:{code}",
                    f"--change-name={p.number}:Tropoklad-{p.role}",
                ]
            )
        run(*args, target.disk)
        run("partprobe", target.disk)
        run("udevadm", "settle", "--timeout=20")
    table = json.loads(out("sfdisk", "--json", target.disk))["partitiontable"]
    require(table.get("id") == original_id, "Идентификатор GPT изменился.")
    verify_after(target, table)
    for dev in [target.root, target.esp]:
        path = Path(dev)
        require(path.is_block_device() and not path.is_symlink(), "Не вижу новый раздел " + dev)
        actual = out("lsblk", "-dnpo", "PKNAME", dev)
        require(actual == target.disk, "Изменилось имя устройства.")
        row = next(p for p in table["partitions"] if p["node"] == dev)
        require(int(out("blockdev", "--getsize64", dev)) == row["size"] * target.unit, "Ядро не перечитало таблицу.")
        block = Path("/sys/class/block") / path.name
        require(int((block / "start").read_text()) * 512 == row["start"] * target.unit, "Адрес раздела изменился.")
        require(not any((block / "holders").iterdir()), "Раздел уже используется другим хранилищем.")
        require(not out("lsblk", "-dno", "MOUNTPOINTS", dev), "Раздел уже используется.")
    run("mkfs.btrfs", "-f", "-L", "Tropoklad", target.root)
    if target.fresh_esp:
        run("mkfs.fat", "-F", "32", "-n", "TROPO_EFI", target.esp)
    run("udevadm", "settle", "--timeout=20")


SUBVOLS = {
    "@": "",
    "@home": "home",
    "@snapshots": ".snapshots",
    "@log": "var/log",
    "@pkg": "var/cache/pacman/pkg",
    "@models": "var/lib/ollama",
    "@tropo": "var/lib/tropo",
}


def volumes(mnt, t):
    run("mount", t.root, mnt)
    for sub in SUBVOLS:
        run("btrfs", "subvolume", "create", mnt / sub, quiet=True)
    run("umount", mnt)
    for sub, folder in SUBVOLS.items():
        run("mount", "--mkdir", "-o", f"noatime,compress=zstd:1,subvol={sub}", t.root, mnt / folder)
    (mnt / ".snapshots").chmod(0o750)
    run("mount", "--mkdir", "-t", "vfat", "-o", "umask=0077,nodev,nosuid,noexec", t.esp, mnt / "efi")


def setline(path, key, value):
    text = path.read_text()
    line = key + "=" + value
    if re.search("^" + key + "=", text, re.M):
        text = re.sub("^" + key + "=.*", line, text, flags=re.M)
    else:
        text += "\n" + line + "\n"
    path.write_text(text)


def configure(mnt, t, password, copy_net, other):
    def sysrun(*args, **kw):
        return run("arch-chroot", mnt, *args, **kw)

    etc = mnt / "etc"
    (etc / "pam.d/systemd-user").unlink(missing_ok=True)
    shutil.copyfile(etc / "tropoklad/greetd.pam", etc / "pam.d/greetd")
    shutil.copyfile(etc / "tropoklad/login.toml", etc / "greetd/config.toml")
    (mnt / "usr/share/applications/tropoklad-install.desktop").unlink(missing_ok=True)
    for name in ("machine-id", "ssh/ssh_host_ed25519_key", "ssh/ssh_host_rsa_key"):
        require(
            not (etc / name).exists() or not (etc / name).stat().st_size, "В исходный образ попали данные текущего компьютера."
        )
    (etc / "machine-id").write_text("")
    if copy_net:
        for path in Path("/etc/NetworkManager/system-connections").glob("*.nmconnection"):
            if path.is_file() and not path.is_symlink() and path.stat().st_uid == 0:
                dst = etc / "NetworkManager/system-connections" / path.name
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, dst)
                dst.chmod(0o600)
    fstab = out("genfstab", "-U", mnt)
    fstab = re.sub(r",?subvolid=[0-9]+", "", fstab)
    require("subvol=/@" in fstab or "subvol=@" in fstab, "Не удалось определить корневой раздел Btrfs.")
    (etc / "fstab").write_text(fstab + "\n")
    sysrun("chpasswd", stdin="tropo:" + password + "\n", quiet=True)
    sysrun("chage", "-d", time.strftime("%Y-%m-%d", time.gmtime()), "tropo")
    sysrun("passwd", "-l", "root", quiet=True)
    snap = etc / "snapper/configs/root"
    snap.parent.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(mnt / "usr/share/snapper/config-templates/default", snap)
    snap.chmod(0o640)
    setline(snap, "TIMELINE_CREATE", '"no"')
    setline(snap, "EMPTY_PRE_POST_CLEANUP", '"no"')
    setline(etc / "conf.d/snapper", "SNAPPER_CONFIGS", '"root"')
    setline(etc / "default/grub-btrfs/config", "GRUB_BTRFS_TITLE_FORMAT", '("date" "snapshot" "description")')
    setline(etc / "default/grub-btrfs/config", "GRUB_BTRFS_SUBMENUNAME", '"Tropoklad snapshots"')
    setline(etc / "default/grub-btrfs/config", "GRUB_BTRFS_LIMIT", '"20"')
    config = etc / "default/grub"
    setline(config, "GRUB_DISTRIBUTOR", '"Tropoklad OS"')
    setline(config, "GRUB_TIMEOUT", "10")
    setline(config, "GRUB_BACKGROUND", '"/usr/share/tropo/grub.png"')
    setline(config, "GRUB_COLOR_NORMAL", '"light-green/black"')
    setline(config, "GRUB_COLOR_HIGHLIGHT", '"black/light-green"')
    setline(config, "GRUB_DISABLE_OS_PROBER", "true")
    setline(config, "GRUB_DISABLE_BOOTNEXT", "true")
    if other:
        custom = etc / "grub.d/12_tropoklad_other"
        text = "#!/bin/sh\ncat <<'EOF'\nif [ \"$grub_platform\" = efi ]; then\n"
        for title, uuid, path in other:
            text += f"""menuentry '{title}' {{
  insmod part_gpt
  insmod fat
  insmod chain
  search --no-floppy --fs-uuid --set=root {uuid}
  chainloader {path}
}}
"""
        custom.write_text(text + "fi\nEOF\n")
        custom.chmod(0o755)
    step("Включаю службы, снимки и восстановление")
    sysrun(
        "systemctl",
        "enable",
        "grub-btrfsd",
        "snapper-cleanup.timer",
        "fstrim.timer",
        "tropo-crew.service",
        "tropo-crew.path",
        "tropo-night.timer",
        "tropo-daily.timer",
        "tropo-finds.timer",
        "tropo-keyring.service",
    )
    step("Готовлю ядро и драйверы")
    mk = etc / "mkinitcpio.conf.d/80-tropoklad.conf"
    mk.parent.mkdir(exist_ok=True, parents=True)
    mk.write_text(
        "HOOKS=(base udev autodetect microcode modconf kms keyboard keymap consolefont block filesystems fsck "
        'grub-btrfs-overlayfs)\nCOMPRESSION="zstd"\nCOMPRESSION_OPTIONS=(-3 -T2)\n'
    )
    sysrun("mkinitcpio", "-P")
    step("Устанавливаю загрузчик и меню выбора системы")
    sysrun("grub-install", "--target=x86_64-efi", "--efi-directory=/efi", "--bootloader-id=Tropoklad", "--no-nvram")
    if t.fresh_esp:
        sysrun("grub-install", "--target=x86_64-efi", "--efi-directory=/efi", "--removable", "--no-nvram")
    sysrun("grub-mkconfig", "-o", "/boot/grub/grub.cfg")
    sysrun("snapper", "--no-dbus", "-c", "root", "create", "--description", "clean install", "--userdata", "important=yes")
    sysrun("grub-mkconfig", "-o", "/boot/grub/grub.cfg")
    sysrun("grub-script-check", "/boot/grub/grub.cfg")
    for path in ("boot/vmlinuz-linux", "boot/initramfs-linux.img", "boot/grub/grub.cfg", "efi/EFI/Tropoklad/grubx64.efi"):
        require((mnt / path).is_file() and (mnt / path).stat().st_size > 0, "Не установлен " + path)
    if t.uefi:
        result = run(
            "efibootmgr",
            "-c",
            "-d",
            t.disk,
            "-p",
            str(part_number(t.disk, t.esp)),
            "-L",
            "Tropoklad OS",
            "-l",
            r"\EFI\Tropoklad\grubx64.efi",
            optional=True,
        )
        if result:
            print("  Прошивка не добавила пункт загрузки. Укажите EFI/Tropoklad/grubx64.efi в меню UEFI.")
    if other:
        print("  В меню добавлены " + " • ".join(row[0] for row in other))


def give_password():
    while True:
        password = getpass.getpass("  Новый пароль пользователя tropo  › ")
        if not valid_password(password):
            print("  Нужно 12–96 символов. Без двоеточия, управляющих символов и пробелов по краям.")
        elif password == getpass.getpass("  Повторите пароль  › "):
            return password
        else:
            print("  Пароли не совпадают.")


def valid_password(s):
    return 12 <= len(s) <= 96 and s == s.strip() and s.isprintable() and ":" not in s and len(s.encode()) <= 192


def install(d, tag, t, password, copy_net, confirmation):
    source_ok()
    require(valid_password(password), "Нужен новый пароль.")
    require(confirmation == t.confirmation, "Подтверждение не совпало.")
    with Path("/run/tropoklad-install.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Unsafe("Установка уже выполняется в другом окне.") from None
        _install(d, tag, t, password, copy_net)


def _install(d, tag, t, password, copy_net):
    others = windows_loaders()
    esp_preflight(t)
    step("Проверяю разметку и создаю разделы")
    prepare(d, tag, t)
    with empty_folder("tropo-install-", "/mnt") as name:
        mnt = Path(name)
        try:
            step("Создаю Btrfs и подтома")
            volumes(mnt, t)
            step("Копирую систему с флешки. Доступ к сети не требуется.")
            run(
                "rsync",
                "-aHAXx",
                "--numeric-ids",
                "--exclude=/dev/*",
                "--exclude=/proc/*",
                "--exclude=/sys/*",
                "--exclude=/run/*",
                "--exclude=/tmp/*",
                "--exclude=/efi",
                "--exclude=/boot/efi",
                str(SOURCE) + "/",
                str(mnt) + "/",
            )
            configure(mnt, t, password, copy_net, others)
            run("sync")
        finally:
            if mnt.is_mount():
                run("umount", "-R", mnt)
    print("\n  Готово. Извлеките флешку после завершения работы. Для входа используйте tropo и новый пароль.")


def main(args):
    if args == ["--graphical"]:
        from wizard import launch

        return launch()
    if args in (["--help"], ["-h"]):
        print(
            "sudo tropo-install [--check | --plan]\n"
            "--check проверяет среду и показывает диски. --plan показывает план без записи."
        )
        return 0
    require(args in ([], ["--check"], ["--plan"]), "Неизвестный параметр. Посмотрите tropo-install --help.")
    source_ok()
    edition = (SOURCE / "etc/tropoklad/edition").read_text().strip()
    print(f"\n  Т Р О П О К Л А Д    /    {edition.upper()}    ·    " + ("UEFI" if UEFI else "BIOS"))
    devices = disks()
    if args == ["--check"]:
        for d in devices:
            print("  " + describe(d))
            for p in d.get("children", []):
                print("    " + info(p))
        ok = any(not d["reason"] for d in devices)
        print("  Проверка пройдена." if ok else "  Нет подходящего незанятого диска.")
        return 0 if ok else 2
    require(sys.stdin.isatty(), "Установщик требует интерактивного терминала.")
    print("  Перед разметкой сохраните резервную копию данных и ключ восстановления BitLocker.")
    selected, tag, t = pick(devices)
    esp_preflight(t)
    step("План")
    print("\n".join("    " + row for row in t.summary()))
    if args == ["--plan"]:
        print("  Это предварительный просмотр. На диск ничего не записано.")
        return 0
    copy_net = False
    if any(Path("/etc/NetworkManager/system-connections").glob("*.nmconnection")):
        copy_net = input("  Сохранить настройки сети, включая пароли Wi-Fi? [y/N]  › ").lower() in ("y", "да", "д")
    password = give_password()
    print("\n  Другие системы станут доступны из GRUB или меню загрузки UEFI.")
    print("  Для подтверждения введите в точности   " + t.confirmation)
    answer = input("  › ").strip()
    require(answer == t.confirmation, "Установка отменена до записи.")
    install(selected, tag, t, password, copy_net, answer)
    return 0


def entry():
    try:
        return main(sys.argv[1:])
    except KeyboardInterrupt:
        print("\n  Прервано.")
        return 130
    except (OSError, ValueError, EOFError, KeyError) as e:
        print("\n  Установка остановлена. " + str(e), file=sys.stderr)
        return 2
