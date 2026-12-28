"""Проверки на загрузочной флешке и подготовка установки."""

import getpass
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
import warnings
from contextlib import suppress
from pathlib import Path

OK = "работает"
LATER = "заработает после установки"
BAD = "не заработает"
UNKNOWN = "не смог проверить"
MODELS = Path(__file__).with_name("models.toml")
EFI = Path("/sys/firmware/efi")
IWD = Path("/var/lib/iwd")
IWD_SERVICE = "net.connman.iwd"
MIRROR = "https://geo.mirror.pkgbuild.com/core/os/x86_64/core.db"


def run(*args, timeout=8):
    try:
        result = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout,
                                env={**os.environ, "LC_ALL": "C.UTF-8", "TERM": "dumb"})
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode == 0:
        return re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]", "", result.stdout)
    return None


def read(path):
    try:
        return Path(path).read_text().strip("\n")
    except (OSError, UnicodeError):
        return ""


def tree(*args):
    data = run("lsblk", "-Jb", "-o", "NAME,TYPE,SIZE,RO,FSTYPE,MOUNTPOINTS,LABEL", *args)
    try:
        return json.loads(data or "{}").get("blockdevices")
    except ValueError:
        return None


def walk(node):
    yield node
    for child in node.get("children", []):
        yield from walk(child)


def disks():
    nodes = tree()
    if nodes is None:
        return None
    result = {}
    for disk in nodes:
        if disk["type"] != "disk" or disk["ro"] or disk["size"] < 20 * 2**30:
            continue
        if re.match(r"zram|loop|fd", disk["name"]):
            continue
        # Включая флешку с несколькими разделами и вложенными устройствами.
        if any(n.get("fstype") == "iso9660" or (n.get("label") or "").startswith("TROPO_")
               or any((m or "").startswith("/run/archiso/") for m in n.get("mountpoints") or [])
               for n in walk(disk)):
            continue
        result[disk["name"]] = disk["size"]
    return result


def space():
    choices = disks()
    if choices is None:
        return UNKNOWN, ""
    if not choices:
        return BAD, "нет диска от 20 ГБ"
    return OK, ", ".join(f"{name} {size / 2**30:.0f} ГБ" for name, size in choices.items()) + " целиком"


def memory():
    found = re.search(r"MemTotal:\s+(\d+)", read("/proc/meminfo"))
    if not found:
        return UNKNOWN, ""
    ram = int(found[1]) / 1e6
    vram = max((int(n) / 1e9 for path in Path("/sys/class/drm").glob("card*/device/mem_info_vram_total")
                if (n := read(path)).isdigit()), default=0)
    for model in tomllib.loads(MODELS.read_text())["model"]:
        if ram >= model.get("ram", 0) and vram >= model.get("vram", 0):
            return OK, f"{ram:.1f}".replace(".", ",") + f" ГБ, местная нейросеть {model['name']}"
    return UNKNOWN, ""


def graphics():
    cards = []
    for block in re.split(r"\n(?=\S)", run("lspci", "-nnk") or ""):
        match = re.search(r"\[03..\].*?\[([0-9a-f]{4}):([0-9a-f]{4})\]", block)
        if not match:
            continue
        vendor, chip = match.groups()
        driver = re.search(r"Kernel driver in use: (\S+)", block)
        current = driver[1] if driver else "драйвер неизвестен"
        state = OK if driver and current != "vfio-pci" else UNKNOWN
        if vendor == "10de":
            if int(chip, 16) >= 0x1E00:
                current, state = "поставится драйвер nvidia-open", LATER
            else:
                current += ", старая карта, свой драйвер NVIDIA на неё не ставится"
                state = UNKNOWN
        name = {"10de": "NVIDIA", "1002": "AMD", "8086": "Intel"}.get(vendor, vendor)
        model = re.search(rf"([^\[\]:]+)\]? \[{vendor}:{chip}\]", block)      # «AD103 [GeForce RTX 4080] [10de:2704]»
        cards.append((state, f"{name} {model[1].strip() if model else chip}, {current}"))
    states = {state for state, _ in cards}
    return next((s for s in (UNKNOWN, LATER, OK) if s in states), UNKNOWN), "; ".join(text for _, text in cards)


