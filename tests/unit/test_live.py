import io
import json
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from install import live

SSID = 'Дом "Wi Fi"'
DISK = dict(name="vda", type="disk", size=64 * 2**30, ro=False)
USB = dict(DISK, name="sdb", children=[dict(name="sdb1", mountpoints=["/run/archiso/bootmnt"])])


class Live(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory(dir="."))
        self.root = Path(tmp)
        self.efi = self.root / "efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"
        self.efi.parent.mkdir()
        self.efi.write_bytes(bytes(5))
        self.enterContext(patch.object(live, "EFI", self.root))
        self.enterContext(patch.object(live, "MODELS", Path("src/share/models.toml")))
        self.enterContext(patch.object(Path, "glob", return_value=[]))
        self.out = self.enterContext(redirect_stdout(io.StringIO()))
        self.commands = {
            "lsblk": json.dumps({"blockdevices": [USB, DISK]}),
            "rfkill": "wlan unblocked unblocked",
            "lspci": "00:02.0 VGA [0300]: Intel [8086:1234]\n\tKernel driver in use: i915",
            "iwctl station wlan0 get-networks rssi-dbms": f"Cafe open -8400\n > {SSID}    psk   -3700",
            "iwctl station wlan0 show": f" Connected network   {SSID}\n",
            "iwctl station list": " wlan0 connected no", "systemctl": "",
            "curl": "HTTP/2 200",
        }
        self.run_mock = self.enterContext(patch.object(live, "run", side_effect=self.fake))

    def fake(self, *args, **_):
        return self.commands[" ".join(args) if args[0] == "iwctl" else args[0]]

    def test_one_lost_connection_is_not_offline(self):
        self.enterContext(patch.object(live.time, "sleep"))
        self.run_mock.side_effect = [None, "HTTP/2 200"]
        self.assertEqual(live.internet(), (live.OK, "сервер установки доступен"))
        self.assertEqual([c.args[0] for c in self.run_mock.call_args_list], ["curl", "curl"])

    def internet_case(self, links, route4=(), route6=(), stations=""):
        self.run_mock.reset_mock()
        def fake(*args, **_):
            if args[0] == "curl":
                self.assertEqual(args, ("curl", "-qfsIL", "-m", "6", live.MIRROR))
                return None
            if args == ("ip", "-j", "address", "show"):
                return json.dumps(links) if links is not None else None
            if args == ("ip", "-4", "-j", "route", "show", "default"):
                return json.dumps(route4) if route4 is not None else None
            if args == ("ip", "-6", "-j", "route", "show", "default"):
                return json.dumps(route6) if route6 is not None else None
            if args == ("iwctl", "station", "list"):
                return stations
            raise AssertionError(args)
        self.run_mock.side_effect = fake
        with patch.object(live.time, "sleep"), self.assert_no_write():
            status, text = live.internet()
        self.assertEqual(status, live.BAD)  # Сервер действительно не ответил.
        self.assertEqual(sum(call.args[0] == "curl" for call in self.run_mock.call_args_list), 3)
        return text

    @staticmethod
    def link(name="wlan0", up=True, family="inet", *, tentative=False):
        return {"ifname": name, "flags": ["BROADCAST", "MULTICAST", "UP", "LOWER_UP"] if up else
                ["NO-CARRIER", "BROADCAST", "MULTICAST", "UP"],
                "operstate": "UP" if up else "DOWN",
                "addr_info": [{"family": family, "local": "192.0.2.2" if family == "inet" else "2001:db8::2",
                               "scope": "global", "tentative": tentative}] if family else []}

    def test_internet_connected_and_route_no_server(self):
        for name, family in (("wlan0", "inet"), ("eth0", "inet"), ("eth0", "inet6")):
            with self.subTest(name=name, family=family):
                route = [{"dst": "default", "dev": name, "flags": []}]
                text = self.internet_case([self.link(name, family=family)],
                                          route if family == "inet" else [], route if family == "inet6" else [])
                self.assertIn("Сеть подключена, но до сервера установки нет связи", text)
                self.assertNotIn("выбери Wi-Fi", text)
                self.assertNotIn(name, text)

    def test_internet_connected_no_address_or_route(self):
        for link in (self.link(family=None), self.link(family="inet6", tentative=True)):
            self.assertIn("Роутер не дал адрес", self.internet_case([link]))
        route = [{"dst": "default", "dev": "eth9", "flags": []}]
        self.assertIn("Адрес есть, но роутер не указал путь",
                      self.internet_case([self.link()], route))
        self.assertIn("Адрес есть, но роутер не указал путь", self.internet_case([self.link()]))

    def test_internet_disconnected_or_uncertain(self):
        self.assertIn("выбери Wi-Fi", self.internet_case([self.link(up=False, family=None)],
                                                         stations=" wlan0 disconnected no"))
        for links, stations in ((None, ""), (["bad JSON shape"], ""),
                                ([self.link(up=False, family=None)], None),
                                ([self.link(up=False, family=None)], " wlan0 connected no"),
                                ([self.link(up=False, family=None)], " wlan0 connecting no")):
            self.assertIn("не удалось проверить состояние сети", self.internet_case(links, stations=stations))
        for routes in (None, [{}], [{"dst": "default", "nexthops": []}]):
            self.assertIn("не удалось проверить состояние сети", self.internet_case([self.link()], route4=routes))
        self.assertIn("не указал путь", self.internet_case([self.link()],
                      route4=[{"dst": "default", "dev": "wlan0", "flags": ["linkdown"]}]))

    def assert_no_write(self):
        return patch.object(Path, "write_text", side_effect=AssertionError)

    @patch.object(live, "read", side_effect=lambda p: "playback" if "pcm" in str(p) else "MemTotal: 8000000 kB")
    def test_check_read_only(self, _read):
        with patch.object(subprocess, "run", side_effect=AssertionError), self.assert_no_write():
            self.assertEqual(live.main("check"), 0)
        lines = self.out.getvalue().splitlines()
        self.assertEqual(len(lines), 8)
        for word in ("i915", "qwen3.5:2b", "vda", "Wi-Fi: работает", "UEFI"):
            self.assertIn(word, self.out.getvalue())
        self.assertNotIn("sdb", self.out.getvalue())
        self.assertEqual({c.args[0] for c in self.run_mock.call_args_list}, {"lsblk", "curl", "lspci", "iwctl", "rfkill"})
        self.assertIn(("iwctl", "station", "list"), [c.args for c in self.run_mock.call_args_list])

    def test_no_radio(self):
        self.commands.update({"iwctl station list": "", "rfkill": ""})
        self.assertEqual(live.wifi_status()[0], "не найден")
        self.commands["rfkill"] = "wlan unblocked blocked"
        self.assertEqual(live.wifi_status()[0], live.BAD)

    def test_old_gpu(self):
        self.commands["lspci"] = "01:00.0 VGA [0300]: GTX 1060 [10de:1c03]"
        status, description = live.graphics()
        self.assertEqual(status, live.UNKNOWN)
        self.assertIn("не ставится", description)

    def test_gpu_names(self):
        card = "2d:00.0 VGA compatible controller [0300]: {}\n\tSubsystem: Palit [1569:f296]\n\tKernel driver in use: {}"
        nvidia = card.format("NVIDIA Corporation AD103 [GeForce RTX 4080] [10de:2704]", "nouveau")
        intel = card.format("Intel Corporation UHD Graphics 620 [8086:5917]", "i915")
        for text, status, words in ((nvidia, live.LATER, ["NVIDIA GeForce RTX 4080", "nvidia-open"]),
                                    (intel, live.OK, ["UHD Graphics 620, i915"]),
                                    (intel + "\n" + nvidia, live.LATER, ["620", "4080"])):
            self.commands["lspci"] = text
            got, said = live.graphics()
            self.assertEqual(got, status)
            for word in words:
                self.assertIn(word, said)

    def test_secure_boot(self):
        self.efi.write_bytes(bytes(4) + b"\1")
        self.assertEqual(live.main("report"), 2)
        self.assertIn("Secure Boot: не заработает", self.out.getvalue())
        self.efi.unlink()
        self.assertEqual(live.secure()[0], live.UNKNOWN)
        self.efi.with_name("BootOrder-8be4df61").touch()          # прошивка без Secure Boot: пугать нечем
        self.assertEqual(live.secure()[0], "не мешает")
        with patch.object(Path, "iterdir", side_effect=PermissionError):
            self.assertEqual(live.secure()[0], live.UNKNOWN)
        shutil.rmtree(self.efi.parent)                            # прошивка не показала папку: проверка не должна упасть
        self.assertEqual(live.secure()[0], live.UNKNOWN)
        self.assertIn(live.main("report"), (0, 2))
        self.assertIn("Secure Boot: не смог проверить", self.out.getvalue())

    def test_transfer(self):
        settings = self.root / ("=" + SSID.encode().hex() + ".psk")
        settings.write_text("[Security]\nPassphrase=test secret\n")
        live.transfer(self.root, self.root)
        target = self.root / "tropo.nmconnection"
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertIn("psk=test secret", target.read_text())
        self.assertIn("ssid=" + "".join(f"{b};" for b in SSID.encode()), target.read_text())
        self.assertNotIn("test secret", self.out.getvalue())

    # Станция iwd в отдельной подмене D-Bus. Имена и типы приходят структурой,
    # не английской таблицей или причиной, которую придумал тест.
    station = "/net/connman/iwd/0/1"
    service = live.IWD_SERVICE + "."
    radio = True
    cable = False
    online = True
    route4 = True
    route6 = False
    ip4 = True
    ip6 = False
    address_after = 0
    busy = 0

    def choose_wifi(self, answers, *passwords, listing=(), active="", outcomes=(), scans=(), auto=True, slowdown=0):
        """Подмена busctl; исходы Connect и завершённые Scan независимы от секретов."""
        calls, connect_calls = [], []
        clock = [0.0]
        self.elapsed = clock
        rows = list(listing)
        scan_steps = iter(scans)
        replies = iter(outcomes)
        connected = [""]
        attempt = [0]

        def variants(**props):
            return {key: {"data": value} for key, value in props.items()}

        def path_for(name, kind):
            return self.station + "/" + name.encode().hex() + "_" + kind

        def bus(path, interface, method, *args, timeout=5):
            calls.append((path, interface, method, args, timeout))
            if timeout <= 0:
                return None, "unknown"
            if slowdown and password_times:
                clock[0] += min(timeout, slowdown)
            if method == "GetManagedObjects":
                if not self.radio:
                    return [{}], ""
                written = [p for p in self.root.iterdir() if p.suffix in (".psk", ".open")]
                if active and auto and written and not connected[0]:
                    connected[0] = active
                if active and auto and not written and not connected[0] and connect_calls:
                    connected[0] = active
                # Открытый Wi-Fi без профиля и заранее подключённая сеть разделены.
                state = {"State": "connected" if connected[0] else "disconnected", "Scanning": clock[0] < self.busy}
                all_rows = list(rows)
                if connected[0]:
                    kind = next((k for n, k, _ in rows if n == connected[0]), None)
                    if kind is None:
                        kind = "psk" if live.stored(connected[0], "psk", self.root).exists() else "open"
                        all_rows.append((connected[0], kind, -40))
                    state["ConnectedNetwork"] = path_for(connected[0], kind)
                result = {self.station: {self.service + "Device": variants(Powered=True, Name="wlan0"),
                                        self.service + "Station": variants(**state)}}
                for name, kind, _ in all_rows:
                    result[path_for(name, kind)] = {self.service + "Network":
                                                   variants(Name=name, Type=kind, Device=self.station)}
                return [result], ""
            if method == "GetOrderedNetworks":
                return [[[path_for(n, k), signal * 100] for n, k, signal in rows]], ""
            if method == "Scan":
                change = next(scan_steps, None)
                if change == "error":
                    return None, "Failed"
                if change in ("unknown", "InProgress"):         # так отвечает iwd сразу после запуска
                    self.busy = clock[0] + 2
                    return None, change
                if change is not None:
                    rows[:] = change
                return [], ""
            if method == "Connect":
                connect_calls.append(path)
                reply = next(replies, "Failed")
                if reply == "ok":
                    connected[0] = next(n for n, k, _ in rows if path == path_for(n, k))
                    return [], ""
                return None, reply
            raise AssertionError((path, interface, method))

        def fake(*args, **_):
            if args[0] == "curl":
                return "HTTP/2 200" if self.cable or (connected[0] and self.online) else None
            if args[0] == "systemctl":
                connected[0] = ""
                return ""
            if args[0] == "ip":
                ipv6 = args[1] == "-6"
                if args[3] == "route":
                    attempt[0] += not ipv6
                    ready = attempt[0] > self.address_after and (self.route6 if ipv6 else self.route4)
                    # Про один адаптер ip отвечает без поля dev.
                    return json.dumps([{"dst": "default", "gateway": "192.0.2.254"}] if ready else [])
                ready = attempt[0] > self.address_after and (self.ip6 if ipv6 else self.ip4)
                return json.dumps([{"addr_info": [{"scope": "global", "local": "192.0.2.1"}]}] if ready else [])
            return self.fake(*args)

        self.run_mock.side_effect = fake
        prompt_times, password_times = [], []
        input_answers = iter(answers)
        secrets = iter(passwords)

        def ask(_):
            prompt_times.append(clock[0])
            return next(input_answers)

        def secret(_):
            password_times.append(clock[0])
            return next(secrets)

        def sleep(seconds):
            clock[0] += seconds

        with (patch.object(live, "IWD", self.root), patch.object(live.time, "sleep", side_effect=sleep),
              patch.object(live.time, "monotonic", side_effect=lambda: clock[0]), patch.object(live, "bus_call", side_effect=bus),
              patch("builtins.input", side_effect=ask), patch.object(live.getpass, "getpass", side_effect=secret)):
            live.wifi()
        self.prompt_times, self.password_times = prompt_times, password_times
        self.bus_calls = calls
        self.route_checks = attempt[0]
        return connect_calls

    def test_wrong_password(self):
        connects = self.choose_wifi(["1", ""], "nevernyj", listing=[(SSID, "psk", -37)], outcomes=["Failed", "NoAgent"])
        self.assertEqual(len(connects), 2)
        self.assertIn("-37 дБм", self.out.getvalue())
        self.assertIn("Проверь пароль", self.out.getvalue())
        self.assertEqual([p.name for p in self.root.iterdir()], ["efivars"])
        # iwd держит отвергнутый пароль в памяти; удалённой записи для этого мало.
        self.assertIn(("systemctl", "restart", "iwd"), [c.args for c in self.run_mock.call_args_list])

    def test_wrong_then_correct(self):
        connects = self.choose_wifi(["1", "1"], "nevernyj", "correctsecret",
                                    listing=[(SSID, "psk", -37)], auto=False, outcomes=["Failed", "NoAgent", "ok"])
        self.assertEqual(len(connects), 3)
        self.assertIn("Проверь пароль", self.out.getvalue())
        self.assertIn("Wi-Fi подключён", self.out.getvalue())
        self.assertEqual(live.stored(SSID, "psk", self.root).read_text(), "[Security]\nPassphrase=correctsecret\n")
        self.assertEqual(sum(call.args == ("systemctl", "restart", "iwd") for call in self.run_mock.call_args_list), 1)

    def test_password_is_not_shown(self):
        self.choose_wifi(["1", "1"], "short", " parol iz\\doma", listing=[(SSID, "psk", -37)], active=SSID)
        path = self.root / ("=" + SSID.encode().hex() + ".psk")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.read_text(), "[Security]\nPassphrase=\\sparol iz\\\\doma\n")
        for word in ("от 8 до 63", "Wi-Fi подключён"):
            self.assertIn(word, self.out.getvalue())
        self.assertNotIn("parol", self.out.getvalue() + str(self.run_mock.call_args_list) + str(self.bus_calls))
        self.assertIn("\npsk=\\sparol iz\\\\doma\n", live.profile(SSID, "psk", self.root))
        self.assertNotIn("hidden", live.profile(SSID, "psk", self.root))

    def test_open_wifi(self):
        self.choose_wifi(["1"], listing=[("Cafe", "open", -40)], active="Cafe")
        self.assertEqual([p.name for p in self.root.iterdir()], ["efivars"])
        self.assertIn("Wi-Fi подключён", self.out.getvalue())

    def test_waits_for_address(self):
        self.address_after = 12
        self.choose_wifi(["1"], listing=[("Cafe", "open", -40)], active="Cafe")
        self.assertEqual(self.route_checks, 13)
        self.assertIn("Wi-Fi подключён.\nЖду адрес от роутера", self.out.getvalue())
        self.assertNotIn("не дал адрес", self.out.getvalue())
        self.out.truncate(self.out.seek(0))
        self.address_after = 100
        self.choose_wifi(["1", ""], listing=[("Cafe", "open", -40)], active="Cafe")
        self.assertIn("Роутер не дал адрес", self.out.getvalue())
        self.assertNotIn("Не удалось подтвердить пароль", self.out.getvalue())
        self.out.truncate(self.out.seek(0))
        self.address_after = 0
        self.route4 = self.ip4 = False
        self.route6 = self.ip6 = True
        self.choose_wifi(["1"], listing=[("Cafe", "open", -40)], active="Cafe")
        self.assertNotIn("не дал адрес", self.out.getvalue())

    def test_hidden_wifi(self):
        name = SSID + "; $(id)"
        self.choose_wifi(["1", name], "parol iz doma", active=name)
        for word in ("Моей сети нет в списке", "кабель", "телефона по USB", "Wi-Fi подключён"):
            self.assertIn(word, self.out.getvalue())
        text = (self.root / ("=" + name.encode().hex() + ".psk")).read_text()
        self.assertEqual(text, "[Settings]\nHidden=true\n\n[Security]\nPassphrase=parol iz doma\n")
        self.assertIn("\nhidden=true\n", live.profile(name, "psk", self.root))
        self.root.joinpath("=" + name.encode().hex() + ".psk").unlink()
        self.choose_wifi(["1", "Cafe"], "", active="Cafe")
        self.assertEqual((self.root / "Cafe.open").read_text(), "[Settings]\nHidden=true\n")
        self.assertIn("\nhidden=true\n", live.profile("Cafe", "open", self.root))

    def test_hidden_wifi_refused(self):
        self.assertEqual(self.choose_wifi(["1", "Cafe", ""], "parol123"), [])
        self.assertIn("Сеть «Cafe» не отвечает. Проверь имя", self.out.getvalue())
        self.assertNotIn("Не удалось подтвердить пароль", self.out.getvalue())
        self.choose_wifi(["1", "bad\x1b[2J", "1", "ю" * 17, "1", "", ""])
        self.assertEqual(self.out.getvalue().count("Проверь имя сети"), 3)
        self.assertNotIn("\x1b", self.out.getvalue())
        self.assertEqual([p.name for p in self.root.iterdir()], ["efivars"])

    def test_cable_without_wifi(self):
        self.radio = False
        self.choose_wifi([])
        self.assertIn("Нет связи с сервером установки", self.out.getvalue())
        self.out.truncate(self.out.seek(0))
        self.cable = True
        self.choose_wifi([])
        self.assertNotIn("Wi-Fi", self.out.getvalue())
        self.assertEqual(self.bus_calls, [])
        self.radio = True
        self.choose_wifi([])
        self.assertEqual(self.bus_calls, [])

    def test_cable_no_internet_wifi_available(self):
        self.choose_wifi(["1"], listing=[("Cafe", "open", -40)], active="Cafe")
        self.assertIn("1. Cafe", self.out.getvalue())

    def test_install_report_ignores_disabled_wifi_when_online(self):
        self.commands.update({"iwctl station list": "", "rfkill": "wlan unblocked blocked"})
        self.assertEqual(live.main("report"), 0)
        self.assertNotIn("Wi-Fi", self.out.getvalue())
        self.out.truncate(self.out.seek(0))
        self.assertEqual(live.main("check"), 0)
        self.assertIn("Wi-Fi: не заработает", self.out.getvalue())

    def test_enterprise_wifi(self):
        self.assertEqual(self.choose_wifi(["1", ""], listing=[("Office", "8021x", -30)]), [])
        for word in ("кабель", "телефона по USB", "Моей сети нет в списке"):
            self.assertIn(word, self.out.getvalue())

    def test_network_disappeared(self):
        listing = [(SSID, "psk", -37)]
        connects = self.choose_wifi(["1", ""], "correctpass", listing=listing, outcomes=["Failed"],
                                    scans=[listing, []])
        self.assertEqual(len(connects), 1)
        self.assertIn("Сеть пропала", self.out.getvalue())
        self.assertNotIn("Не удалось подтвердить пароль", self.out.getvalue())

    def test_network_returned(self):
        listing = [(SSID, "psk", -37)]
        connects = self.choose_wifi(["1"], "correctpass", listing=listing, outcomes=["Failed", "ok"],
                                    scans=[listing, [], listing], auto=False)
        self.assertEqual(len(connects), 2)
        self.assertEqual(connects[0], connects[1])
        self.assertIn("Сеть снова видна. Пробую подключиться ещё раз.", self.out.getvalue())
        self.assertIn("Wi-Fi подключён", self.out.getvalue())
        self.assertNotIn("Не удалось подтвердить пароль", self.out.getvalue())

    def test_return_after_handshake_needs_same_profile(self):
        listing = [(SSID, "psk", -37)]
        connects = self.choose_wifi(["1"], "correctpass", listing=listing, outcomes=["Failed", "NoAgent", "ok"],
                                    scans=[listing, [], listing], auto=False)
        self.assertEqual(len(connects), 3)
        self.assertIn("Wi-Fi подключён", self.out.getvalue())
        self.assertNotIn("Не удалось подтвердить пароль", self.out.getvalue())

    def test_attempt_deadline(self):
        listing = [(SSID, "psk", -37)]
        self.choose_wifi(["1", ""], "correctpass", listing=listing, outcomes=["Failed", "NoAgent"],
                         slowdown=5, auto=False)
        # Одна попытка считается с ввода секрета до нового выбора, даже вместе с пересканированием.
        self.assertLessEqual(self.prompt_times[-1] - self.password_times[0], 90)
        self.assertTrue(all(call[-1] <= 22 for call in self.bus_calls))

    def test_generic_and_no_agent_are_not_password_failure(self):
        listing = [(SSID, "psk", -37)]
        for outcomes in (["Failed", "Failed"], ["NoAgent", "NoAgent"], ["Busy", "Timeout"]):
            self.choose_wifi(["1", ""], "correctpass", listing=listing, outcomes=outcomes)
            self.assertIn("Не удалось подключиться", self.out.getvalue())
            self.assertNotIn("Не удалось подтвердить пароль", self.out.getvalue())
            self.out.truncate(self.out.seek(0))

    def test_scan_error_is_not_disappearance(self):
        listing = [(SSID, "psk", -37)]
        self.choose_wifi(["1", ""], "correctpass", listing=listing, outcomes=["Failed", "Failed"],
                         scans=[listing, "error", listing, listing])
        self.assertNotIn("Сеть пропала", self.out.getvalue())
        self.assertNotIn("Не удалось подтвердить пароль", self.out.getvalue())

    def test_waits_for_scan_after_restart(self):
        for answer in ("unknown", "InProgress"):
            with self.subTest(answer):
                self.busy = 0
                self.choose_wifi([""], listing=[(SSID, "psk", -37)], scans=[answer])
                self.assertIn(SSID, self.out.getvalue())
                self.assertNotIn("Не нашёл сетей", self.out.getvalue())
                self.out.truncate(self.out.seek(0))

    def test_address_without_route(self):
        self.route4 = False
        self.choose_wifi(["1", ""], listing=[("Cafe", "open", -40)], active="Cafe")
        self.assertIn("Адрес есть, но роутер не указал путь", self.out.getvalue())
        self.assertNotIn("Роутер не дал адрес", self.out.getvalue())

    def test_password_never_falls_back_to_echo(self):
        with patch.object(live.getpass, "getpass", side_effect=live.getpass.GetPassWarning):
            self.assertIsNone(live.wifi_password(False))
        self.assertIn("Не могу скрыть пароль", self.out.getvalue())

    def test_address_but_no_server(self):
        self.online = False
        self.choose_wifi(["1", ""], listing=[("Cafe", "open", -40)], active="Cafe")
        self.assertIn("до сервера установки нет связи", self.out.getvalue())
        self.assertNotIn("Роутер не дал адрес", self.out.getvalue())
        self.assertNotIn("Не удалось подтвердить пароль", self.out.getvalue())

    def test_address_retry_no_password(self):
        self.address_after = 45
        self.choose_wifi(["1", "r"], "correctpass", listing=[(SSID, "psk", -37)], active=SSID)
        self.assertIn("Роутер не дал адрес", self.out.getvalue())
        self.assertIn("Проверяю связь с сервером установки", self.out.getvalue())
        self.assertEqual(live.stored(SSID, "psk", self.root).read_text(), "[Security]\nPassphrase=correctpass\n")

    def test_bus_error_name_not_message(self):
        with patch.object(live.socket, "socket") as sock, patch.object(subprocess, "run") as child:
            sock.return_value.recv.return_value = b"BUSERROR=net.connman.iwd.NoAgent"
            child.return_value = subprocess.CompletedProcess([], 1, "", "wrong text, not an error name")
            self.assertEqual(live.bus_call(self.station, self.service + "Network", "Connect"), (None, "NoAgent"))
            sock.return_value.recv.side_effect = OSError
            self.assertEqual(live.bus_call(self.station, self.service + "Network", "Connect"), (None, "unknown"))
            self.assertIn("--json=short", child.call_args.args[0])
            self.assertIn("NOTIFY_SOCKET", child.call_args.kwargs["env"])
            self.assertNotIn("wrong text", self.out.getvalue())

    def test_empty_disk(self):
        self.commands["lsblk"] = json.dumps({"blockdevices": [DISK]})
        with patch.object(live.tempfile, "mkdtemp", return_value=str(self.root / "fake")), patch.object(Path, "rmdir"):
            live.contents("vda")
        self.assertIn("пустой", self.out.getvalue())

    def test_contents(self):
        parts = [dict(name="vda1", type="part", fstype="ntfs"), dict(name="vda2", type="part", fstype="BitLocker")]
        self.commands.update(lsblk=json.dumps({"blockdevices": [dict(DISK, children=parts)]}), mount="", umount="")
        with (patch.object(live.tempfile, "mkdtemp", return_value=str(self.root / "fake")),
              patch.object(Path, "is_dir", return_value=True), patch.object(Path, "rmdir"),
              patch.object(live.shutil, "disk_usage", return_value=Mock(used=120 * 10**9))):
            live.contents("vda")
        for word in ("BitLocker", "Windows", "120 ГБ"):
            self.assertIn(word, self.out.getvalue())
        mounts = [c.args for c in self.run_mock.call_args_list if c.args[0] == "mount"]
        self.assertEqual(len(mounts), 1)
        self.assertIn("/dev/vda1", mounts[0])
        self.assertIn("ro", mounts[0][5].split(","))


