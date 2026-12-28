"""Recompute the non-AI baseline for the same scenarios against this checkout."""
import argparse
import subprocess
from pathlib import Path

import report
import simulator
from run import SEEDS, write_json


def measure():
    results = []
    for seed in SEEDS:
        for case in simulator.CASES:
            result = simulator.known_trial(simulator.variant(case, seed))
            result["seed"] = seed
            text = (result.get("report") or {}).get("summary", "") or result["plain"]
            answer = bool(result.get("matched") or result["plain"])
            result["correct"] = bool(result["solved"] and answer and
                                     (not result["no_change"] or report.explanation(result["id"], text)))
            results.append(result)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("modeli-multistep"))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    results = measure()
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=simulator.ROOT, text=True).strip()
    write_json(args.out / "known-control.json", {"commit": commit, "results": results})
    print(f"known.scan/match: {sum(r['correct'] for r in results)}/{len(results)}")
    for r in results:
        if r["seed"] == 42 or (r["id"] == "m04" and r["seed"] == 44):
            print(r["id"], r["seed"], "решено" if r["correct"] else "нужна модель", r["matched"])


if __name__ == "__main__":
    main()