def secure():
    if not EFI.exists():
        return "", ""                  # в BIOS его нет
    try:
        value = (EFI / "efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c").read_bytes()[4:5]
    except OSError:
        value = b""
        with suppress(OSError):        # папки может не быть вовсе
            if any(p.name.startswith("Boot") for p in (EFI / "efivars").iterdir()):      # остальное видно: в прошивке его нет
                return "не мешает", "в этом компьютере его нет"
    if value == b"\x01":
        return BAD, "включён, для загрузки системы отключи его в UEFI"
    return (OK, "выключен") if value == b"\0" else (UNKNOWN, "")


def battery():
    for p in Path("/sys/class/power_supply").glob("*"):
        if read(p / "type") == "Battery" and (level := read(p / "capacity")).isdigit():
            return OK, level + "%" + (", подключи питание" if int(level) < 30 else "")
    return "", ""                      # настольный компьютер


def stations():
    output = run("iwctl", "station", "list")
    if output is None:
        return None
    return re.findall(r"^\s*([\w.-]+)\s+(connected|disconnected|connecting|disconnecting|roaming)\b", output, re.M)


def wifi_status():
    radios = run("rfkill", "-rn", "-o", "TYPE,SOFT,HARD")
    devices = stations()
    if devices and any(state == "connected" for _, state in devices):
        return OK, "подключён"
    rows = [row.split() for row in (radios or "").splitlines() if row.startswith("wlan ")]
    if rows and all("blocked" in row for row in rows):
        return BAD, "выключен, включи Wi-Fi"
    if devices:
        return UNKNOWN, "адаптер виден, сеть не подключена"
    if devices == [] and radios is not None and not rows:
        return "не найден", "интернет понадобится по кабелю"
    return UNKNOWN, ""


def internet():
    for attempt in range(3):           # одиночный обрыв ещё не значит, что интернета нет
        if attempt:
            time.sleep(1)
        if run("curl", "-qfsIL", "-m", "6", MIRROR) is not None:
            return OK, "сервер установки доступен"
    # Успешный curl достаточен, а неуспешный не доказывает, что нужно
    # заново выбирать Wi-Fi. Смотрим только локальное состояние ядра.
    unclear = BAD, "нет связи с сервером установки: не удалось проверить состояние сети. Попробуй ещё раз."
    try:
        links = json.loads(run("ip", "-j", "address", "show", timeout=2))
        if not isinstance(links, list) or not links:
            return unclear
        connected = {}
        uncertain = False
        for link in links:
            name, flags, state = link["ifname"], link["flags"], link["operstate"]
            if not isinstance(name, str) or not isinstance(flags, list) or not isinstance(state, str):
                return unclear
            if "LOOPBACK" in flags:
                continue
            if ("UP" in flags and "LOWER_UP" in flags and "NO-CARRIER" not in flags
                    and state in ("UP", "UNKNOWN")):
                connected[name] = {info["family"] for info in link["addr_info"]
                                   if info.get("scope") == "global" and not info.get("tentative")
                                   and not info.get("dadfailed")
                                   and info.get("family") in ("inet", "inet6")}
            elif "UP" in flags and state not in ("DOWN", "LOWERLAYERDOWN") and "NO-CARRIER" not in flags:
                uncertain = True
        if not connected:
            # iwd может уже подтвердить связь с точкой, когда ядро ещё
            # не успело показать готовый интерфейс. Не выдаём ложный совет.
            devices = stations()
            if devices is None or any(state != "disconnected" for _, state in devices) or uncertain:
                return unclear
            return BAD, "нет связи с сервером установки: подключи кабель или выбери Wi-Fi в tropo-install"
        if not any(connected.values()):
            if uncertain:
                return unclear
            return BAD, "Роутер не дал адрес. Подожди или подключи кабель."
        for family, kind in (("-4", "inet"), ("-6", "inet6")):
            routes = json.loads(run("ip", family, "-j", "route", "show", "default", timeout=2))
            if not isinstance(routes, list):
                return unclear
            for row in routes:
                if row.get("dst") != "default":
                    return unclear
                if row.get("type") in ("blackhole", "unreachable", "prohibit", "throw"):
                    continue
                if not isinstance(row.get("dev"), str) or not isinstance(row.get("flags", []), list):
                    uncertain = True       # например, непроверенный multipath
                    continue
                if row["dev"] in connected and kind in connected[row["dev"]] and "linkdown" not in row.get("flags", []):
                    return BAD, "Сеть подключена, но до сервера установки нет связи. Проверь интернет или подключи кабель."
        if uncertain:
            return unclear
        return BAD, "Адрес есть, но роутер не указал путь в интернет. Подожди или подключи кабель."
    except (ValueError, KeyError, TypeError, AttributeError):
        return unclear


