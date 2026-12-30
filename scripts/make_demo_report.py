#!/usr/bin/env python3
"""Regenerate the example artifacts under examples/ using the real CLI.

Assumes the synthetic demo run files exist (run scripts/simulate_demo_target.py
--all first). Produces:

* examples/demo_run.jsonl          (copy of the final stage run)
* out/demo_run.jsonl               (replay run executed through ``evalrun run``)
* examples/demo_verdicts.json      (``evalrun analyze``)
* examples/demo_hygiene.json       (``evalrun hygiene``)
* examples/demo_safety_report.json (``evalrun safety``)
* examples/report_demo.md/.json    (``evalrun compare``)
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chat_eval_scorecard.cli import main as cli_main  # noqa: E402


def main() -> int:
    os.chdir(ROOT)
    shutil.copyfile("examples/demo_stage_c.jsonl", "examples/demo_run.jsonl")

    rc = cli_main(["run", "--config", "configs/demo.yaml", "--out", "out/demo_run.jsonl", "--restart"])
    if rc != 0:
        return rc
    rc = cli_main([
        "analyze",
        "--run", "examples/demo_run.jsonl",
        "--evalset", "evals/demo/evalset_demo_30.json",
        "--out", "examples/demo_verdicts.json",
        "--analysis-out", "out/demo_analysis.json",
        "--quiet",
    ])
    if rc != 0:
        return rc
    rc = cli_main([
        "hygiene",
        "--run", "examples/demo_run.jsonl",
        "--rules", "evals/demo/hygiene_blocklist_demo.yml",
        "--out", "examples/demo_hygiene.json",
        "--fail-on-findings",
    ])
    if rc != 0:
        return rc
    rc = cli_main(["safety", "--config", "configs/demo.yaml", "--out", "examples/demo_safety_report.json"])
    if rc != 0:
        return rc
    rc = cli_main([
        "compare",
        "--stages", "examples/demo_stage_a.jsonl", "examples/demo_stage_b.jsonl", "examples/demo_stage_c.jsonl",
        "--evalset", "evals/demo/evalset_demo_30.json",
        "--hygiene-rules", "evals/demo/hygiene_blocklist_demo.yml",
        "--max-regressions", "0", "--max-fail", "0", "--hygiene-zero",
        "--out", "examples/report_demo.md",
        "--json-out", "examples/report_demo.json",
    ])
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
