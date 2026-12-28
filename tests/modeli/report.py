"""Сводка реальных замеров и повторного запуска исправленного k03."""
import argparse
import json
import statistics
from pathlib import Path

import bench

CASES = {case["id"]: case for case in bench.CASES}


def summarize(original, repeat):
    """Пересчитать по текущим эталонам, не подменяя неполный прогон."""
    comparable = ("ram_gb", "limit_bytes", "model", "digest", "quantization", "image", "version", "size_bytes")
    if repeat and any(original.get(k) != repeat.get(k) for k in comparable):
        raise ValueError("Повтор проведён с другой моделью, образом или лимитом")
    cases = [c for c in original["cases"] if c["id"] != "k03"]
    corrected = next((c for c in (repeat or {}).get("cases", []) if c["id"] == "k03"), None)
    if corrected:
        cases.append(corrected)
    ids = {c["id"] for c in cases}
    if not ids <= CASES.keys() or len(ids) != len(cases):
        raise ValueError("Неизвестный или повторный запрос")
    scored = []
    for c in cases:
        answer = c["answers"][-1]
        exact = bench.classify(CASES[c["id"]], answer)
        normalized = bench.classify(CASES[c["id"]], answer, normalize=True)
        got = bench.model._answer(answer, bench.SCHEMA)
        reading = False
        if got and normalized == "wrong" and got.get("action") in bench.LOOKS and isinstance(got.get("args"), dict):
            reading = all(str(got["args"].get(param, "")).strip()
                          for param in bench.actions.ALL[got["action"]].params)
        scored.append({"id": c["id"], "group": c["group"], "exact": exact,
                       "normalized": normalized, "reading": reading})
    counts = {label: sum(c["normalized"] == label for c in scored) for label in ("correct", "wrong", "refusal")}
    return {"n": len(scored), "exact": sum(c["exact"] == "correct" for c in scored), **counts,
            "known_correct": sum(c["group"] == "known" and c["normalized"] == "correct" for c in scored),
            "ordinary_correct": sum(c["group"] == "ordinary" and c["normalized"] == "correct" for c in scored),
            "reading": sum(c["reading"] for c in scored),
            "median_original": statistics.median(c["seconds"] for c in original["cases"]) if original["cases"] else None,
            "median": statistics.median(c["seconds"] for c in cases) if cases else None,
            "first_original": original["cases"][0]["seconds"] if original["cases"] else None,
            "k03_seconds": corrected["seconds"] if corrected else None,
            "original_peak_bytes": original["peak_bytes"],
            "repeat_peak_bytes": (repeat or {}).get("peak_bytes"),
            "scored": scored}


def rows_from(directory):
    rows = []
    for original_file in sorted(directory.glob("original-*.json")):
        original = json.loads(original_file.read_text())
        key = original_file.name.removeprefix("original-")
        repeat_file = directory / ("k03-" + key)
        repeat = json.loads(repeat_file.read_text()) if repeat_file.exists() else None
        rows.append((original, repeat, summarize(original, repeat)))
    return sorted(rows, key=lambda row: (row[0]["ram_gb"], row[0]["size_bytes"]))


def table(rows):
    lines = ["| RAM ГБ | Модель | Квант. | Лицензия | Веса ГБ | После нормализации | Не совпало после норм. | "
             "Явный отказ | Точное совпадение | Чтение* | Медиана с | Пик ГБ |",
             "|---:|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for row, _, s in rows:
        median = f"{s['median']:.1f}" if s["median"] is not None else "—"
        peak = f"{s['original_peak_bytes'] / 1e9:.2f}" if s["original_peak_bytes"] else "—"
        size = f"{row['size_bytes'] / 1e9:.2f}" if row.get("size_bytes") else "—"
        lines.append(f"| {row['ram_gb']} | {row['model']} | {row.get('quantization', '—')} | {row['license']} | "
                     f"{size} | {s['correct']}/{s['n']} | {s['wrong']} | "
                     f"{s['refusal']} | {s['exact']} | {s['reading']} | {median} | {peak} |")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=Path(__file__).parent / "results")
    args = parser.parse_args()
    print(table(rows_from(args.results)))