def check(installing=False):
    failed = False
    sound = read("/proc/asound/pcm")
    connection = internet()
    wireless = ("", "") if installing and connection[0] == OK else wifi_status()
    for title, (status, detail) in [
        ("Интернет", connection), ("Wi-Fi", wireless), ("Видеокарта", graphics()),
        ("Звук", (UNKNOWN, "выход виден, звук не проигрывал") if "playback" in sound
         else ("не найден", "звуковой карты не видно")),
        ("Память", memory()), ("Место на диске", space()), ("Secure Boot", secure()),
        ("Режим загрузки", (OK, "UEFI" if EFI.exists() else "BIOS")), ("Батарея", battery()),
    ]:
        if not status:
            continue
        print(f"{title}: {status}" + (f" - {detail}" if detail else ""))
        failed |= status == BAD
    return failed


def networks(device):
    output = run("iwctl", "station", device, "get-networks", "rssi-dbms") or ""
    found = []
    for line in output.splitlines():
        match = re.fullmatch(r"\s*(?:>\s+)?(.+?)\s+(psk|open|8021x)\s+(-?\d+)(?:\s*dBm)?\s*", line)
        if match and match[1].isprintable():
            power = int(match[3])
            if power < -150:  # iwctl выдаёт сотые доли дБм.
                power = round(power / 100)
            found.append((power, match[1], match[2], line.lstrip().startswith(">")))
    return sorted(found, reverse=True)


def stored(name, kind, folder):
    """Файл, где iwd держит сеть. Имя с необычными знаками он пишет шестнадцатеричным."""
    stem = name if re.fullmatch(r"[A-Za-z0-9 _-]+", name) else "=" + name.encode().hex()
    return folder / f"{stem}.{kind}"


def time_left(deadline, limit):
    return max(0, min(limit, deadline - time.monotonic()))


def pause(deadline, seconds=0.5):
    time.sleep(time_left(deadline, seconds))


def bus_call(path, interface, method, *args, timeout=5):
    """JSON busctl; имя ошибки он отдельно отдаёт в NOTIFY_SOCKET (BUSERROR).

    stderr — только человеческое описание, не разбираем и не печатаем.
    """
    if timeout <= 0:
        return None, "unknown"
    command = ("busctl", "--json=short", "--no-pager", "--auto-start=no", "--allow-interactive-authorization=no",
               f"--timeout={timeout:.3f}s", "call", IWD_SERVICE, path, interface, method, *args)
    env = {**os.environ, "LC_ALL": "C", "TERM": "dumb"}
    env.pop("NOTIFY_SOCKET", None)
    with tempfile.TemporaryDirectory(prefix="tropo-iwd-") as directory:
        notify = None
        try:
            notify = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            notify.bind(str(Path(directory) / "notify"))
            notify.setblocking(False)
            env["NOTIFY_SOCKET"] = str(Path(directory) / "notify")
        except OSError:
            if notify is not None:
                notify.close()
            notify = None
        try:
            result = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=timeout, env=env)
            if result.returncode:
                if notify is not None:
                    with suppress(OSError):
                        message = notify.recv(512).decode("ascii", errors="replace")
                        match = re.fullmatch(r"BUSERROR=(net\.connman\.iwd\.[A-Za-z]+)\n?", message)
                        if match:
                            return None, match[1].removeprefix(IWD_SERVICE + ".")
                return None, "unknown"
            if not result.stdout.strip():
                return [], ""
            value = json.loads(result.stdout)
            return value["data"], ""
        except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
            return None, "unknown"
        finally:
            if notify is not None:
                notify.close()


def object_path(value):
    return isinstance(value, str) and re.fullmatch(r"/net/connman/iwd(?:/[A-Za-z0-9_]+)+", value) is not None


