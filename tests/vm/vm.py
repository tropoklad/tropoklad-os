#!/usr/bin/env python3
"""Проверка образа в виртуальной машине: ставит систему на пустой диск и гоняет сценарии.

    sudo python3 tests/vm/vm.py core    образ.iso [куда-складывать]   система без рабочего стола
    sudo python3 tests/vm/vm.py boot    образ.iso [куда-складывать]   вход в снимок из меню загрузки, старый BIOS
    sudo python3 tests/vm/vm.py brain   образ.iso [куда-складывать]   агент с настоящей нейросетью
    sudo python3 tests/vm/vm.py brain-fake образ.iso [куда-складывать]   те же проверки с подставной моделью
    sudo python3 tests/vm/vm.py crew    образ.iso [куда-складывать]   поручения и продолжение после перезагрузки
    sudo python3 tests/vm/vm.py desktop образ.iso [куда-складывать]   установка вопросами и Plasma

Нужны KVM, qemu-system-x86, qemu-utils, ovmf. Образ не меняем: сценарий попадает внутрь через
systemd credentials и общую папку, вывод идёт в последовательный порт.
"""

from __future__ import annotations

import base64
import json
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
OVMF = Path("/usr/share/OVMF")

UNIT = """[Unit]
Wants=network-online.target
After=network-online.target {after}
[Service]
Type=exec
StandardOutput=append:/dev/ttyS0
StandardError=inherit
ExecStartPre=/usr/bin/mkdir -p /run/test
ExecStartPre=/usr/bin/mount -t 9p -o trans=virtio,version=9p2000.L test /run/test
ExecStart=/usr/bin/bash /run/test/{script}
"""


class Fail(Exception):
    pass


class VM:
    def __init__(self, work: Path, out: Path, disk: Path):
        self.work, self.out, self.disk = work, out, disk
        self.share = work / "share"
        shutil.copytree(HERE / "guest", self.share, dirs_exist_ok=True)
        self.vars = work / "vars.fd"
        if not self.vars.exists():
            shutil.copy(OVMF / "OVMF_VARS_4M.fd", self.vars)

    def run(self, script: str, *, uefi: bool, iso: Path | None = None, timeout: int = 600,
            keys: list[tuple[float, str]] | None = None, after: str = "", stage: str = "") -> str:
        """Один запуск машины от включения до выключения. keys: через сколько секунд какую клавишу."""
        name = f"{len(list(self.out.glob('*.log'))) + 1:02}-{script.removesuffix('.sh')}"
        log, qmp = self.out / f"{name}.log", self.work / "qmp"
        qmp.unlink(missing_ok=True)
        log.write_text("")

        def cred(key: str, text: str) -> list[str]:
            b = base64.b64encode(text.encode()).decode()
            return ["-smbios", f"type=11,value=io.systemd.credential.binary:{key}={b}"]

        cmd = ["qemu-system-x86_64", "-machine", "q35,accel=kvm", "-cpu", "host", "-smp", "2", "-m", "6100",
               "-display", "none", "-device", "virtio-vga,xres=1280,yres=800", "-no-reboot",
               "-serial", f"file:{log}", "-qmp", f"unix:{qmp},server=on,wait=off",
               "-device", "virtio-rng-pci", "-nic", "user,model=virtio-net-pci",
               "-drive", f"file={self.disk},if=none,id=d,format=qcow2,cache=unsafe,discard=unmap",
               "-device", f"virtio-blk-pci,drive=d,bootindex={2 if iso else 1}",
               "-virtfs", f"local,path={self.share},mount_tag=test,security_model=none",
               *cred("systemd.extra-unit.tropo-test.service", UNIT.format(script=script, after=after)),
               *cred("systemd.unit-dropin.multi-user.target", "[Unit]\nWants=tropo-test.service\n")]
        if stage or script == "brain-fake.sh":
            # Не даём настоящей загрузке стартовать даже на мгновение до начала сценария.
            for unit in ("tropo-setup.service", "ollama.service", "tropo-daily.timer", "tropo-finds.timer"):
                cmd += cred("systemd.unit-dropin." + unit, "[Unit]\nConditionPathExists=/run/test/use-real-model\n")
        if stage:
            cmd += cred("systemd.unit-dropin.tropo-test.service", f"[Service]\nEnvironment=STAGE={stage}\n")
        if iso:
            cmd += ["-drive", f"file={iso},if=none,id=c,media=cdrom,readonly=on",
                    "-device", "ide-cd,drive=c,bootindex=1"]
        if uefi:
            cmd += ["-drive", f"if=pflash,format=raw,readonly=on,file={OVMF}/OVMF_CODE_4M.fd",
                    "-drive", f"if=pflash,format=raw,file={self.vars}"]
        print(f"\n=== {name} ({'UEFI' if uefi else 'BIOS'})", flush=True)
        start, shown, keys = time.time(), 0, sorted(keys or [])
        proc = subprocess.Popen(cmd)
        try:
            ctl = self._connect(qmp, proc)
            while proc.poll() is None:
                time.sleep(.3)
                text = log.read_text(errors="replace")
                for line in text[shown:text.rfind("\n") + 1].splitlines():
                    line = line.rstrip("\r")
                    if m := re.search(r"@@shot ([\w-]+)", line):
                        self._shot(ctl, f"{name}-{m[1]}")
                    elif m := re.search(r"@@type (\S+)", line):
                        self._type(ctl, m[1])
                    elif "@@" in line:
                        print(f"{time.time() - start:6.0f} с  {line[line.index('@@') + 2:]}", flush=True)
                shown = text.rfind("\n") + 1
                while keys and time.time() - start >= keys[0][0]:
                    key = keys.pop(0)[1]
                    self._shot(ctl, f"{name}-boot{len(keys)}") if key == "shot" else self._key(ctl, key)
                silent = "@@" not in text and time.time() - start > 240
                if silent or time.time() - start > timeout:
                    self._shot(ctl, f"{name}-timeout")
                    raise Fail(f"{name}: {'сценарий не начался' if silent else f'не уложился в {timeout} с'}\n{text[-3000:]}")
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
        text = log.read_text(errors="replace")
        if "@@PASS" not in text or "@@FAIL" in text:
            raise Fail(f"{name}: проверка не прошла\n{text[-5000:]}")
        return text

    @staticmethod
    def _connect(path: Path, proc: subprocess.Popen):
        for _ in range(100):
            if proc.poll() is not None:
                raise Fail("qemu не запустился")
            try:
                s = socket.socket(socket.AF_UNIX)
                s.connect(str(path))
                f = s.makefile("rw")
                f.readline()
                VM._qmp(f, "qmp_capabilities")
                return f
            except OSError:
                time.sleep(.1)
        raise Fail("qemu не отвечает")

    @staticmethod
    def _qmp(f, name: str, **args) -> None:
        f.write(json.dumps({"execute": name, "arguments": args}) + "\n")
        f.flush()
        while "return" not in (r := json.loads(f.readline())):
            if "error" in r:
                print("qmp:", r["error"], flush=True)
                return

    def _shot(self, f, name: str) -> None:
        self._qmp(f, "screendump", filename=str(self.out / f"{name}.png"), format="png")
        print(f"          снимок экрана {name}.png", flush=True)

    def _key(self, f, key: str) -> None:
        self._qmp(f, "send-key", keys=[{"type": "qcode", "data": k} for k in key.split("+")])

    def _type(self, f, text: str) -> None:
        for c in text:
            self._key(f, {"\\": "ret", "^": "esc", "-": "minus", ".": "dot"}.get(c, c))
            time.sleep(.08)


