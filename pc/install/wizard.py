"""Root side of the installer wizard. The GTK process never runs as root."""

import contextlib
import json
import pwd
import subprocess as sp
from pathlib import Path

import installer as backend
from layout import GIB, MIN, Unsafe, plan, require


def inspect():
    choices = []
    for d in backend.disks():
        record = {
            "title": backend.describe(d),
            "device": d["path"],
            "size": d["size"],
            "seq": d["seq"],
            "reason": d["reason"],
            "parts": [backend.info(p) for p in d.get("children", [])],
            "methods": {},
        }
        choices.append(record)
        if d["reason"]:
            continue
        try:
            table, blank = backend.inventory(d)
        except (OSError, ValueError, KeyError):
            record["reason"] = "Не удалось прочитать разметку."
            continue
        record["tag"] = backend.fingerprint(d, table)
        shapes = []
        if table and table.get("label") == "gpt":
            unit = d["log-sec"]
            cursor = 0
            for p in sorted(table.get("partitions", []), key=lambda p: p["start"]):
                start, end = p["start"] * unit, (p["start"] + p["size"]) * unit
                if start - cursor >= 8 * 1024**2:
                    shapes.append(
                        dict(
                            fraction=(start - cursor) / d["size"],
                            name="Свободно  " + backend.size(start - cursor),
                            color="#65eab0",
                        )
                    )
                shapes.append(
                    dict(fraction=(end - start) / d["size"], name=p["node"] + "  " + backend.size(end - start), color="#6189ba")
                )
                cursor = end
            if d["size"] - cursor >= 8 * 1024**2:
                shapes.append(
                    dict(
                        fraction=(d["size"] - cursor) / d["size"],
                        name="Свободно  " + backend.size(d["size"] - cursor),
                        color="#65eab0",
                    )
                )
        record["map"] = shapes[:40]
        mode = "alongside"
        try:
            esps, boxes = backend.candidates(d, table, blank, mode)
            efi = [(p["path"], backend.info(p)) for p in esps]
            efi.append(("", "Создать новый EFI   ·   512 МиБ"))
            configured = {"efi": efi, "areas": []}
            for idx, area in enumerate(boxes):
                use = backend.available(area, True)
                own = backend.available(area, False)
                if (use if esps else own) < MIN:
                    continue
                configured["areas"].append(dict(id=str(idx), name=backend.title(area), limit=use, own=own))
            require(configured["areas"], backend.NO_SPACE)
            record["methods"][mode] = configured
        except (Unsafe, OSError, KeyError) as err:
            record["methods"][mode] = {"reason": str(err)}
    return {
        "disks": choices,
        "edition": (backend.SOURCE / "etc/tropoklad/edition").read_text().strip(),
        "network": any(Path("/etc/NetworkManager/system-connections").glob("*.nmconnection")),
        "uefi": UEFI(),
        "min": MIN,
    }


def UEFI():
    return backend.UEFI


def validate(req, limit_to=None):
    """Treat all UI input as untrusted. Rebuild ranges and device paths from the kernel."""
    require(
        isinstance(req, dict) and all(isinstance(req.get(k), str) for k in ("disk", "mode", "tag", "area", "esp")),
        "Заполните все поля.",
    )
    d = next((x for x in backend.disks() if x["path"] == req["disk"]), None)
    require(d and not d["reason"], "Диск отключён или занят. Выберите диск заново.")
    table, blank = backend.inventory(d)
    tag = backend.fingerprint(d, table)
    require(tag == req["tag"] and (limit_to is None or tag in limit_to), "Разметка изменилась. Обновите список дисков.")
    mode = req["mode"]
    require(mode == "alongside", "Способ установки не поддерживается.")
    esps, boxes = backend.candidates(d, table, blank, mode)
    esp = req["esp"]
    require(not esp or esp in [p["path"] for p in esps], "Неподходящий раздел EFI.")
    existing = ""
    idx = req["area"]
    require(idx.isascii() and idx.isdecimal() and len(idx) <= 4 and 0 <= int(idx) < len(boxes), "Неизвестный участок.")
    extent = boxes[int(idx)]
    require(type(req.get("gib")) is int, "Нужен целый размер в ГиБ.")
    amount = req["gib"] * GIB
    target = plan(d["path"], d["size"], d["log-sec"], table, mode, UEFI(), extent, amount, esp, existing, blank)
    return d, tag, target


def launch():
    backend.source_ok()
    user = pwd.getpwnam("tropo")
    run = Path("/run/user") / str(user.pw_uid)
    sockets = [
        p for p in sorted(run.glob("wayland-*")) if p.name[8:].isdigit() and p.is_socket() and p.stat().st_uid == user.pw_uid
    ]
    require(sockets, "Нет графической сессии. Запустите sudo tropo-install в терминале.")
    env = {
        "PATH": "/usr/bin",
        "XDG_RUNTIME_DIR": str(run),
        "WAYLAND_DISPLAY": sockets[0].name,
        "GDK_BACKEND": "wayland",
        "LANG": "ru_RU.UTF-8",
        "HOME": user.pw_dir,
        "USER": "tropo",
        "LOGNAME": "tropo",
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path={run}/bus",
    }
    folder = Path(__file__).parent
    child = sp.Popen(
        [
            "/usr/bin/setpriv",
            "--reuid",
            str(user.pw_uid),
            "--regid",
            str(user.pw_gid),
            "--init-groups",
            "--no-new-privs",
            "/usr/bin/python3",
            "-I",
            str(folder / "ui.py"),
        ],
        env=env,
        stdin=sp.PIPE,
        stdout=sp.PIPE,
        text=True,
        cwd=user.pw_dir,
    )

    def send(**data):
        with contextlib.suppress(BrokenPipeError):
            print(json.dumps(data, ensure_ascii=False), file=child.stdin, flush=True)

    view = inspect()
    send(view=view)
    planned = None
    try:
        while child.poll() is None:
            line = child.stdout.readline(8192)
            if not line:
                break
            if len(line) > 7900:
                raise Unsafe("Слишком длинный запрос.")
            req = json.loads(line)
            if not isinstance(req, dict):
                break
            op = req.get("op")
            if op == "quit":
                break
            if op == "refresh":
                view = inspect()
                send(view=view)
                planned = None
                continue
            try:
                if op == "plan":
                    d, tag, t = validate(req, {d.get("tag") for d in view["disks"]})
                    backend.esp_preflight(t)
                    planned = {k: req[k] for k in ("disk", "tag", "mode", "area", "esp", "gib")}
                    send(plan=t.summary(), confirmation=t.confirmation)
                    continue
                require(op == "apply" and planned is not None, "Сначала проверьте план.")
                d, tag, t = validate(planned)
                password = req.get("password")
                require(
                    isinstance(password, str) and backend.valid_password(password), "Нужен новый пароль длиной от 12 символов."
                )
                require(t.confirmation == req.get("confirmation"), "Подтверждение не совпало.")
            except (ValueError, KeyError, OSError) as exc:
                send(error=str(exc))
                continue
            send(start=True)
            original = backend.step

            def announce(text, original=original):
                original(text)
                send(progress=text)

            backend.step = announce
            try:
                backend.install(d, tag, t, password, req.get("network") is True, t.confirmation)
                send(done=True)
                return child.wait()
            except (ValueError, OSError, KeyError) as err:
                send(failed=str(err))
                child.wait()
                return 2
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait()
    return 0