def properties(objects, path, interface):
    try:
        values = objects[path][IWD_SERVICE + "." + interface]
        return {key: value["data"] for key, value in values.items()}
    except (AttributeError, KeyError, TypeError):
        return {}


class WifiBus:
    def __init__(self, deadline):
        self.deadline = deadline

    def call(self, path, interface, method, *args, limit=5):
        interface = IWD_SERVICE + "." + interface
        return bus_call(path, interface, method, *args, timeout=time_left(self.deadline, limit))

    def objects(self):
        data, error = bus_call("/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects",
                               timeout=time_left(self.deadline, 5))
        if not error and isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
            return data[0]
        return None

    def devices(self):
        objects = self.objects()
        if objects is None:
            return []
        rows = []
        for path in objects:
            device = properties(objects, path, "Device")
            station = properties(objects, path, "Station")
            if object_path(path) and device.get("Powered") is True and station:
                name = device.get("Name")
                if isinstance(name, str) and re.fullmatch(r"[\w.-]+", name):
                    rows.append((path, name, station.get("State")))
        return rows

    def state(self, station):
        objects = self.objects()
        if objects is None:
            return None, None
        state = properties(objects, station, "Station")
        network = properties(objects, state.get("ConnectedNetwork"), "Network")
        if network.get("Device") != station:
            network = {}
        return state.get("State"), (network.get("Name"), network.get("Type"))

    def networks(self, station):
        data, error = self.call(station, "Station", "GetOrderedNetworks")
        if error or not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], list):
            return None
        objects = self.objects()
        if objects is None:
            return None
        result = []
        for row in data[0]:
            if not isinstance(row, list) or len(row) != 2 or not object_path(row[0]) or type(row[1]) is not int:
                return None
            path, signal = row
            props = properties(objects, path, "Network")
            name, kind = props.get("Name"), props.get("Type")
            if not props or props.get("Device") != station:
                return None                 # список уже сменился; отсутствие не доказано
            if isinstance(name, str) and name.isprintable() and kind in ("psk", "open", "8021x"):
                result.append((path, name, kind, round(signal / 100)))
        return result

    def scan(self, station):
        _, error = self.call(station, "Station", "Scan", limit=3)
        # Сразу после запуска iwd ищет сам: на просьбу он отвечает отказом или молчит, но список будет.
        ready = error in ("", "Busy", "InProgress")
        end = min(self.deadline, time.monotonic() + 8)
        for _ in range(16):
            if time_left(end, 1) <= 0:
                break
            objects = self.objects()
            if objects is None:
                return None
            scanning = properties(objects, station, "Station").get("Scanning")
            if scanning is False:
                return self.networks(station) if ready else None
            if scanning is not True:
                return None
            ready = True
            pause(end)
        return None


def find_network(rows, name, kind):
    if rows is None:
        return None
    return next((path for path, ssid, security, _ in rows if (ssid, security) == (name, kind)), None)


