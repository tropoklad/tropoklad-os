"""Reproduce the 5-model matrix, 10 cases × 3 seeds, in isolated CPU-only Ollama containers."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import simulator

IMAGE = "ollama/ollama@sha256:668c3d617fb5909328accbb74eb435e2fde5573a6b8227636c6d90fa0abf52b5"
DIGESTS = {
    "qwen3.5:0.8b": "de63045f29755d4721c09d54c9b45c2dadb644f4fd7d604d4cac90d96049971c",
    "qwen3.5:2b": "0689d44085e06d165161a8a9a1731344278cfb5aade63a3c3dbdb48ab54b130a",
    "qwen3.5:4b": "d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04",
    "qwen3.5:9b": "56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90",
}
MATRIX = ((4, "qwen3.5:0.8b"), (8, "qwen3.5:2b"), (8, "qwen3.5:4b"), (16, "qwen3.5:4b"), (16, "qwen3.5:9b"))
SEEDS = (42, 43, 44)


def write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(path)


def run(ram, name, seeds, cases, out, *, experiment=False):
    # Reuse the official-image Docker transport of #14, not its first-step evaluation.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from bench import api, docker, wait_server

    out.mkdir(parents=True, exist_ok=True)
    mode = "simulation-only" if experiment else "product"
    label = f"{ram}-{name.split(':')[1]}" + ("-sim" if experiment else "")
    limit = int((ram - 1.5) * 1_000_000_000) // 4096 * 4096
    cpus = sorted(os.sched_getaffinity(0))[:2]
    if len(cpus) != 2:
        raise RuntimeError("Two CPUs required")
    common = ("--cpus", "2", "--cpuset-cpus", ",".join(map(str, cpus)),
              "--security-opt=no-new-privileges", "-e", "OLLAMA_NUM_PARALLEL=1",
              "-e", "OLLAMA_MAX_LOADED_MODELS=1", "-e", "CUDA_VISIBLE_DEVICES=-1",
              "-e", "ROCR_VISIBLE_DEVICES=-1", "-e", "OLLAMA_VULKAN=0",
              "-p", "127.0.0.1::11434")
    row = {"ram_gb": ram, "model": name, "mode": mode, "image": IMAGE, "limit_bytes": limit,
           "expected": len(seeds) * len(cases), "status": "incomplete", "completed": [],
           "seed_list": list(seeds), "case_ids": [c.id for c in cases],
           "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=simulator.ROOT, text=True).strip()}
    manifest = out / (label + "-" + "-".join(map(str, seeds)) + "-" + "-".join(c.id for c in cases) + ".manifest.json")
    write_json(manifest, row)
    volume = loader = container = None
    try:
        docker("pull", IMAGE)
        digest_image = docker("image", "inspect", "--format", "{{index .RepoDigests 0}}", IMAGE)
        if digest_image != IMAGE:
            raise RuntimeError("Unexpected image digest")
        volume = docker("volume", "create")
        shared = (*common, "-v", f"{volume}:/root/.ollama")
        loader = docker("run", "-d", *shared, IMAGE)
        url = wait_server(loader)
        docker("exec", loader, "ollama", "pull", name, timeout=1800)
        metadata = next(m for m in api(url, "/api/tags")["models"] if m["name"] == name)
        row.update(digest=metadata["digest"], size_bytes=metadata["size"],
                   quantization=metadata.get("details", {}).get("quantization_level", "unknown"),
                   version=api(url, "/api/version")["version"])
        if row["digest"] != DIGESTS[name] or row["version"] != "0.40.26":
            raise RuntimeError("Unexpected model digest or Ollama version; do not compare")
        license_text = api(url, "/api/show", {"model": name}).get("license", "")
        if "Apache License" not in license_text or "Version 2.0" not in license_text:
            raise RuntimeError("Unexpected model license")
        row["license"] = "Apache-2.0"
        docker("rm", "-f", loader)
        loader = None
        for seed in seeds:
            for case in cases:
                file = out / f"{label}-{seed}-{case.id}.json"
                result = {"id": case.id, "seed": seed, "model": name, "ram_gb": ram,
                          "status": "incomplete", "digest": row["digest"], "image": IMAGE, "peak_bytes": None,
                          "mode": mode}
                start = time.monotonic()
                try:
                    # Each episode has an independent cgroup peak and a cold model, cached weights only.
                    container = docker("run", "-d", *shared, "--memory", str(limit), "--memory-swap", str(limit), IMAGE)
                    url = wait_server(container)
                    actual = int(docker("exec", container, "cat", "/sys/fs/cgroup/memory.max"))
                    swap = int(docker("exec", container, "cat", "/sys/fs/cgroup/memory.swap.max"))
                    cpu = docker("exec", container, "cat", "/sys/fs/cgroup/cpu.max").split()
                    if actual != limit or swap or int(cpu[0]) != 2 * int(cpu[1]):
                        raise RuntimeError("cgroup v2 limits do not match")
                    def chat(messages, schema, timeout, url=url, seed=seed):
                        data = api(url, "/api/chat", {"model": name, "messages": messages, "format": schema,
                                                       "stream": False, "think": False, "keep_alive": "2m",
                                                       "options": {"temperature": 0.2, "num_ctx": 8192,
                                                                   "num_predict": 1500, "num_thread": 2,
                                                                   "num_gpu": 0, "seed": seed}}, timeout=timeout)
                        return data["message"]["content"]
                    result.update(simulator.run_case(simulator.variant(case, seed), chat, name=name, experiment=experiment))
                    result["status"] = "incomplete" if result.get("transport_error") else "complete"
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyError) as error:
                    result["error"] = str(error)[-2000:]
                finally:
                    if container:
                        with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
                            result["peak_bytes"] = int(docker("exec", container, "cat", "/sys/fs/cgroup/memory.peak"))
                            result["memory_events"] = docker("exec", container, "cat", "/sys/fs/cgroup/memory.events")
                            if any(line.startswith("oom_kill ") and int(line.split()[1])
                                   for line in result["memory_events"].splitlines()):
                                result["status"] = "incomplete"
                                result["error"] = "OOM kill detected"
                        if result["peak_bytes"] is None:
                            result["status"] = "incomplete"
                        with contextlib.suppress(OSError, subprocess.SubprocessError):
                            docker("rm", "-f", container)
                        container = None
                    result["wall_seconds"] = round(time.monotonic() - start, 3)
                    write_json(file, result)
                    row["completed"].append({"file": file.name, "status": result["status"]})
                    write_json(manifest, row)
                    print(f"{label} {seed} {case.id}: {result['status']} {result.get('solved')} "
                          f"{result.get('seconds')}s", flush=True)
        if len(row["completed"]) == row["expected"] and all(c["status"] == "complete" for c in row["completed"]):
            row["status"] = "complete"
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyError, StopIteration) as error:
        row["error"] = str(error)[-2000:]
    finally:
        for c in (loader, container):
            if c:
                with contextlib.suppress(OSError, subprocess.SubprocessError):
                    docker("rm", "-f", c)
        if volume:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                docker("volume", "rm", volume)
        write_json(manifest, row)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("modeli-multistep"))
    parser.add_argument("--ram", type=int, choices=[4, 8, 16])
    parser.add_argument("--model", choices=DIGESTS)
    parser.add_argument("--seed", action="append", type=int, choices=SEEDS)
    parser.add_argument("--case-id", action="append", choices=[c.id for c in simulator.CASES])
    parser.add_argument("--experiment-08", action="store_true", help="only synthetic 0.8b with all simulated actions")
    args = parser.parse_args()
    pairs = [(r, m) for r, m in MATRIX if args.ram in (None, r) and args.model in (None, m)]
    if not pairs:
        parser.error("нет такой конфигурации")
    cases = [c for c in simulator.CASES if args.case_id is None or c.id in args.case_id]
    seeds = tuple(dict.fromkeys(args.seed or SEEDS))
    if args.experiment_08:
        if args.ram not in (None, 4) or args.model not in (None, "qwen3.5:0.8b"):
            parser.error("--experiment-08 only for 4 GB 0.8b")
        rows = [run(4, "qwen3.5:0.8b", seeds, cases, args.out, experiment=True)]
    else:
        rows = [run(r, m, seeds, cases, args.out) for r, m in pairs]
        if args.ram is None and args.model is None:
            rows.append(run(4, "qwen3.5:0.8b", seeds, cases, args.out, experiment=True))
    return int(any(row["status"] != "complete" for row in rows))


if __name__ == "__main__":
    sys.exit(main())
