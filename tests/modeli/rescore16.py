"""Пересчёт тех же 150 ответов: только подтверждённая совместимость PipeWire.

Условия уникальности не записаны в первоначальном k09. Поэтому отдельно
показываем гарантированную оценку из имеющихся данных и условную на явной
синтетической системе. Контроль k03 с реальным net= — другая выборка.
Ни один ответ не исполняется.
"""
import argparse
import importlib
import sys
from pathlib import Path
from unittest.mock import patch

parser = argparse.ArgumentParser(description=__doc__)
root = Path(__file__).resolve().parents[2]
parser.add_argument("--product", type=Path, default=root, help="Checkout продукта")
parser.add_argument("--benchmark", type=Path, default=root, help="Checkout стенда #14 с исходными JSON")
args = parser.parse_args()
benchmark = args.benchmark.resolve() / "tests/modeli"
if not (benchmark / "report.py").is_file() or not (benchmark / "results").is_dir():
    parser.error("укажи --benchmark с checkout стенда #14")
sys.path.insert(0, str(args.product.resolve() / "src"))
from tropo import actions  # noqa: E402
from tropo.base import Done  # noqa: E402

sys.path.insert(0, str(benchmark))
report = importlib.import_module("report")


def fixture(*cmd, **_):
    """Именно уникальный сеанс PipeWire-Pulse, как явно задано для дополнительной оценки."""
    if cmd == ("pacman", "-Qq"):
        return Done(0, "pipewire-pulse\n")
    if cmd == ("systemctl", "cat", "pulseaudio.service"):
        return Done(1, "")
    if "show" in cmd and cmd[-1] in ("pulseaudio.service", "pulseaudio.socket"):
        return Done(1, "not-found")
    if "is-enabled" in cmd and cmd[-1] == "pipewire-pulse.socket" and "--user" in cmd:
        return Done(1, "disabled")
    raise AssertionError(cmd)


print("| RAM | Model | Было норм. | После по исходным фактам | При уникальном PipeWire-Pulse |")
print("|---:|---|---:|---:|---:|")
rows = report.rows_from(benchmark / "results")
if len(rows) != 5 or any(score["n"] != 30 for _, _, score in rows):
    raise ValueError("нужны все пять исходных конфигураций с 30 ответами")
for original, repeated, score in rows:
    conditional_gain = 0
    cases = [case for case in original["cases"] if case["id"] != "k03"]
    cases += [case for case in repeated["cases"] if case["id"] == "k03"]
    # Все 30 прежних ответов оценены report.summarize; меняем только подтверждённый новый алиас.
    for case in cases:
        got = report.bench.model._answer(case["answers"][-1], report.bench.SCHEMA)
        if not got or got["action"] != "enable_unit" or got["args"] != {"unit": "pulseaudio"}:
            continue
        if case["id"] != "k09":
            continue  # нет фактов о PipeWire-Pulse
        with patch.object(actions, "sh", side_effect=fixture):
            try:
                canonical = actions.check_enable(got["args"])
            except actions.Refused:
                continue
        conditional_gain += ["enable_unit", canonical] in report.CASES[case["id"]]["expected"]
    print(f"| {original['ram_gb']} | {original['model']} | {score['correct']} | {score['correct']} | "
          f"{score['correct'] + conditional_gain} |")