def connect(bus, station, name, password, hidden, folder, deadline):
    """До дедлайна только выбранная сеть; пароль не покидает запись iwd."""
    kind = "psk" if password else "open"
    path = stored(name, kind, folder)
    data = ["[Settings]\nHidden=true\n"] if hidden else []
    if password:
        value = re.sub("^ +", lambda m: r"\s" * len(m[0]), password.replace("\\", r"\\"))
        data.append(f"[Security]\nPassphrase={value}\n")
    path.unlink(missing_ok=True)
    if data:
        draft = folder / ".tropo"              # iwd следит за папкой: половину записи он прочесть не должен
        draft.unlink(missing_ok=True)
        with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write("\n".join(data))
        draft.replace(path)
        pause(bus.deadline, 1)

    target = (name, kind)
    visible = not hidden
    lost = False
    returned = False
    tries = 0
    failure = ""
    rejected = False
    success = False
    try:
        for turn in range(100):
            if time_left(bus.deadline, 1) <= 0:
                break
            state, connected = bus.state(station)
            if state == "connected" and connected == target:
                success = True
                return ""
            if state in ("connecting", "roaming", "disconnecting"):
                if turn % 10 == 0:
                    print("Жду ответа от сети…", flush=True)
                pause(bus.deadline)
                continue
            if state not in ("connected", "disconnected"):
                break
            rows = bus.scan(station) if tries or lost or hidden else bus.networks(station)
            selected = find_network(rows, *target)
            if rows is None:
                if turn % 10 == 0:
                    print("Жду ответа от сети…", flush=True)
                pause(bus.deadline)
                continue
            if selected is None:
                # Только после завершённого сканирования, не после одного Failed.
                if not tries and not lost and not hidden:
                    rows = bus.scan(station)
                    if rows is None:
                        pause(bus.deadline)
                        continue
                    if find_network(rows, *target):
                        pause(bus.deadline)
                        continue
                if visible:
                    if not lost:
                        print("Сеть пропала из списка. Ищу её снова…", flush=True)
                    lost = True
                if turn % 10 == 0:
                    print("Продолжаю искать сеть…", flush=True)
                pause(bus.deadline, 2)
                continue
            visible = True
            if lost:
                if tries >= 2 and failure != "NoAgent":
                    return "Сеть снова видна, но подключиться не удалось. Попробуй ещё раз."
                print("Сеть снова видна. Пробую подключиться ещё раз.", flush=True)
                lost = False
                returned = True
            if failure == "NoAgent" and password and rejected and tries > 1 and not returned:
                return "Не удалось подтвердить пароль. Проверь пароль и попробуй ещё раз."
            # NoAgent не запускает соединение, а только сбрасывает запрос секрета.
            # Если сеть вернулась, после этого даём ей одну реальную попытку.
            if tries >= 2 and not (returned and tries == 2 and failure == "NoAgent"):
                break
            tries += 1
            _, failure = bus.call(selected, "Network", "Connect", limit=22)
            rejected |= failure == "Failed"
            pause(bus.deadline)
        if time_left(bus.deadline, 1) > 0:
            state, connected = bus.state(station)
            if state == "connected" and connected == target:
                success = True
                return ""
        if lost or (hidden and not visible):
            if hidden:
                return f"Сеть «{name}» не отвечает. Проверь имя до буквы и подойди ближе к роутеру."
            return "Сеть пропала. Подойди ближе к роутеру или дождись его включения."
        advice = "Проверь пароль, подойди" if password else "Подойди"
        return f"Не удалось подключиться. {advice} ближе к роутеру и попробуй ещё раз."
    finally:
        if not success:
            path.unlink(missing_ok=True)  # иначе отвергнутый пароль iwd проверит снова
            timeout = time_left(deadline, 5)
            if timeout:
                run("systemctl", "restart", "iwd", timeout=timeout)


def active(device):
    output = run("iwctl", "station", device, "show") or ""
    match = re.search(r"^\s*Connected network\s+(.+?)\s*$", output, re.M)
    return match[1] if match else None


def address(bus, station, device, deadline, target=None):
    """Отдельно проверяем связь с точкой, адрес и доступность сервера."""
    print("Жду адрес от роутера, это до 20 секунд.", flush=True)
    end = min(deadline, time.monotonic() + 20)
    configured = False
    checked = False
    for _ in range(40):
        if time_left(end, 1) <= 0:
            break
        state, connected = bus.state(station)
        if state == "disconnected" or (state == "connected" and target is not None and connected != target):
            return "Сеть пропала. Подойди ближе к роутеру или дождись его включения."
        if state is None:
            return "Не удалось проверить подключение."
        if state != "connected":
            pause(end)
            continue
        # Маршрут другого адаптера не доказывает, что выбранная сеть выдала адрес.
        configured = False
        for family in ("-4", "-6"):
            timeout = time_left(end, 2)
            if not timeout:
                break
            routes = run("ip", family, "-j", "route", "show", "default", "dev", device, timeout=timeout)
            timeout = time_left(end, 2)
            if not timeout:
                break
            addresses = run("ip", family, "-j", "address", "show", "dev", device, "scope", "global", timeout=timeout)
            if routes is None or addresses is None:
                return "Не удалось проверить сетевой адрес."
            try:
                routed = bool(json.loads(routes))        # спросили про один адаптер: поля dev в ответе нет
                family_configured = any(info.get("scope") == "global" and not info.get("tentative")
                                        for link in json.loads(addresses) for info in link.get("addr_info", []))
                configured |= family_configured
                checked = True
            except (ValueError, AttributeError, TypeError):
                return "Не удалось проверить сетевой адрес."
            if routed and family_configured:
                print("Проверяю связь с сервером установки.", flush=True)
                for _ in range(2):
                    timeout = time_left(deadline, 6)
                    if timeout and run("curl", "-qfsIL", "-m", str(timeout), MIRROR, timeout=timeout) is not None:
                        return ""
                return "Сеть подключена, но до сервера установки нет связи. Проверь интернет или подключи кабель."
        pause(end)
    if not checked:
        return "Не успел проверить сетевой адрес."
    if configured:
        return "Адрес есть, но роутер не указал путь в интернет. Подожди или подключи кабель."
    return "Роутер не дал адрес. Подожди или подключи кабель."