class Installer(unittest.TestCase):
    def test_first_command(self):
        finish = Path("install/tropo-install").read_text().split('step "Готово"')[-1]

        def message(desktop):
            script = 'declare -A A=([desktop]="$1")\n' + finish
            return subprocess.check_output(["bash", "-c", script, "install", desktop], text=True)

        self.assertIn("Начать: tropo.", message("yes"))
        self.assertNotIn("htop", message("yes"))
        self.assertIn('tropo do "поставь htop"', message("no"))
        self.assertIn("как дела", message("no"))

    def simulate(self, *args):
        # Только начало установщика. Даже при поломке проверки разметка сюда не попадает.
        script = Path("install/tropo-install").read_text().split("    [[ -n $(disks) ]]")[0] + "    exit 99\nfi\n"
        script = script.replace("/usr/share/tropo-install", "src/share").replace("/run/archiso", "src/share")
        script = script.replace("[[ $EUID == 0 ]]", "true")
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            stub = Path(tmp) / "python3"
            stub.write_text('#!/bin/bash\necho "$@"\nif [[ $3 == report ]]; then exit 2; fi\n')
            stub.chmod(0o700)
            result = subprocess.run(["/bin/bash", "-c", "clear() { :; }\n" + script, "install", *args],
                                    env={"PATH": tmp}, input="\n", text=True, capture_output=True, timeout=5)
        return result

    def test_check_exits_before_questions(self):
        result = self.simulate("--check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "-IB src/share/live.py check")

    def test_intro_before_network(self):
        result = self.simulate()
        intro = ("Сначала проверю интернет и компьютер, потом спрошу, на какой диск поставить систему. "
                 "До этого диск не трогаю.")
        self.assertLess(result.stdout.index(intro), result.stdout.index("live.py wifi"))
        self.assertLess(result.stdout.index(intro), result.stdout.index("весь диск целиком"))

    def test_bad_default_is_no(self):
        result = self.simulate()
        self.assertLess(result.stdout.index("live.py wifi"), result.stdout.index("live.py report"))
        self.assertIn("Отменил", result.stderr)
        self.assertEqual(result.returncode, 1)
