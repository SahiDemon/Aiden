"""Summarise Aiden's [TIMING] log lines into per-stage latency figures.

    python scripts/diagnostics/latency_report.py                 # logs/aiden.log, all stages
    python scripts/diagnostics/latency_report.py --since 2026-12-01 --check
    python scripts/diagnostics/latency_report.py --json

``--check`` compares each stage's p95 with ``BUDGET_MS`` below and exits 1 when one is over,
so it can guard against speed regressions. The budgets are starting points; edit them
to match what you consider acceptable on your machine.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Optional

# p95 budgets in milliseconds, set a little above what a healthy run measures on the dev PC.
BUDGET_MS: Dict[str, float] = {
    "Context + AI plan": 8000,
    "STT": 900,
    "Final transcription wait": 800,
    "TTS first local playback": 4000,
    "TTS generation": 4000,
    "Gemini generation": 6000,
    "Activation to ready cue": 1500,
}

LINE = re.compile(
    r"^(?P<day>\d{4}-\d{2}-\d{2}) (?P<clock>[\d:]+) .*?\[TIMING\] (?P<stage>[^:|]+?): (?P<ms>\d+(?:\.\d+)?) ms(?P<rest>.*)$"
)
PROVIDER = re.compile(r"\b(?:provider|type)=(\S+)")


def parse(lines: Iterable[str], since: Optional[str] = None) -> Dict[str, List[float]]:
    """Group durations by stage (plus provider/type when the line names one)."""
    stages: Dict[str, List[float]] = defaultdict(list)
    for raw in lines:
        match = LINE.match(raw.rstrip("\n"))
        if not match or (since and match["day"] < since):
            continue
        stage = match["stage"].strip()
        tag = PROVIDER.search(match["rest"])
        key = f"{stage} [{tag.group(1)}]" if tag else stage
        stages[key].append(float(match["ms"]))
    return stages


def percentile(values: List[float], fraction: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))
    return ordered[index]


def summarise(stages: Dict[str, List[float]]) -> List[dict]:
    rows = []
    for key, values in stages.items():
        base = key.split(" [")[0]
        rows.append({
            "stage": key, "count": len(values), "p50": round(statistics.median(values)),
            "p95": round(percentile(values, 0.95)), "max": round(max(values)),
            "budget_p95": BUDGET_MS.get(base),
        })
    return sorted(rows, key=lambda row: -row["p95"])


def over_budget(rows: List[dict]) -> List[dict]:
    return [row for row in rows if row["budget_p95"] is not None and row["count"] >= 5 and row["p95"] > row["budget_p95"]]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--log", default=str(Path(__file__).resolve().parents[2] / "logs" / "aiden.log"))
    parser.add_argument("--since", help="only lines on or after this date (YYYY-MM-DD)")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--check", action="store_true", help="exit 1 if any stage's p95 is over budget")
    args = parser.parse_args(argv)

    path = Path(args.log)
    if not path.exists():
        print(f"No log at {path}", file=sys.stderr)
        return 2
    with path.open(encoding="utf-8", errors="replace") as handle:
        rows = summarise(parse(handle, args.since))
    bad = over_budget(rows)

    if args.json:
        print(json.dumps({"stages": rows, "over_budget": [row["stage"] for row in bad]}, indent=2))
    else:
        print(f"{'stage':54} {'n':>5} {'p50':>7} {'p95':>7} {'max':>7}  budget")
        for row in rows:
            budget = f"{row['budget_p95']:.0f}" if row["budget_p95"] else "-"
            flag = "  OVER" if row in bad else ""
            print(f"{row['stage'][:54]:54} {row['count']:>5} {row['p50']:>7} {row['p95']:>7} {row['max']:>7}  {budget}{flag}")
    return 1 if (args.check and bad) else 0


if __name__ == "__main__":
    sys.exit(main())