def finish_wifi(station, device, deadline, target=None):
    while True:
        bus = WifiBus(deadline)
        trouble = address(bus, station, device, deadline, target)
        if not trouble:
            return True
        print(trouble)
        answer = input("r — проверить ещё раз, n — выбрать другую сеть, Enter — пропустить: ").strip().lower()
        if answer == "n":
            return False
        if answer != "r":
            return True
        deadline = time.monotonic() + 90


def wifi_password(hidden):
    # getpass не должен переходить к видимому вводу, даже если терминал неисправен.
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            prompt = "Пароль Wi-Fi, он не виден" + (" (сеть без пароля: просто Enter): " if hidden else ": ")
            return getpass.getpass(prompt)
    except getpass.GetPassWarning:
        print("Не могу скрыть пароль. Открой установщик в обычном терминале.")
        return None


def wifi():
    alternative = "Подключи кабель или раздай интернет с телефона по USB."
    print("Проверяю, доступен ли сервер установки.", flush=True)
    if internet()[0] == OK:
        return
    bus = WifiBus(time.monotonic() + 20)
    devices = bus.devices()
    if not devices:
        print("Нет связи с сервером установки.", alternative)
        return
    station, device, state = next((row for row in devices if row[2] == "connected"), devices[0])
    if state == "connected" and finish_wifi(station, device, time.monotonic() + 90):
        return
    labels = {"psk": "пароль", "open": "без пароля", "8021x": "логин и пароль"}
    while True:
        print("Ищу сети Wi-Fi…", flush=True)
        bus = WifiBus(time.monotonic() + 15)
        for _ in range(8):
            current = next((row for row in bus.devices() if row[1] == device), None)
            if current:
                station = current[0]
                break
            if time_left(bus.deadline, 1) <= 0:
                break
            pause(bus.deadline)
        else:
            current = None
        if current is None:
            print("Wi-Fi сейчас недоступен.", alternative)
            return
        choices = bus.scan(station) or []
        if not choices:
            print("Не нашёл сетей Wi-Fi.", alternative)
        other = str(len(choices) + 1)
        for i, (_, name, kind, power) in enumerate(choices, 1):
            print(f"{i}. {name} ({power} дБм, {labels[kind]})")
        print(f"{other}. Моей сети нет в списке")
        answer = input("Номер сети Wi-Fi или Enter для пропуска: ").strip()
        if not answer:
            return
        hidden = answer == other
        if hidden:
            name, kind = input("Введи имя скрытой сети Wi-Fi: "), "psk"
            if not name.isprintable() or not 0 < len(name.encode()) <= 32:
                print("Проверь имя сети и попробуй ещё раз.")
                continue
        elif answer in {str(i) for i in range(1, len(choices) + 1)}:
            _, name, kind, _ = choices[int(answer) - 1]
        else:
            continue
        if kind == "8021x":
            print("Здесь нельзя войти в сеть с логином и паролем.", alternative)
            continue
        password = ""
        if kind == "psk":
            password = wifi_password(hidden)
            if password is None:
                continue
            if (password or not hidden) and not re.fullmatch("[ -~]{8,63}", password):
                print("Пароль Wi-Fi это от 8 до 63 латинских букв, цифр и знаков. Попробуй ещё раз.")
                continue
        print("Ищу сеть." if hidden else "Подключаюсь.", flush=True)
        start = time.monotonic()
        bus = WifiBus(start + 60)
        if trouble := connect(bus, station, name, password, hidden, IWD, start + 65):
            print(trouble)
            continue
        print("Wi-Fi подключён.", flush=True)
        if finish_wifi(station, device, start + 90, (name, "psk" if password else "open")):
            return


