"""Что агенту можно делать. Всё остальное ему недоступно.

Нейросеть не получает командную строку. Она выбирает действие из этого списка, а код ниже
проверяет каждое значение. Действия двух видов: посмотреть (change=False) и поменять
(change=True). Менять сам, без человека, агент может только там, где auto=True.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import stat
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import codex, fetch, games, look, pacnew, post, programs, selfupdate, session, snap, upgrade
from .base import DIAGNOSTIC_LIMIT, LIB, Done, Hidden, Refused, TropoError, Unclear, diagnostic_output, sh, write_atomic
from .health import failed_units, has_route

Args = dict[str, str]
LIMIT = 4000
BASES = Path("/var/lib/pacman")


@dataclass
class Result:
    ok: bool
    out: str
    later: bool = False                        # записано, но подействует только после перезагрузки
    reboot_safe: bool = True                   # False: после перезагрузки может пропасть драйвер или загрузка
    saved_only: bool = False                   # запись проверена, действие ещё нет


@dataclass(frozen=True)
class Action:
    name: str
    help: str                                  # для нейросети, по-английски
    params: tuple[str, ...]
    check: Callable[[Args], Args]
    run: Callable[[Args], Result]
    say: str = ""                              # для человека, по-русски
    change: bool = False
    auto: bool = False
    menu: bool = True                          # предлагать ли местной нейросети


def _cut(text: str) -> str:
    text = text.strip()
    return text if len(text) <= LIMIT else text[:LIMIT // 2] + "\n…\n" + text[-LIMIT // 2:]


def _res(d: Done) -> Result:
    return Result(d.ok, _cut(d.out) or ("ok" if d.ok else f"код {d.code}"))


# ---------- проверки значений ----------

UNIT = re.compile(r"[A-Za-z0-9][A-Za-z0-9:_.\\@-]{0,120}\.(service|socket|timer|path|mount|target)")
MASKED = re.compile(r"Unit (?:\S*/)?([^\s/]+) is masked")
PACKAGE = programs.PACKAGE

# Без этих служб человек теряет сеть или сам откат. Их не останавливаем и не выключаем. Службы сеанса перечислены в session.
KEEP_UNITS = ("systemd-", "tropo", "snapper", "grub-btrfsd")
KEEP_PACKAGES = {
    "base", "linux", "linux-firmware", "systemd", "glibc", "pacman", "bash", "sudo", "grub", "btrfs-progs",
    "snapper", "snap-pac", "grub-btrfs", "mkinitcpio", "networkmanager", "python", "tropoklad", "filesystem",
}

# Что можно читать и править. Доступ, пароли, загрузка и границы самого агента закрыты.
OPEN_DIRS = ("/etc/", "/usr/lib/systemd/", "/usr/share/tropo/")
CLOSED = re.compile(
    r"^/etc/(shadow|gshadow|passwd|group|subuid|subgid|sudoers|sudo\.conf|doas|pam\.d|security|ssh|ssl|"
    r"ca-certificates|crypttab|fstab|tropo|pacman\.d/gnupg|NetworkManager/system-connections|"
    r"wireguard|openvpn|polkit-1|default/grub|mkinitcpio|profile|ld\.so|cron|snapper|iwd|"
    r"systemd/system/tropo|systemd/system\.control|environment|bash|zsh|fish|xdg/autostart|"
    # Вход: окно входа, учётные записи и то, что запускается вместе с сеансом.
    r"plasmalogin|sddm|lightdm|gdm|greetd|login|nologin|securetty|shells|userdb|default/useradd|skel|pam\.conf|sudo[-_]|"
    r"xprofile|csh|X11/(xinit|Xsession)|xdg/(plasma-workspace|Xwayland-session|kscreenlocker)|"
    # Загрузка: меню, ядро и его образ, диски, прошивка.
    r"grub|kernel/|loader|dracut|booster|initcpio|depmod|cryptsetup-keys|credstore|veritytab|integritytab|repart|lvm|mdadm|"
    r"machine-id|fwupd|pki|"
    # Пароли сетей и снимки вокруг pacman.
    r"ppp|wpa_supplicant|snap-pac|conf\.d/snapper)|"
    r"(secret|password|token|credential|private|\.key$|\.pem$|\.psk$)", re.IGNORECASE)

# Писать можно только сюда, и только знакомые строки: справа перечислены все, что проходят. Строка попадает в список, когда по
# man и исходнику видно, что это настройка: не запускает программу, не раздаёт права, не пишет в чужой файл и не выключает
# системный журнал. Остальное в /etc можно прочитать и вернуть из снимка, а новое пишет Codex или человек.
OTHERS = "Попроси об этом Codex или поправь файл своими руками"
CONF = r"[\w@.+-]+\.conf"
# Разделы настроек звука. Рядом с ними бывает context.exec, он запускает программу.
SOUND = re.compile(r"(context|stream|monitor\.(alsa|bluez))\.properties|(stream|pulse|node|device|monitor\.(alsa|bluez))\.rules|"
                   r"wireplumber\.settings")
# Имена внутри разделов. Здесь нет путей, библиотек и api.alsa.path: по нему ALSA пишет звук в любой названный файл.
SOUND_KEY = re.compile(
    r"matches|actions|update-props|quirks|"
    r"default\.clock\.(rate|allowed-rates|quantum|(min|max)-quantum|quantum-(limit|floor))|"
    r"audio\.(rate|channels|format|position|layout|allowed-rates)|"
    r"node\.(name|nick|description|latency|disabled|rate|(lock|force)-(quantum|rate)|(pause|suspend)-on-idle)|"
    r"device\.(name|nick|description|profile|disabled)|priority\.(driver|session)|session\.suspend-timeout-seconds|"
    r"stream\.dont-remix|latency\.internal\.(rate|ns)|(api\.)?alsa\.use-(acp|ucm)|"
    r"api\.alsa\.(period-(size|num)|headroom|start-delay|disable-(mmap|batch|tsched|mixer-path)|soft-mixer|ignore-dB|use-chmap|"
    r"multi-rate)|resample\.(quality|disable)|dither\.(noise|method)|monitor\.channel-volumes|"
    r"channelmix\.(disable|max-volume|normalize|lock-volumes|mix-lfe|upmix|upmix-method|(lfe|fc)-cutoff|rear-delay|stereo-widen|"
    r"hilbert-taps)|"
    r"bluez5\.(roles|codecs|default\.(rate|channels)|hfphsp-backend|enable-(sbc-xq|msbc|hw-volume)|hw-volume|auto-connect|"
    r"a2dp\.(ldac\.quality|aac\.bitratemode)|dummy-avrcp-player)|"
    r"pulse\.((min|default)\.(req|frag)|default\.tlength|min\.quantum|idle\.timeout)|"
    r"bluetooth\.(use-persistent-storage|autoswitch-(to-headset-profile|(switch|restore)-timeout)|profile-preference)|"
    r"device\.(restore-(profile|routes)|routes\.(default-(sink|source)-volume|mute-on-(alsa|bluetooth)-playback-removed))|"
    r"linking\.(allow-moving-streams|follow-default-target|pause-playback)|node\.(restore-default-targets|features\.audio\.mono|"
    r"stream\.(restore-(props|target)|default-(playback|capture)-volume))")
WORD = r"[\w.,:@+-]*"
SLEEP = r"suspend|hibernate|hybrid-sleep|suspend-then-hibernate|sleep"


def _keys(section: str, keys: str) -> str:
    return rf"\[{section}\]|({keys})[ \t]*=[^\\]*"


SETTINGS: dict[str, str | re.Pattern[str]] = {
    # ForwardTo* и TTYPath уводят журнал в другое место, Storage=none, MaxLevel* и RateLimit* его глушат.
    rf"systemd/journald\.conf(\.d/{CONF})?": _keys("Journal",
        r"(System|Runtime)(MaxUse|KeepFree|MaxFileSize|MaxFiles)|MaxFileSec|MaxRetentionSec|SyncIntervalSec|Compress|"
        r"Storage(?=[ \t]*=[ \t]*(auto|persistent|volatile)$)"),
    # factory-reset стирает систему, kexec грузит другое ядро мимо меню. Остальные ключи закрывают вход и завершают сеансы.
    rf"systemd/logind\.conf(\.d/{CONF})?": _keys("Login",
        r"(Handle((Power|Reboot|Suspend|Hibernate)Key(LongPress)?|LidSwitch(ExternalPower|Docked)?)"
        rf"(?=[ \t]*=[ \t]*(ignore|lock|poweroff|reboot|halt|{SLEEP})$))|IdleAction(?=[ \t]*=[ \t]*(ignore|lock|{SLEEP})$)|"
        r"(Power|Reboot|Suspend|Hibernate)KeyIgnoreInhibited|LidSwitchIgnoreInhibited|IdleActionSec|InhibitDelayMaxSec|"
        r"HoldoffTimeoutSec|SleepOperation"),
    rf"systemd/sleep\.conf(\.d/{CONF})?": _keys("Sleep",
        r"Allow(Suspend|Hibernation|HybridSleep|SuspendThenHibernate)|SuspendState|HibernateMode|MemorySleepMode|"
        r"HibernateDelaySec|HibernateOnACPower|SuspendEstimationSec"),
    # DNSStubListenerExtra открыл бы наш DNS соседям по сети.
    rf"systemd/resolved\.conf(\.d/{CONF})?": _keys("Resolve",
        r"DNS|FallbackDNS|Domains|DNSSEC|DNSOverTLS|LLMNR|MulticastDNS|Cache|DNSStubListener|ResolveUnicastSingleLabel"),
    rf"systemd/timesyncd\.conf(\.d/{CONF})?": _keys("Time",
        r"NTP|FallbackNTP|RootDistanceMaxSec|PollInterval(Min|Max)Sec|ConnectionRetrySec"),
    # С пределом 0% служба закрывала бы программы человека без остановки.
    rf"systemd/oomd\.conf(\.d/{CONF})?": _keys("OOM",
        r"(SwapUsedLimit|DefaultMemoryPressureLimit)(?=[ \t]*=[ \t]*([1-9]\d|100)%$)|DefaultMemoryPressureDurationSec"),
    # Рядом бывает «set!имя = программа».
    rf"systemd/zram-generator\.conf(\.d/{CONF})?":
        r"\[zram\d+\]|(zram-size|zram-resident-limit|host-memory-limit|compression-algorithm|swap-priority|options)[ \t]*=[^\\]*",
    # Ядро само запускает то, что записано в kernel.core_pattern и его соседях, а route_localnet пускает соседей по сети
    # к службам, которые слушают только 127.0.0.1.
    rf"sysctl\.d/{CONF}":
        r"-?(vm[./](swappiness|max_map_count|vfs_cache_pressure|dirty_\w+|page-cluster|watermark_\w+)|"
        r"fs[./]inotify[./]\w+|kernel[./](printk|nmi_watchdog|split_lock_mitigate)|"
        r"net[./]core[./](default_qdisc|somaxconn|netdev_\w+|[rw]mem_\w+)|"
        r"net[./]ipv[46][./](tcp_\w+|icmp_\w+|ip_forward|ip_default_ttl|"
        r"conf[./](\*|[\w-]+)[./](rp_filter|forwarding|disable_ipv6|accept_ra|use_tempaddr)))[ \t]*=.*",
    # install и remove выполняют команду, usermode_helper тоже. Ядру всё равно, дефис в нём или подчёркивание.
    rf"modprobe\.d/{CONF}": r"blacklist[ \t]+[\w-]+|alias[ \t]+[^\s\\/]+[ \t]+[\w-]+|"
                            r"options[ \t]+[\w-]+[ \t](?!.*usermode[-_]helper)[^\\/]*",
    # auth-polkit раздаёт права, path и plugins уводят к чужим файлам.
    rf"NetworkManager/(NetworkManager\.conf|conf\.d/{CONF})":
        r"\[[^\]]+\]|(dns|dhcp|rc-manager|systemd-resolved|no-auto-default|ignore-carrier|managed|unmanaged-devices|match-device|"
        r"stop-match|enabled|uri|interval|servers|level|domains|"
        r"(connection|ethernet|wifi|wifi-sec|ipv4|ipv6)\.[\w.-]+)[ \t]*[+-]?=.*",
    # JustWorksRepairing и соседние пускают чужие устройства без спроса.
    r"bluetooth/main\.conf":
        r"\[\w+\]|(Name|Class|DiscoverableTimeout|ControllerMode|MultiProfile|FastConnectable|Privacy|Experimental|"
        r"KernelExperimental|ReconnectAttempts|ReconnectIntervals|AutoEnable|ResumeDelay)[ \t]*=.*",
    rf"pipewire/(client|pipewire|pipewire-pulse)\.conf\.d/{CONF}": SOUND,
    rf"wireplumber/wireplumber\.conf\.d/{CONF}": SOUND,
    # Эти два файла оболочка выполняет целиком, поэтому и PATH=… здесь уже команда.
    r"locale\.conf": rf"(LANG|LANGUAGE|LC_[A-Z]+)=({WORD}|\"{WORD}\"|'{WORD}')",
    r"vconsole\.conf": rf"(KEYMAP|KEYMAP_TOGGLE|FONT|FONT_MAP|FONT_UNIMAP|XKB[A-Z]+)=({WORD}|\"{WORD}\"|'{WORD}')",
    r"pacman\.d/mirrorlist": r"(Cache)?Server[ \t]*=[ \t]*https?://[\w.$/:~%+-]+",      # рядом бывает [options] с XferCommand
    # Ключ -N запускает программу, когда кончилась память.
    r"default/earlyoom": r"""EARLYOOM_ARGS="([ \t]*(-[gnp]|-[mMsSr] ?[\d.,]+|--(avoid|prefer|ignore) '[^'"`\\]*'|"""
                         r"""--sort-by-rss|--ignore-root-user|--dryrun)(?=[ \t"]))*[ \t]*\"""",
}


def _unit(a: Args) -> str:
    u = a.get("unit", "").strip()
    if u and "." not in u:
        u += ".service"
    if not UNIT.fullmatch(u):
        raise Refused(f"unit: {u or 'пусто'} не похоже на имя службы")
    return u


def check_unit(a: Args) -> Args:
    u = _unit(a)
    try:
        code = sh("systemctl", "cat", u, timeout=10).code
    except OSError:
        code = 127
    if code:
        raise Refused(f"службы {u} нет в системе" if code == 1 else f"не удалось проверить службу {u}")
    return {"unit": u}


def check_restart(a: Args) -> Args:
    out = check_unit(a)
    if not session.verb(out["unit"]):
        raise Refused(session.refusal(out["unit"], session.closes(out["unit"])))
    return out


def check_unit_stop(a: Args) -> Args:
    out = check_unit(a)
    if any(name.startswith(KEEP_UNITS) for name in session.names(out["unit"])) or session.closes(out["unit"]):
        raise Refused(f"{out['unit']} выключать нельзя: без неё пропадёт вход или откат")
    return out


def check_package(a: Args) -> Args:
    p = a.get("package", "").strip()
    if not PACKAGE.fullmatch(p):
        raise Refused(f"package: {p or 'пусто'} не похоже на имя пакета")
    return {"package": p}


def check_repo_package(a: Args) -> Args:
    out = check_package(a)
    if not sh("pacman", "-Si", out["package"]).ok:
        raise Refused(f"пакета {out['package']} нет в репозиториях Arch. Сначала найди имя через find_package")
    return out


def check_remove(a: Args) -> Args:
    out = check_package(a)
    if out["package"] in KEEP_PACKAGES:
        raise Refused(f"{out['package']} нужен самой системе, удалять нельзя")
    if not sh("pacman", "-Q", out["package"]).ok:
        raise Refused(f"пакет {out['package']} не установлен")
    return out


def _path(a: Args) -> str:
    raw = a.get("path", "").strip()
    if not raw.startswith("/") or "\0" in raw:
        raise Refused("path: нужен полный путь, начиная с /")
    real = str(Path(raw).resolve())            # раскрываем .. и ссылки, чтобы не обойти запрет
    for p in (raw, real):
        if not p.startswith(OPEN_DIRS) or CLOSED.search(p):
            raise (Refused if p == raw else Hidden)(f"{raw}: этот файл агенту закрыт")
    return real


def check_read(a: Args) -> Args:
    p = _path(a)
    if not Path(p).is_file():
        raise Refused(f"файла {p} нет")
    return {"path": p}


def _with_unit(a: Args, out: Args) -> Args:
    if a.get("unit", "").strip():
        out["unit"] = check_unit(a)["unit"]
    return out


def _strange(text: str, rule: str) -> str:
    """Первая строка, которой нет среди известных настроек. Все знакомы: пусто."""
    for line in text.split("\n"):
        line = line.strip(" \t")
        if line and not line.startswith("#") and not re.fullmatch(rule, line, re.ASCII):
            return line
    return ""


SOUND_PART = re.compile(r"[ \t\n=:,]+|#.*|(?P<open>(?<![^\s=:,\[\]{}])[\[{])|(?P<shut>[\]}])|"
                        r"(?P<word>\"[^\"\\\n]*\"|\d+/\d+(?![\w./~*+!-])|[\w.~*+!-]+)|(?P<bad>.)", re.ASCII)


def _strange_sound(text: str) -> str:
    """То же для звука. Там скобки в скобках, по строкам не проверить: читаем, как сам PipeWire, и сверяем каждое имя.
    Внутри matches имена и слова любые: они только сравниваются."""
    shut, name, free = "", "", 0               # какие скобки закрыть; имя, у которого пока нет значения; где начались matches
    for part in SOUND_PART.finditer(text):
        kind, found = part.lastgroup, part[0]
        if not kind:                           # пробел или примечание
            continue
        free = free if len(shut) >= free else 0
        if kind == "shut":
            good, shut = shut[-1:] == found and not name, shut[:-1]
        elif kind == "open":
            good, shut = bool(name) or shut[-1:] == "]", shut + {"[": "]", "{": "}"}[found]
            free, name = free or (len(shut) if name == "matches" else 0), ""
        elif kind == "word" and not name and shut[-1:] != "]":
            good, name = bool(free or (SOUND_KEY if shut else SOUND).fullmatch(found)), found
        else:
            good, name = kind == "word" and bool(shut) and bool(free or re.fullmatch(r"[^|/]*|\d+/\d+", found)), ""
        if not good:
            return text[part.start():].split("\n")[0].strip()
    return text.strip().split("\n")[-1] if shut or name else ""


def check_write(a: Args) -> Args:
    p = _path(a)
    if not p.startswith("/etc/"):
        raise Refused("менять можно только файлы в /etc")
    rules = [rule for place, rule in SETTINGS.items() if re.fullmatch(f"/etc/{place}", p, re.ASCII)]
    if not rules:
        raise Refused(f"{p}: Тропо сам пишет только в файлы, про которые точно знает, что там обычные настройки. Этого среди них "
                      f"нет, а через незнакомый файл можно запустить программу или раздать права. {OTHERS}")
    text = a.get("content", "")
    if not text.strip():
        raise Refused("content пустой")
    if len(text) > 64_000:
        raise Refused("content слишком большой")
    # \r и \0 одни программы считают концом строки, другие нет: за ними строку не разглядеть.
    if re.search(r"[\0-\x08\x0b-\x1f\x7f]", text):
        raise Refused(f"{p}: в тексте есть невидимые знаки, с ними не понять, что в нём написано")
    rule = rules[0]
    if line := _strange(text, rule) if isinstance(rule, str) else _strange_sound(text):
        raise Refused(f"{p}: строку «{line[:120]}» Тропо сам не пишет. В этот файл он пропускает только знакомые настройки: "
                      f"другая строка может запустить программу, испортить чужой файл или раздать права. {OTHERS}")
    return _with_unit(a, {"path": p, "content": text if text.endswith("\n") else text + "\n"})


def check_restore(a: Args) -> Args:
    p = _path(a)
    if not p.startswith("/etc/"):
        raise Refused("вернуть можно только файлы в /etc")
    if snap.find_file(p) is None:
        raise Refused(f"в снимках нет другой версии {p}")
    return _with_unit(a, {"path": p})


def check_query(a: Args) -> Args:
    q = a.get("query", "").strip()
    if not re.fullmatch(r"[\w@.+ -]{2,60}", q) or q.startswith("-"):
        raise Refused("query: нужно слово для поиска")
    return {"query": q}


# Прервать pacman на середине значит оставить систему полусобранной. Брошенный замок update_system снимает сама,
# убедившись, что им никто не пользуется. Это защита от плохого совета, а не от злого умысла: команду всё равно видит человек.
PACMAN = re.compile(r"db\.lck|\b(p?kill|killall|fuser|timeout)\b[^\n;]*\b(pacman|makepkg|yay|paru|pamac)", re.IGNORECASE)


_SERVICE_DIRS = ("/etc/systemd/system/", "/usr/lib/systemd/system/")


def _unit_files(unit: str) -> list[str]:
    _path({"path": "/etc/systemd/system/" + unit})
    fields = ("FragmentPath", "SourcePath", "DropInPaths")
    refused = Refused("Не удалось проверить файлы службы")
    try:
        got = sh("systemctl", "show", "--all", "--no-pager", "-p", ",".join(fields), "--", unit,
                 timeout=5, errors=False, max_bytes=DIAGNOSTIC_LIMIT)
        lines = got.out.removesuffix("\n").split("\n")
        props = dict(line.split("=", 1) for line in lines)
        if not got.ok or len(lines) != 3 or props.keys() != set(fields) or not props["FragmentPath"]:
            raise refused
        paths = [props["FragmentPath"]]
        if props["SourcePath"]:
            paths.append(props["SourcePath"])
        if props["DropInPaths"]:
            paths.extend(props["DropInPaths"].split(" "))
        return [_unit_file(p) for p in paths]
    except (OSError, ValueError) as error:
        raise refused from error


def _unit_file(path: str) -> str:
    real = check_read({"path": path})["path"]
    for name in (path, real):
        if not name.startswith(_SERVICE_DIRS) or re.search(r"[\s'\"\\\ufffd]", name):
            raise Refused("Не удалось проверить путь к файлу службы")
    return real


@contextmanager
def _pinned(path: str):
    # O_PATH не читает устройство и не ждёт записи в канал. После сверки открываем тот же объект через /proc.
    try:
        fd = os.open(path, os.O_PATH | os.O_NOFOLLOW)
        try:
            link = f"/proc/{os.getpid()}/fd/{fd}"
            mode = os.fstat(fd).st_mode
            if str(Path(link).readlink()) != path or not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                raise Refused("Путь изменился, проверь файл")
            yield link
        finally:
            os.close(fd)
    except OSError as error:
        raise Refused("Не удалось открыть файл") from error


def check_view(a: Args) -> Args:
    cmd = a.get("command", "")
    words = cmd.split() if re.fullmatch(r"[a-zA-Z0-9_./:@ -]{1,512}", cmd) else []
    if words and words[0] in ("systemctl", "journalctl") and "--no-pager" in words:
        words.remove("--no-pager")
    boot = "-b" in words
    if words and words[0] == "journalctl":
        if boot:
            words.remove("-b")
        if "-n" not in words:
            words.extend(("-n", "40"))
    match words:
        case ["ip", "addr" | "route"] | ["ip", "-br", "addr"] | ["df" | "free", "-h"] | ["lsblk"]:
            pass
        case ["systemctl", "status" | "--failed"]:
            pass
        case ["systemctl", "status" | "is-active" | "is-enabled" | "cat", unit]:
            words[-1] = _unit({"unit": unit})
            if words[1] == "cat":
                try:
                    return {"command": " ".join(words), "files": " ".join(_unit_files(words[-1]))}
                except Refused as error:
                    raise Hidden(str(error)) from error
        case ["journalctl", "-u", unit, "-n", count] if re.fullmatch(r"[1-9][0-9]{0,2}|1000", count):
            words[2] = _unit({"unit": unit})
            if boot:
                words.append("-b")
        case ["ls"] | ["ls", "-l" | "-la"]:
            words.append("/etc")
        case ["ls", path] | ["ls", "-l" | "-la", path]:
            words[-1] = "/etc" if path in ("/etc", "/etc/") else _path({"path": path})
        case ["cat", path]:
            words[-1] = check_read({"path": path})["path"]
        case _:
            raise Refused("Для такой команды нужно run_command")
    if words[-1].split() != [words[-1]]:
        raise Refused("В пути есть пробелы")
    return {"command": " ".join(words)}


def _view_files(paths: list[str], headers=False) -> Result:
    data = bytearray()
    for path in paths:
        if headers:
            data.extend(f"\n# {path}\n".encode())
        with _pinned(path) as link, Path(link).open("rb") as stream:
            data.extend(stream.read(max(0, DIAGNOSTIC_LIMIT + 1 - len(data))))
        if len(data) > DIAGNOSTIC_LIMIT:
            raise Refused("Файлы слишком большие для просмотра")
    return Result(True, _cut(post._clean(data.decode(errors="replace"))))


def view(a: Args) -> Result:
    args = a["command"].split()
    if args[:2] == ["systemctl", "cat"]:
        files = a["files"] if "files" in a else check_view(a)["files"]
        return _view_files([_unit_file(p) for p in files.split()], headers=True)
    if args[0] == "cat":
        return _view_files([check_read({"path": args[1]})["path"]])
    if args[0] == "ls":
        with _pinned(args[-1]) as link:
            got = sh(*args[:-1], "-H", link, timeout=5, max_bytes=DIAGNOSTIC_LIMIT)
            return _res(Done(got.code, post._clean(got.out.replace(link, args[-1]))))
    if args[0] in ("journalctl", "systemctl"):
        args.append("--no-pager")
    got = sh(*args, timeout=5, max_bytes=DIAGNOSTIC_LIMIT)
    return _res(Done(got.code, post._clean(got.out)))


def check_command(a: Args) -> Args:
    c = a.get("command", "").strip()
    if not c or "\0" in c:
        raise Refused("command пустая")
    if PACMAN.search(c):
        raise Refused("не прерывай pacman и не трогай его замок: дождись конца, брошенное обновление закончит update_system")
    if why := session.command(c):
        raise Refused(why)
    return {"command": c}


def check_task(a: Args) -> Args:
    task = a.get("task", "").strip()
    if not task or "\0" in task or len(task) > 4000:
        raise Refused("task пустая или слишком длинная")
    return _with_unit(a, {"task": task})


def check_net(a: Args) -> Args:
    net = a.get("net", "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", net) or net not in {n[0] for n in _nets()}:
        raise Refused("net: возьми номер подключения из network")
    return {"net": net}


def check_none(_: Args) -> Args:
    return {}


# ---------- сами действия ----------

def _failed(_: Args) -> Result:
    return Result(True, "\n".join(failed_units()) or "упавших служб нет")


# Убираем из вложенных строк syslog только стандартный префикс перед именем процесса.
_SYSLOG = re.compile(
    r"^(?:[A-Z][a-z]{2}\s+\d{1,2} |\d{4}-\d\d-\d\d[T ])\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)? "
    r"[\w.-]+ (?=[\w./@-]+(?:\[\d+\])?:)"
)


def _messages(raw: str):
    for line in raw.splitlines():
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            yield _SYSLOG.sub("", line)  # собственная диагностика journalctl
            continue
        if not isinstance(record, dict):
            yield line
            continue
        message = record.get("MESSAGE", "")
        try:
            if isinstance(message, list):  # journalctl кодирует двоичные данные массивом байтов
                message = bytes(message).decode(errors="replace")
        except (ValueError, TypeError, OverflowError):
            message = "\n".join(map(str, message))
        # Сохраняем и ошибки без слов «error» и «failed», включая продолжение сообщения.
        priority = str(record.get("PRIORITY"))
        prefix = "ERROR: " if priority in ("0", "1", "2", "3") else "WARN: " if priority == "4" else ""
        for part in str(message).splitlines():
            yield prefix + _SYSLOG.sub("", part)


def _journal(text: str) -> str:
    # Строк до сорока, длинную режем с середины: ошибка бывает и в начале, и в конце.
    lines = Counter(line if len(line) <= 600 else f"{line[:300]} … {line[-300:]}" for line in _messages(text))
    return "\n".join(line if count == 1 else f"{line} (×{count})" for line, count in lines.items())


def _unit_log(a: Args) -> Result:
    st = sh("systemctl", "status", "--no-pager", "--full", "--lines=0", a["unit"])
    log = sh("journalctl", "--no-pager", "-b", "-u", a["unit"], "-n", "40",
             "-o", "json", "--all", "--output-fields=MESSAGE,PRIORITY")
    return Result(True, st.out.strip() + "\n--- журнал ---\n" + _journal(log.out))


def _read(a: Args) -> Result:
    # Как _cut, даже если пробелы в конце длиннее целого блока.
    head = tail = pending = ""
    with _pinned(a["path"]) as link, Path(link).open(errors="replace") as stream:
        while chunk := stream.read(65536):
            if not head:
                chunk = chunk.lstrip()
            if not chunk:
                continue
            body = chunk.rstrip()
            if body:
                part = pending + body
                head = (head + part)[:LIMIT + 1]
                tail = (tail + part)[-LIMIT // 2:]
                pending = ""
            pending += chunk[len(body):]
            # Если дальше есть текст, пробелы попадут в оба края. Сохраняем и их порядок.
            if len(pending) > LIMIT:
                pending = pending[:LIMIT // 2 + 1] + pending[-LIMIT // 2:]
    return Result(True, head if len(head) <= LIMIT else head[:LIMIT // 2] + "\n…\n" + tail)


def _disk(_: Args) -> Result:
    d = shutil.disk_usage("/")
    top = sh("du", "-xsh", "/var/cache/pacman/pkg", "/var/log", "/var/lib/ollama", "/home", timeout=120)
    return Result(True, f"занято {d.used / 1e9:.1f} ГБ из {d.total / 1e9:.1f}, свободно {d.free / 1e9:.1f}\n{top.out}")


NETS = {"802-3-ethernet": "провод", "802-11-wireless": "Wi-Fi"}


def _nets() -> list[list[str]]:
    """Сохранённые подключения: номер, вид, само ли подключается, на чём сейчас работает."""
    got = sh("nmcli", "-t", "-f", "UUID,TYPE,AUTOCONNECT,DEVICE", "con", errors=False).out
    rows = [x.split(":", 3) for x in got.splitlines()]
    return [r for r in rows if len(r) == 4 and r[1] in NETS]


def network_status():
    unit = "NetworkManager.service"
    now, boot = (sh("systemctl", what, unit, errors=False).out.strip() for what in ("is-active", "is-enabled"))
    nets = _nets()
    candidates = [row for row in nets if row[3]] or nets
    # Не угадываем, к какой из нескольких сетей человек хочет подключаться.
    net = candidates[0][0] if len(candidates) == 1 and candidates[0][2] == "no" else ""
    return now, boot, nets, net


def _network(_: Args) -> Result:
    # Названия сетей и адреса не говорим: ответ может уйти чужому сервису, а для починки они не нужны.
    unit = "NetworkManager.service"
    now, boot, nets, net_id = network_status()
    out = [f"{unit}: сейчас {now}, при включении компьютера {boot}",
           f"интернет: {sh('nmcli', 'networking', 'connectivity', errors=False).out.strip() or 'неизвестно'}"]
    for net, kind, auto, device in nets:
        out.append(f"{NETS[kind]}, net={net}: {'подключено' if device else 'не подключено'}, "
                   f"подключается само: {'да' if auto == 'yes' else 'НЕТ'}")
    # Сеть может работать сейчас и пропасть после перезагрузки. Делаем вывод сами, нейросеть его пропускает.
    todo = [] if boot == "enabled" else [f"enable_unit(unit={unit})"]
    if net_id:
        todo.append(f"network_by_itself(net={net_id})")
    elif not todo and not any(n[2] == "yes" for n in ([r for r in nets if r[3]] or nets)):
        out.append("ВЫВОД: не удалось определить подключение для автозапуска")
        return Result(True, "\n".join(out))
    out.append("ВЫВОД: после перезагрузки интернета НЕ будет, даже если сейчас он есть. Нужно: " + " и ".join(todo)
               if todo else "ВЫВОД: после перезагрузки сеть поднимется сама")
    return Result(True, "\n".join(out))


def _connect_itself(a: Args) -> Result:
    return _res(sh("nmcli", "con", "mod", a["net"], "connection.autoconnect", "yes"))


def _find(a: Args) -> Result:
    if hits := programs.search(a["query"]):
        return Result(True, "\n".join(hit.line() for hit in hits))
    r = sh("pacman", "-Ss", *a["query"].split())
    return Result(True, "\n".join(r.out.splitlines()[:24]) or "ничего не нашлось")


def _restart(a: Args) -> Result:
    if not (verb := session.verb(a["unit"])):
        return Result(True, f"{a['unit']}: настройка записана. {session.WHEN}", later=True)
    sh("systemctl", "reset-failed", a["unit"])
    r = sh("systemctl", verb, a["unit"], timeout=120)
    if not r.ok:
        return _res(r)
    return Result(True, sh("systemctl", "is-active", a["unit"]).out.strip())


# В Arch эти службы живут в сеансе человека. Область действия не выбирает модель.
SESSION_AUDIO = {"pipewire.socket", "pipewire-pulse.socket", "wireplumber.service"}


SPEAKER = "@DEFAULT_AUDIO_SINK@"


def _speaker(*args):
    prefix = (str(LIB / "as-person"),) if os.geteuid() == 0 else ()
    return sh(*prefix, "wpctl", *args, errors=False, timeout=3, max_bytes=DIAGNOSTIC_LIMIT)


def volume(*, diagnose=False) -> tuple[float, bool] | None:
    """Громкость человека за компьютером и выключен ли звук. None: спросить не у кого или играть не на чем."""
    got = _speaker("get-volume", SPEAKER)
    out = diagnostic_output(got, codes=(0, 3)) if diagnose else got.out.strip() if got.ok else ""
    return parse_volume(out, diagnose=diagnose)


def parse_volume(out: str, *, diagnose=False) -> tuple[float, bool] | None:
    said = re.fullmatch(r"Volume:\s*(\d+[.,]\d+)(?: (\[MUTED\]))?", out)
    if diagnose and out and not said:
        raise Unclear
    return (float(said[1].replace(",", ".")), bool(said[2])) if said else None


def _sound_on(_: Args) -> Result:
    done = _speaker("set-mute", SPEAKER, "0")
    if done.ok and (now := volume()) and now[0] < 0.01:
        done = _speaker("set-volume", SPEAKER, "40%")
    return _res(done)


def _audible(_: Args) -> bool:
    now = volume()
    return bool(now and now[0] >= 0.01 and not now[1])


def _manager(unit):
    if unit in SESSION_AUDIO:
        return (str(LIB / "as-person"), "systemctl", "--user")
    return ("systemctl",)


def enable_status(unit):
    return sh(*_manager(unit), "is-enabled", unit, errors=False).out.strip()


def check_enable(a):
    unit = _unit(a)
    if unit in SESSION_AUDIO:
        if enable_status(unit) not in ("disabled", "masked", "masked-runtime", "enabled"):
            raise Refused(f"не нашёл {unit} в сеансе пользователя")
        return {"unit": unit}
    out = check_unit(a)
    if unit.endswith(".target") and (held := session.closes(unit, start=True)):     # rescue.target, reboot.target
        raise Refused(session.refusal(unit, held))
    return out


def _started(unit):
    running = _runs(unit)
    if not running or unit != "NetworkManager.service":
        return running
    for _ in range(20):                        # Wi-Fi и роутер отвечают не сразу
        if has_route(sh, allow_gateway_name=True):
            return True
        time.sleep(1)
    return False


def _enabled_and_running(a):
    unit = a["unit"]
    if unit in SESSION_AUDIO:
        return enable_status(unit) == "enabled" and sh(*_manager(unit), "is-active", unit).ok
    return _runs(unit) and _boots(unit)


def _enable(a: Args) -> Result:
    # Замаскированную службу systemctl не включает. Маску снимаем только с тех, кого он сам назвал:
    # это служба, на которую человек согласился, и её же сокет или таймер.
    manager = _manager(a["unit"])
    later = a["unit"] not in SESSION_AUDIO and not session.verb(a["unit"]) and not sh("systemctl", "is-active", a["unit"]).ok
    for _ in range(5):
        done = sh(*manager, "enable", *(() if later else ("--now",)), a["unit"], timeout=120)
        masked = MASKED.search(done.out)
        if done.ok or not masked or (a["unit"] in SESSION_AUDIO and masked[1] != a["unit"]):
            break
        if not sh(*manager, "unmask", masked[1]).ok:
            break
    if later and done.ok:
        # Без раздела [Install] systemctl отвечает «готово», а при загрузке служба не поднимется.
        on = enable_status(a["unit"]) == "enabled"
        return Result(on, f"{a['unit']}: включена. {session.WHEN}" if on else f"{a['unit']} сама при загрузке не запускается", on)
    return _res(done)


def _disable(a: Args) -> Result:
    return _res(sh("systemctl", "disable", "--now", a["unit"], timeout=120))


# snap-pac снимает систему вокруг каждого pacman. Агент уже сделал свою пару, вторая не нужна.
QUIET = {"SNAP_PAC_SKIP": "y"}


def _check_multilib(a: Args) -> Args:
    if a:
        raise Refused("Для multilib нельзя задавать адрес или параметры.")
    try:
        games.multilib(games.CONF.read_bytes())
    except (ValueError, OSError) as error:
        raise Refused(str(error)) from error
    return {}


def _enable_multilib(a: Args) -> Result:
    _check_multilib(a)
    old = games.CONF.read_bytes()
    new = games.multilib(old)
    if old != new:
        write_atomic(games.CONF, new)
    return Result(games.enabled(), "multilib")


def _game_package(a: Args) -> Args:
    out = check_package(a)
    if out["package"] not in games.PACKAGES:
        raise Refused("Неизвестный игровой пакет.")
    return out


def _game_install(a: Args) -> Result:
    result = _pacman("-S", "--needed", games.target(a["package"]))
    return Result(result.ok and _has(a) and games.enabled(), result.out)


def _install(a: Args) -> Result:
    done = sh("pacman", "-S", "--noconfirm", "--needed", a["package"], timeout=1800, env=QUIET)
    return _res(done if done.ok else Done(done.code, upgrade.explain(done.out)))      # сначала причина, потом вывод pacman


def _reinstall(a: Args) -> Result:
    return _res(sh("pacman", "-S", "--noconfirm", a["package"], timeout=1800, env=QUIET))


def _remove(a: Args) -> Result:
    return _res(sh("pacman", "-R", "--noconfirm", a["package"], timeout=600, env=QUIET))


def download(steps) -> None:
    """Скачать всё нужное до снимка и до первого изменения: оборвётся интернет, и система ещё не тронута.

    Установка после этого берёт файлы со склада, обновление вместе с базами из fetch.WORK.
    """
    names = [a["package"] for n, a in steps if n in ("install_package", "reinstall_package", "install_game_package")
             and PACKAGE.fullmatch(a.get("package", ""))]
    needed = () if any(n == "reinstall_package" for n, _ in steps) else ("--needed",)
    say, limits, shown = upgrade.progress.get(), dict(patience=300, hopeless=fetch.HOPELESS), 0.0

    def tell(text: str) -> None:
        nonlocal shown
        if time.monotonic() - shown >= 5:
            shown = time.monotonic()
            say(text)

    updating, end = any(n == "update_system" for n, _ in steps), "Закачка прервалась."
    try:
        if updating:
            with tempfile.TemporaryDirectory() as tmp:
                conf = Path(tmp) / "pacman.conf"
                conf.write_bytes(games.official_config() if steam_plan(steps) else games.CONF.read_bytes())
                fetch.refresh(conf, fetch.CACHE, "-Su", *needed, *map(games.target, names),
                              local=BASES / "local", tell=tell, **limits)
        elif names:
            fetch.load(fetch.wanted(games.CONF, BASES, fetch.CACHE, "-S", *needed, *names), tell, **limits)
        end = "Скачал, ставлю…"
    except (fetch.Offline, fetch.Gone) as error:
        advice = "Проверь интернет и повтори" if isinstance(error, fetch.Offline) else "Обнови систему и повтори"
        raise TropoError(f"{error} Ничего не менял. {advice}.") from error
    except (fetch.Failed, OSError) as error:
        raise TropoError(f"{upgrade.explain(str(error))}\nНичего не менял.") from error
    finally:
        if shown:
            say(end)        # строка хода в терминале не закончена: следующая встала бы прямо за ней


def _update(_: Args) -> Result:
    try:
        return _pacman("-Syyu", "--config", str(fetch.WORK / "pacman.conf"))
    finally:
        shutil.rmtree(fetch.WORK, ignore_errors=True)


def keyring() -> Result:
    return _pacman("-Syy", "--config", str(fetch.WORK / "pacman.conf"), "--needed", "archlinux-keyring")


def _pacman(*args) -> Result:
    log_start = upgrade.hook_log_start(args)
    done = sh("pacman", args[0], "--noconfirm", *args[1:], timeout=1800 if args[0] == "-S" else 7200, env=QUIET)
    if not done.ok:
        return Result(False, upgrade.explain(done.out))
    report = upgrade.hook_failures(done.out, upgrade.hook_log_end(log_start), verify_dkms=True)
    return Result(not report.fatal, report.warning, reboot_safe=report.reboot_safe)


def _clean(_: Args) -> Result:
    return _res(sh("paccache", "-rk2", timeout=300))


def _reload(a: Args) -> Result | None:
    sh("systemctl", "daemon-reload")
    return _restart(a) if a.get("unit") else None


def _logind_power_entries(a: Args) -> list[tuple[str, str]]:
    if not re.fullmatch(r"/etc/systemd/logind\.conf(?:\.d/[^/]+\.conf)?", a.get("path", "")):
        return []
    keys = "|".join((*session.LOGIND_POWER_KEYS["lid"], *session.LOGIND_POWER_KEYS["power"]))
    return re.findall(rf"^[ \t]*({keys})[ \t]*=[ \t]*([a-z-]+)[ \t]*$", a.get("content", ""), re.M)


def _logind_power_guard(a: Args) -> list[tuple[str, str]]:
    entries = _logind_power_entries(a)
    for event, keys in session.LOGIND_POWER_KEYS.items():
        if any(key in keys for key, _ in entries) and session.power_owner(event) is not None:
            raise Refused("Этим событием управляет PowerDevil, настройка logind не подействует. Используй power_behavior.")
    return entries


def _power_owner_id(owner: session.PowerOwner | None) -> str:
    return "logind" if owner is None else f"{owner.uid}:{owner.pid}:{owner.session}"


def check_power(a: Args) -> Args:
    event, behavior = a.get("event"), a.get("behavior")
    if event not in session.POWER_EVENTS or behavior not in ("ignore", "sleep"):
        raise Refused("event: lid или power; behavior: ignore или sleep")
    owner = session.power_owner(event)
    identity = _power_owner_id(owner)
    if a.get("owner", identity) != identity:
        raise Refused("Держатель события сменился. Ничего не менял, повтори просьбу.")
    out = {"event": event, "behavior": behavior, "owner": identity}
    if owner is None:
        out["unit"] = session.LOGIND
    return out


def _power_logind(a: Args) -> Result:
    event, behavior = a["event"], a["behavior"]
    value = "suspend" if behavior == "sleep" else "ignore"
    if event == "lid":
        # От батареи и от сети; режим док-станции отдельный. Не стираем его настройку.
        keys = session.LOGIND_POWER_KEYS["lid"][:2]
        if session.logind_power_value("Docked") == "true" and session.logind_power_value("HandleLidSwitchDocked") != value:
            return Result(False, "Сейчас ноутбук в док-станции, её отдельное правило не менял.")
    else:
        keys = session.LOGIND_POWER_KEYS["power"]
    # Перед записью убедиться, что login1 сам отвечает, не только его unit.
    for key in keys:
        session.logind_power_value(key)
    path = f"/etc/systemd/logind.conf.d/99-tropo-{event}.conf"
    config = check_write({"path": path,
                          "content": "[Login]\n" + "".join(f"{key}={value}\n" for key in keys),
                          "unit": session.LOGIND})
    if config["path"] != path:
        return Result(False, "Файл настройки logind оказался ссылкой. Не меняю его.")
    if Path(path).exists():
        old = Path(path).read_text(errors="replace")
        allowed = _keys("Login", "|".join(keys))
        if _strange(old, allowed):
            return Result(False, "В нашем файле logind уже есть другие настройки. Не стираю их.")
    result = _write(config, power=True)
    if not result.ok:
        return result
    if (session.power_owner(event) is not None or any(session.logind_power_value(key) != value for key in keys)
            or result.later):
        return Result(False, "Действующее значение logind не подтвердилось.")
    undo = "Отмена вернёт этот файл таким, каким он был до меня."
    if event == "power":
        return Result(True, f"Записал настройку кнопки питания, проверь сам. {undo}", saved_only=True)
    return Result(True, "logind применил настройку крышки от сети и от батареи; правило док-станции не менял. " + undo)


def _power(a: Args) -> Result:
    owner = session.power_owner(a["event"])
    if _power_owner_id(owner) != a["owner"]:
        return Result(False, "Держатель события сменился. Ничего не менял.")
    if owner is None:
        return _power_logind(a)
    verified, text = look.power_apply(look.power_cid(), owner, a["event"], a["behavior"])
    return Result(True, text, saved_only=not verified)


def _power_proof(a: Args) -> bool:
    try:
        a = check_power(a)
        owner = session.power_owner(a["event"])
        if _power_owner_id(owner) != a["owner"] or a["event"] == "power":
            return False
        if owner is not None:
            return look.power_proven(owner, a["event"], a["behavior"])
        value = "suspend" if a["behavior"] == "sleep" else "ignore"
        keys = session.LOGIND_POWER_KEYS["lid"][:2]
        if session.logind_power_value("Docked") == "true":
            keys = (*keys, "HandleLidSwitchDocked")
        return all(session.logind_power_value(key) == value for key in keys)
    except (OSError, Refused, ValueError):
        return False


def _write(a: Args, *, power=False) -> Result:
    entries = _logind_power_guard(a)
    if not power and any(key in ("HandleLidSwitch", "HandleLidSwitchExternalPower", "HandlePowerKey")
                         and value in ("ignore", "suspend", "sleep") for key, value in entries):
        raise Refused("Для крышки или кнопки питания используй power_behavior: он проверяет, кто держит событие.")
    p = Path(a["path"])
    old = p.read_text(errors="replace") if p.is_file() else ""
    write_atomic(p, a["content"])
    diff = "\n".join(difflib.unified_diff(old.splitlines(), a["content"].splitlines(), "было", "стало", lineterm=""))
    r = _reload(a)
    return Result(r.ok, f"{diff}\n{r.out}", r.later) if r else Result(True, _cut(diff) or "без изменений")


def _restore(a: Args) -> Result:
    found = snap.find_file(a["path"])
    if found is None:
        return Result(False, "в снимках нет другой версии")
    num, old = found
    dst = Path(a["path"])
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.tropo")
    shutil.copy2(old, tmp)
    st = old.stat()
    shutil.chown(tmp, st.st_uid, st.st_gid)
    tmp.replace(dst)
    r = _reload(a)
    text = f"файл взят из снимка {num}"
    return Result(r.ok, f"{text}\n{r.out}", r.later) if r else Result(True, text)


def _command(a: Args) -> Result:
    return _res(sh("bash", "-c", a["command"], timeout=1800))


def check_defaults(a: Args) -> Args:
    if a.get("file") not in pacnew.FILES:
        raise Refused("Неизвестный файл настроек.")
    return {"file": a["file"]}


def _merge_defaults(a: Args) -> Result:
    try:
        path, extra, old, result = pacnew.prepare(a["file"])
    except (ValueError, TypeError, RecursionError, TropoError):
        return Result(False, "Не удалось разобрать настройки.")
    if old != result:
        write_atomic(path, result)
    extra.unlink()
    return Result(True, "Настройки обновлены.")


def _codex(a: Args) -> Result:
    return Result(*codex.work(a["task"], a.get("unit", "")))


# ---------- правда ли сделано ----------

def _runs(unit: str) -> bool:
    result = sh("systemctl", "show", unit, "-p", "ActiveState,Result,Type,TriggeredBy", errors=False)
    if not result.ok:
        return False
    out = result.out
    has = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    if has.get("ActiveState") == "active":
        return True
    # Разовая служба отработала и вышла, а печать спит, пока её не разбудит сокет.
    return has.get("Result") == "success" and has.get("ActiveState") == "inactive" and (
        has.get("Type") == "oneshot" or any(sh("systemctl", "is-active", u).ok for u in has.get("TriggeredBy", "").split()))


def _boots(unit: str) -> bool:
    return sh("systemctl", "is-enabled", unit).ok


def _has(a: Args) -> bool:
    return sh("pacman", "-Q", a["package"]).ok


def _file(a: Args) -> bool:
    try:
        entries = _logind_power_guard(a)
        if any(key == "HandlePowerKey" and value in ("ignore", "suspend", "sleep") for key, value in entries):
            return False  # запись кнопки не доказывает её действие
        if any(session.logind_power_value(key) != value for key, value in entries):
            return False
    except (OSError, Refused):
        return False
    path = Path(a["path"])
    return path.is_file() and ("content" not in a or path.read_text(errors="replace").strip() == a["content"].strip()) and (
        not a.get("unit") or _runs(a["unit"]))


def cache_candidates() -> bool | None:
    result = sh("paccache", "-dk2", timeout=300)
    if result.ok:
        if "no candidate packages" in result.out:
            return False
        if re.search(r"dry run: [1-9]\d* candidates", result.out):
            return True
    return None


def damaged_package(package: str) -> bool | None:
    # Полная проверка читает содержимое файлов. Делаем её только для конкретного пакета.
    result = sh("pacman", "-Qkk", package, timeout=300)
    if result.code not in (0, 1):
        return None
    for line in result.out.splitlines():
        if line.startswith(f"warning: {package}: /usr/") and line.endswith(("(SHA256 checksum mismatch)", "(Size mismatch)")):
            return True
    return False if result.ok else None


PROOF: dict[str, Callable[[Args], bool]] = {
    "clean_package_cache": lambda _: cache_candidates() is False,
    "restart_unit": lambda a: _started(a["unit"]),
    "enable_unit": _enabled_and_running,
    "disable_unit": lambda a: not sh("systemctl", "is-active", a["unit"]).ok and not _boots(a["unit"]),
    "sound_on": _audible,
    "network_by_itself": lambda a: any(n[0] == a["net"] and n[2] == "yes" for n in _nets()),
    "enable_multilib": lambda _: games.enabled(),
    "install_game_package": _has,
    "install_package": _has,
    "reinstall_package": lambda a: _has(a) and sh("pacman", "-Qk", a["package"]).ok
                                   and damaged_package(a["package"]) is not True,
    "remove_package": lambda a: not _has(a),
    "restore_file": _file,
    "write_config": _file,
    "power_behavior": _power_proof,
}


def steam_plan(steps):
    return ([n for n, _ in steps[:2]] == ["enable_multilib", "update_system"] and len(steps) >= 3
            and all(n == "install_game_package" and a.get("package") in games.PACKAGES for n, a in steps[2:])
            and steps[-1][1]["package"] == "steam")


def steam_result(verified):
    return {True: "Steam установлен, 32-битный Vulkan видит видеокарту",
            None: "Steam установлен, но проверить 32-битный Vulkan не удалось",
            False: "Не удалось подтвердить установку Steam или работу видеокарты через 32-битный Vulkan"}[verified]


def proven(steps: list[tuple[str, Args]]) -> bool | None:
    """True: проверили, так и есть. False: по журналу сделано, а на деле нет. None: проверить нечем."""
    checks = [PROOF[n](a) for n, a in steps if n in PROOF]
    if all(checks) and steam_plan(steps):
        return games.vulkan32()
    return all(checks) if checks else None


ALL: dict[str, Action] = {x.name: x for x in (
    Action("failed_units", "list services that failed", (), check_none, _failed, "какие службы упали"),
    Action("unit_log", "status and last log lines of one service", ("unit",), check_unit, _unit_log, "журнал {unit}"),
    Action("read_config", "read one config file in /etc", ("path",), check_read, _read, "файл {path}"),
    Action("disk_usage", "how full the disk is", (), check_none, _disk, "место на диске"),
    Action("network", "is there internet, does NetworkManager start at boot, which saved connections come up by themselves",
           (), check_none, _network, "сеть"),
    Action("find_package", "search the Arch repositories", ("query",), check_query, _find, "есть ли пакет {query}"),

    Action("restart_unit", "restart a service. systemd-logind is only told to reread its settings; what would close the "
           "person's session (login screen, dbus, user@, getty) is refused", ("unit",), check_restart, _restart,
           "перезапустить {unit}", change=True, auto=True),
    Action("restore_file", "put back the previous version of a config file from a snapshot, "
           "then restart unit if given; best fix when a config was broken: give BOTH the exact file path and its unit; "
           "omit unit only to restore the file alone", ("path", "unit"),
           check_restore, _restore, "вернуть прежний {path} из снимка", change=True, auto=True),
    Action("install_package", "install a package from the Arch repositories", ("package",),
           check_repo_package, _install, "установить {package}", change=True, auto=True),
    Action("reinstall_package", "reinstall a package whose files are missing or damaged", ("package",),
           check_repo_package, _reinstall, "переустановить {package}", change=True, auto=True),
    Action("clean_package_cache", "delete old downloaded packages to free space", (), check_none, _clean,
           "удалить старые скачанные пакеты", change=True, auto=True),

    Action("enable_unit", "start a service now and at every boot, also when it is masked; use the exact unit from diagnostics "
           "(for PipeWire PulseAudio compatibility use pipewire-pulse.socket)", ("unit",), check_enable, _enable,
           "включить {unit}", change=True),
    Action("network_by_itself", "let one saved connection come up by itself at every boot; take net from network", ("net",),
           check_net, _connect_itself, "подключать эту сеть самой при включении", change=True),
    Action("sound_on", "", (), check_none, _sound_on, "включить звук", change=True, menu=False),
    Action("power_behavior", "set what happens when the laptop lid closes or the power button is pressed; "
           "use event lid or power, "
           "behavior sleep or ignore. Finds the real handler (PowerDevil or logind); do not edit logind or run shell commands "
           "for this. Applies to AC, battery and low battery if using Plasma",
           ("event", "behavior"), check_power, _power, "настроить питание: {event}, {behavior}", change=True),
    Action("disable_unit", "stop a service and keep it off", ("unit",), check_unit_stop, _disable,
           "выключить {unit}", change=True),
    Action("remove_package", "remove a package", ("package",), check_remove, _remove,
           "удалить {package}", change=True),
    Action("enable_multilib", "", (), _check_multilib, _enable_multilib,
           "включить раздел Arch с 32-битными программами", change=True, menu=False),
    Action("install_game_package", "", ("package",), _game_package, _game_install,
           "установить {package}", change=True, menu=False),
    Action("update_self", "", (), check_none, lambda _: _res(selfupdate.update(install=True)),
           "обновить Тропо", change=True, menu=False),
    Action("update_system", "full system update", (), check_none, _update,
           "обновить всю систему", change=True),
    Action("write_config", "write the whole text of one file with ordinary settings, then restart unit if given. Works only in "
           "/etc/systemd/{journald,logind,oomd,resolved,sleep,timesyncd,zram-generator}.conf.d, /etc/sysctl.d, /etc/modprobe.d, "
           "/etc/NetworkManager/conf.d, /etc/pipewire/*.conf.d, /etc/wireplumber/wireplumber.conf.d, /etc/bluetooth/main.conf, "
           "/etc/locale.conf, /etc/vconsole.conf, /etc/pacman.d/mirrorlist, and only with well-known keys",
           ("path", "content", "unit"), check_write, _write, "записать {path}", change=True),
    Action("run_command", "any shell command, only when nothing above fits", ("command",),
           check_command, _command, "выполнить: {command}", change=True),
    Action("merge_defaults", "", ("file",), check_defaults, _merge_defaults,
           "добавить новые настройки в {file}", change=True, menu=False),
    Action("codex", "give the whole task to Codex", ("task", "unit"), check_task, _codex, "{task}", change=True, menu=False),
)}


# Служба чего: «cups.service» человеку ничего не говорит.
SERVICES = {
    "cups": "печати", "cups-browsed": "поиска принтеров", "avahi-daemon": "поиска устройств в сети",
    "NetworkManager": "сети", "systemd-networkd": "сети", "systemd-resolved": "адресов сайтов",
    "wpa_supplicant": "Wi-Fi", "iwd": "Wi-Fi", "bluetooth": "Bluetooth",
    "alsa-restore": "звука", "pipewire": "звука", "pipewire-pulse": "звука", "wireplumber": "звука", "rtkit-daemon": "звука",
    "systemd-timesyncd": "точного времени", "chronyd": "точного времени",
    "plasmalogin": "входа в систему", "sddm": "входа в систему", "ollama": "местной нейросети",
    "firewalld": "защиты сети", "ufw": "защиты сети", "sshd": "удалённого входа",
}


def service(unit: str) -> str:
    """Чем занята служба, по-русски. Незнакомая: пустая строка."""
    name, _, kind = unit.rpartition(".")
    return SERVICES.get(name if kind in ("service", "socket", "path", "timer") else unit, "")


def visible(text: str) -> str:
    return "".join(c if c.isprintable() or c in "\n\t" else repr(c)[1:-1] for c in text)


def describe(name: str, args: Args, *, tech: bool = True) -> str:
    """Действие словами для человека. tech: рядом имя службы, как его знает система."""
    act = ALL[name]
    if not act.say:
        return name
    values = {k: args.get(k, "") for k in act.params}
    if name == "power_behavior":
        event = {"lid": "при закрытии крышки", "power": "при нажатии кнопки питания"}.get(values["event"], "")
        behavior = {"sleep": "переходить в сон", "ignore": "ничего не делать"}.get(values["behavior"], "")
        return f"{behavior} {event}".strip()
    if name == "restart_unit" and values["unit"].removesuffix(".service") == "systemd-logind":
        return f"перечитать настройки {session.LOGIND}"
    if known := service(str(values.get("unit", ""))):
        word = "службы" if name == "unit_log" else "службу"         # журнал службы, но включить службу
        values["unit"] = f"{word} {known}" + (f" ({values['unit']})" if tech else "")
    return act.say.format(**values)


def stays(steps) -> str:
    """Шаги в сеансе человека снимок системы не хранит. Говорим об этом сразу, а не после отката."""
    session = any(n == "sound_on" or (n == "enable_unit" and a.get("unit") in SESSION_AUDIO) for n, a in steps)
    return "откат системы это не вернёт" if session else ""


def service_names(steps):
    return list(dict.fromkeys(a["unit"] for n, a in steps if "{unit}" in ALL[n].say and service(a["unit"])))


def without_names(text, units):
    for unit in units:
        text = text.replace(f" ({unit})", "").replace(unit, service(unit))
    return text
