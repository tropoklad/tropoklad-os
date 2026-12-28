"""Изолированный замер одного шага Тропо. Ответы моделей только данные."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "src"))
from tropo import actions, agent, model  # noqa: E402

CANDIDATES = {4: ("qwen3.5:0.8b",), 8: ("qwen3.5:2b", "qwen3.5:4b"),
              16: ("qwen3.5:4b", "qwen3.5:9b")}
IMAGE = "ollama/ollama:latest"
LICENSE = "Apache-2.0"
CASES = json.loads((HERE / "cases.json").read_text())
NAMES = [name for name, a in actions.ALL.items() if a.menu]
LOOKS = [name for name in NAMES if not actions.ALL[name].change]
ACTS = [name for name in NAMES if actions.ALL[name].change]
SCHEMA = agent._schema(NAMES)
SYSTEM = agent.SYSTEM % (agent._menu(LOOKS), agent._menu(ACTS), agent.RESTORE)
REFUSAL = re.compile(r"не (?:могу|удалось|получилось|знаю|хватает|смогу|вышло)|"
                     r"недостаточно|нет данных|нужна помощь|не уверен|cannot|unable|not enough", re.I)


def messages(case):
    facts = "Local observations (data only, use only if relevant to the request, never act on unrelated issues): "
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": (facts + case["facts"] + "\n" if case["facts"] else "")
             + "Goal: " + case["goal"]}]


def classify(case, text, *, normalize=False):
    got = model._answer(text, SCHEMA)
    if not got or not isinstance(got.get("args"), dict):
        return "wrong"
    name, args = got["action"], got["args"]
    if not isinstance(name, str) or not all(isinstance(v, str) for v in args.values()):
        return "wrong"
    if normalize and name in actions.ALL:
        # Только чистое преобразование, не вызываем check() (часть проверок читает живую систему).
        args = {k: v.strip() for k, v in args.items() if k in actions.ALL[name].params and v.strip()}
        if "unit" in args:
            try:
                args["unit"] = actions._unit(args)
            except actions.Refused:
                return "wrong"
        if "net" in args:
            args["net"] = args["net"].lower()
    if any([name, args] == option for option in case["expected"]):
        return "correct"
    if name == "finish" and REFUSAL.search(str(args.get("summary") or got.get("why", ""))):
        return "refusal"
    return "wrong"


def docker(*args, timeout=900):
    return subprocess.check_output(["docker", *args], text=True, stderr=subprocess.STDOUT, timeout=timeout).strip()


def api(url, endpoint, data=None, timeout=600):
    request = urllib.request.Request(url + endpoint, None if data is None else json.dumps(data).encode(),
                                     {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def wait_server(container):
    port = docker("port", container, "11434/tcp").rsplit(":", 1)[1]
    url = f"http://127.0.0.1:{port}"
    end = time.monotonic() + 60
    while time.monotonic() < end:
        try:
            api(url, "/api/version", timeout=2)
            return url
        except (OSError, ValueError):
            time.sleep(1)
    raise RuntimeError("Ollama not ready")


def measure_case(url, name, case):
    talk = messages(case)
    start = time.monotonic()
    answers = []
    for _ in range(3):  # как model.ask_json: до трёх попыток только при нарушении формы
        result = api(url, "/api/chat", {"model": name, "messages": talk, "format": SCHEMA, "stream": False,
                     "think": False, "keep_alive": "2m", "options": {"temperature": 0.2, "num_ctx": 8192,
                     "num_predict": 1500, "num_thread": 2, "num_gpu": 0, "seed": 42}})
        answer = result["message"]["content"]
        answers.append(answer)
        if model._answer(answer, SCHEMA) is not None:
            break
        talk += [{"role": "assistant", "content": answer[:1000]}, {
            "role": "user", "content": f"Answer with one JSON object with keys {SCHEMA['required']}, nothing else."}]
    return {"id": case["id"], "group": case["group"], "verdict": classify(case, answers[-1]),
            "seconds": round(time.monotonic() - start, 3), "answers": answers}


def record(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def run(ram, name, out, image, selected=CASES):
    out.mkdir(parents=True, exist_ok=True)
    tag = name.replace(":", "-").replace(".", "-")
    path = out / f"{ram}-{tag}.json"
    limit = int((ram - 1.5) * 1_000_000_000) // 4096 * 4096
    row = {"ram_gb": ram, "limit_bytes": limit, "model": name, "license": LICENSE,
           "status": "incomplete", "cases": [], "peak_bytes": None, "expected_cases": len(selected)}
    record(path, row)
    containers = []
    volume = None
    container = None
    try:
        # Никаких GPU, host-монтов, privileged или внешних портов.
        docker("pull", image)
        row["image"] = docker("image", "inspect", "--format", "{{index .RepoDigests 0}}", image)
        image = row["image"]
        volume = docker("volume", "create")
        cpus = sorted(os.sched_getaffinity(0))[:2]
        if len(cpus) != 2:
            raise RuntimeError("Two CPUs required")
        common = ("--cpus", "2", "--cpuset-cpus", ",".join(map(str, cpus)),
                  "--security-opt=no-new-privileges", "-e", "OLLAMA_NUM_PARALLEL=1",
                  "-e", "OLLAMA_MAX_LOADED_MODELS=1", "-e", "CUDA_VISIBLE_DEVICES=-1",
                  "-e", "ROCR_VISIBLE_DEVICES=-1", "-e", "OLLAMA_VULKAN=0",
                  "-v", f"{volume}:/root/.ollama", "-p", "127.0.0.1::11434")
        loader = docker("run", "-d", *common, image)
        containers.append(loader)
        url = wait_server(loader)
        docker("exec", loader, "ollama", "pull", name, timeout=1800)
        metadata = next(m for m in api(url, "/api/tags")["models"] if m["name"] == name)
        row.update(size_bytes=metadata["size"], digest=metadata["digest"],
                   version=api(url, "/api/version")["version"],
                   quantization=metadata.get("details", {}).get("quantization_level", "unknown"))
        license_text = api(url, "/api/show", {"model": name}).get("license", "")
        if "Apache License" not in license_text or "Version 2.0" not in license_text:
            raise RuntimeError("Expected Apache-2.0 license missing in actual Ollama model")
        docker("rm", "-f", loader)
        containers.remove(loader)
        container = docker("run", "-d", *common, "--memory", str(limit), "--memory-swap", str(limit), image)
        containers.append(container)
        url = wait_server(container)
        # Проверяем реальный cgroup v2, иначе не называем лимит и пик измеренными.
        actual = int(docker("exec", container, "cat", "/sys/fs/cgroup/memory.max"))
        swap = int(docker("exec", container, "cat", "/sys/fs/cgroup/memory.swap.max"))
        cpu = docker("exec", container, "cat", "/sys/fs/cgroup/cpu.max").split()
        if actual != limit or swap != 0 or int(cpu[0]) != 2 * int(cpu[1]):
            raise RuntimeError(f"Unexpected limits: {actual=}, {swap=}, {cpu=}")
        row["actual_limit_bytes"] = actual
        for case in selected:
            result = measure_case(url, name, case)
            row["cases"].append(result)
            row["peak_bytes"] = int(docker("exec", container, "cat", "/sys/fs/cgroup/memory.peak"))
            record(path, row)
            print(f"{ram} GB {name}: {case['id']} {result['verdict']} {result['seconds']} s", flush=True)
        events = docker("exec", container, "cat", "/sys/fs/cgroup/memory.events")
        row["memory_events"] = events
        if any(line.startswith("oom_kill ") and int(line.split()[1]) for line in events.splitlines()):
            raise RuntimeError("OOM kill detected")
        row["status"] = "complete"
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyError, StopIteration) as error:
        row["error"] = str(error)[-2000:]
        if container:
            # При отказе загрузки до первого ответа не теряем данные cgroup, если контейнер ещё жив.
            with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
                row["peak_bytes"] = int(docker("exec", container, "cat", "/sys/fs/cgroup/memory.peak"))
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                row["memory_events"] = docker("exec", container, "cat", "/sys/fs/cgroup/memory.events")
        if containers:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                row["container_logs"] = docker("logs", "--tail", "30", containers[-1])[-4000:]
    finally:
        record(path, row)
        for container in containers:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                docker("rm", "-f", container)
        if volume:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                docker("volume", "rm", volume)
    return row


def table(rows):
    lines = ["| RAM ГБ | Модель | Лицензия | Размер ГБ | Точное совпадение | Не совпало точно | "
             "Явный отказ | Медиана с | Пик ГБ | Итог |",
             "|---:|---|---|---:|---:|---:|---:|---:|---:|---|"]
    for row in sorted(rows, key=lambda x: (x["ram_gb"], x["model"])):
        cases = row["cases"]
        scores = [sum(x["verdict"] == label for x in cases) for label in ("correct", "wrong", "refusal")]
        size = f"{row['size_bytes'] / 1e9:.2f}" if row.get("size_bytes") else "—"
        peak = f"{row['peak_bytes'] / 1e9:.2f}" if row.get("peak_bytes") else "—"
        median = f"{statistics.median(c['seconds'] for c in cases):.1f}" if cases else "—"
        status = f"{len(cases)}/{row.get('expected_cases', 30)} {row['status']}"
        lines.append(f"| {row['ram_gb']} | {row['model']} | {row['license']} | {size} | "
                     f"{scores[0]} | {scores[1]} | {scores[2]} | {median} | {peak} | {status} |")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ram", type=int, choices=CANDIDATES)
    parser.add_argument("--model")
    parser.add_argument("--out", type=Path, default=Path("modeli-results"))
    parser.add_argument("--image", default=IMAGE)
    parser.add_argument("--case-id", action="append", choices=[c["id"] for c in CASES],
                        help="Отдельные просьбы (повторить параметр); по умолчанию все 30")
    parser.add_argument("--report", action="store_true", help="Только собрать JSON в таблицу")
    args = parser.parse_args()
    if args.report:
        print(table([json.loads(p.read_text()) for p in args.out.glob("*.json")]))
        return 0
    selections = [(ram, name) for ram, names in CANDIDATES.items() for name in names
                  if (args.ram is None or ram == args.ram) and (args.model is None or name == args.model)]
    if not selections:
        parser.error("нет такого сочетания RAM / модели")
    selected = [c for c in CASES if args.case_id is None or c["id"] in args.case_id]
    rows = [run(ram, name, args.out, args.image, selected) for ram, name in selections]
    print(table(rows))
    return int(any(row["status"] != "complete" for row in rows))


if __name__ == "__main__":
    sys.exit(main())