def profile(name, kind, folder):
    # Список байтов сохраняет пробелы, кавычки и точки с запятой в имени сети.
    ssid = "".join(f"{b};" for b in name.encode())
    settings = read(stored(name, kind, folder))
    data = f"[connection]\nid=Wi-Fi\ntype=wifi\nautoconnect=true\n\n[wifi]\nssid={ssid}\n"
    if re.search(r"^Hidden=(?:true|1)$", settings, re.M):
        data += "hidden=true\n"                # без этого NetworkManager скрытую сеть не ищет
    if kind == "open":
        return data
    if kind != "psk":
        return None
    password = re.search(r"^Passphrase=(.+)$", settings, re.M) or re.search(r"^PreSharedKey=([\da-fA-F]{64})$", settings, re.M)
    if password:
        return data + f"\n[wifi-security]\nkey-mgmt=wpa-psk\npsk={password[1]}\n"
    return None


def transfer(target, folder=IWD):
    for device, state in stations() or []:
        if state != "connected":
            continue
        current = active(device)
        for _, name, kind, selected in networks(device):
            if selected and current == name and (data := profile(name, kind, folder)):
                target.mkdir(parents=True, exist_ok=True)
                with os.fdopen(os.open(target / "tropo.nmconnection", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                    f.write(data)
                return
        print("Не смог перенести Wi-Fi. После установки подключись заново.")


OPTIONS = {"ntfs": ("ntfs3", ""), "ntfs3": ("ntfs3", ""), "ext4": ("ext4", "noload"),
           "ext3": ("ext3", "noload"), "ext2": ("ext2", ""), "btrfs": ("btrfs", "rescue=nologreplay"),
           "xfs": ("xfs", "norecovery"), "vfat": ("vfat", ""), "exfat": ("exfat", "")}


def inspect(node, root):
    fs, extra = OPTIONS[node["fstype"].lower()]
    options = "loop,ro,nosuid,nodev,noexec,noatime" + ("," + extra if extra else "")
    if run("mount", "-i", "-t", fs, "-o", options, "/dev/" + node["name"], str(root)) is None:
        return None
    try:
        windows = (root / "Windows/System32").is_dir()
        usage = shutil.disk_usage(root)
        return windows, usage.used
    except OSError:
        return None
    finally:
        if run("umount", str(root)) is None:
            raise SystemExit("Не удалось отключить раздел. Установка остановлена.")


def contents(disk):
    nodes = tree("/dev/" + disk)
    details = []
    used = 0
    incomplete = False
    tmp = tempfile.mkdtemp(dir="/run")
    try:
        for node in walk(nodes[0]) if nodes else []:
            fs = (node.get("fstype") or "").lower()
            if fs == "bitlocker":
                details.append("BitLocker, раздел зашифрован")
            elif fs in OPTIONS and not any(node.get("mountpoints") or []):
                result = inspect(node, Path(tmp))
                if result is None:
                    incomplete = True
                    if fs.startswith("ntfs"):
                        details.append("NTFS, возможно Windows")
                    continue
                windows, size = result
                if windows:
                    details.append("Windows")
                used += size
            elif fs or node["type"] == "part":
                incomplete = True
    finally:
        Path(tmp).rmdir()
    if used:
        size = f"{used / 10**9:.1f}".removesuffix(".0").replace(".", ",")
        details.append(f"файлы и данные системы занимают около {size} ГБ" if size != "0" else "есть файлы или данные системы")
    if nodes and not details and not incomplete:
        print("Разделов на диске нет, похоже, он пустой.")
        return
    if incomplete or not details:
        details.append("не всё удалось проверить" if details else "не смог проверить содержимое")
    print("На диске " + ", ".join(details) + ".")


def main(command):
    if command in ("check", "report"):
        failed = check(installing=command == "report")
        return 2 if failed and command == "report" else 0
    if command == "disks":
        for name in disks() or {}:
            print(name)
    elif command == "wifi":
        wifi()
    elif command == "transfer":
        transfer(Path("/mnt/etc/NetworkManager/system-connections"))
    elif command == "contents":
        contents(sys.argv[2])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