def core(vm: VM, iso: Path) -> None:
    vm.run("install.sh", uefi=True, iso=iso, timeout=600)
    vm.run("first.sh", uefi=True, timeout=900)
    vm.run("rolled.sh", uefi=True, timeout=400)


def boot(vm: VM, iso: Path) -> None:
    vm.run("install.sh", uefi=True, iso=iso, timeout=600)
    vm.run("spoil.sh", uefi=True, timeout=400)
    # Меню загрузки: «snapshots» последним пунктом, внутрь, под шапкой таблицы самый свежий снимок, первое ядро.
    keys = [(13, "end"), (15, "shot"), (16, "ret"), (18, "down"), (19, "shot"), (20, "ret"), (22, "down"), (23, "shot"),
            (24, "ret"), (45, "shot")]
    vm.run("snapshot.sh", uefi=True, timeout=400, keys=keys)
    vm.run("last.sh", uefi=False, timeout=400)


def brain(vm: VM, iso: Path) -> None:
    vm.run("install.sh", uefi=True, iso=iso, timeout=600)
    vm.run("brain.sh", uefi=True, timeout=2400)


def brain_fake(vm: VM, iso: Path) -> None:
    vm.run("install.sh", uefi=True, iso=iso)
    vm.run("brain-fake.sh", uefi=True, timeout=1200)


def crew(vm: VM, iso: Path) -> None:
    vm.run("install.sh", uefi=True, iso=iso)
    # -no-reboot завершает QEMU при reboot. Каждый запуск использует тот же диск.
    for stage in ("network", "jobs", "resume"):
        vm.run("crew.sh", uefi=True, stage=stage, timeout=1200)


def desktop(vm: VM, iso: Path) -> None:
    vm.run("install-asking.sh", uefi=False, iso=iso, timeout=900, keys=[(6, "shot")])
    vm.run("desktop.sh", uefi=True, timeout=600)


def main() -> int:
    what, iso = sys.argv[1], Path(sys.argv[2]).resolve()
    if what == "brain-fake":
        print("нейросеть ненастоящая, саму модель это не проверяет", flush=True)
    out = Path(sys.argv[3] if len(sys.argv) > 3 else "vm-out").resolve()
    work = out / "work"
    work.mkdir(parents=True, exist_ok=True)
    disk = work / "disk.qcow2"
    subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", str(disk), "40G"], check=True)
    try:
        scenarios = {"core": core, "boot": boot, "brain": brain, "brain-fake": brain_fake, "crew": crew, "desktop": desktop}
        scenarios[what](VM(work, out, disk), iso)
    except Fail as e:
        print(f"\nНЕ ПРОШЛО. {e}", flush=True)
        return 1
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("\nВсё прошло.")
    return 0


raise SystemExit(main())
