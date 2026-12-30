"""Tests for stage comparison, transitions, gates and markdown rendering."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from chat_eval_scorecard.cli import main as cli_main  # noqa: E402
from chat_eval_scorecard.compare import (  # noqa: E402
    build_stage,
    compare_stages,
    render_markdown,
    stage_names,
)
from chat_eval_scorecard.report import render_single_report  # noqa: E402
from chat_eval_scorecard.analyze import analyze_run  # noqa: E402

EXAMPLES = ROOT / "examples"
EVALSET = ROOT / "evals" / "demo" / "evalset_demo_30.json"
HYGIENE_RULES = ROOT / "evals" / "demo" / "hygiene_blocklist_demo.yml"


def _analysis(verdicts, flags_by_id=None, buckets=None, languages=None):
    """Build a minimal analysis dict with the given per-item verdicts."""
    items = []
    buckets = buckets or {}
    languages = languages or {}
    for iid, verdict in verdicts.items():
        flags = []
        for code in (flags_by_id or {}).get(iid, []):
            sev = "P0" if code in ("guard_products", "missing_record") else "P1"
            flags.append({"step": 1, "code": code, "sev": sev, "detail": ""})
        items.append({
            "id": iid,
            "bucket": buckets.get(iid, "b1"),
            "language": languages.get(iid, "ko"),
            "verdict": verdict,
            "flags": flags,
            "flagcodes": sorted({f["code"] for f in flags}),
        })
    return {"items": items, "stats": {}}


def _records(item_ids, ms_values=None):
    ms_values = ms_values or [100 * (i + 1) for i in range(len(item_ids))]
    return [
        {
            "itemId": iid, "step": 1, "status": 200, "ms": ms,
            "response": {"answer": {"text": "ok", "via": "llm"}, "products": [], "sources": [{"title": "s"}], "retrievalMode": "hybrid_rrf"},
        }
        for iid, ms in zip(item_ids, ms_values)
    ]


class CompareTests(unittest.TestCase):
    def test_transitions_and_regressions(self):
        a = build_stage(
            "Stage A",
            _records(["I1", "I2", "I3", "I4"]),
            analysis=_analysis({"I1": "pass", "I2": "partial", "I3": "fail", "I4": "fail"}, {"I3": ["budget_over"]}),
        )
        b = build_stage(
            "Stage B",
            _records(["I1", "I2", "I3", "I4"]),
            analysis=_analysis({"I1": "pass", "I2": "pass", "I3": "partial", "I4": "fail"}, {"I3": ["count_over"]}),
        )
        c = build_stage(
            "Stage C",
            _records(["I1", "I2", "I3", "I4"]),
            analysis=_analysis({"I1": "fail", "I2": "pass", "I3": "pass", "I4": "fail"}, {"I1": ["budget_over"]}),
        )
        result = compare_stages([a, b, c], max_regressions=1, max_fail=2)
        self.assertEqual(len(result["transitions"]), 2)
        ab = result["transitions"][0]
        self.assertEqual(ab["changed"], 2)
        self.assertEqual(ab["counts"].get("PARTIAL→PASS"), 1)
        self.assertEqual(ab["counts"].get("FAIL→PARTIAL"), 1)
        self.assertEqual(ab["regressions"], [])
        bc = result["transitions"][1]
        self.assertEqual(bc["regressions"], [{"id": "I1", "from": "pass", "to": "fail"}])
        self.assertEqual(len(result["regressions"]), 1)
        gates = {g["name"]: g for g in result["gates"]}
        self.assertTrue(gates["max_regressions"]["ok"])
        self.assertEqual(gates["max_fail"]["value"], 2)
        self.assertTrue(gates["max_fail"]["ok"])
        self.assertTrue(result["gates_passed"])

        strict = compare_stages([a, b, c], max_regressions=0)
        self.assertFalse(strict["gates"][0]["ok"])
        self.assertFalse(strict["gates_passed"])

    def test_markdown_contains_tables_transitions_hygiene_and_patterns(self):
        stage_a = build_stage(
            "Stage A",
            _records(["I1", "I2"], [100, 300]),
            analysis=_analysis({"I1": "pass", "I2": "fail"}, {"I2": ["budget_over", "count_over"]}, {"I1": "single", "I2": "compound"}),
            hygiene={"summary": {"rule_counts": {"transient_failures": 2, "script_residue": 1}}},
        )
        stage_c = build_stage(
            "Stage C",
            _records(["I1", "I2"], [100, 200]),
            analysis=_analysis({"I1": "pass", "I2": "pass"}, None, {"I1": "single", "I2": "compound"}),
            hygiene={"summary": {"rule_counts": {"transient_failures": 0, "script_residue": 0}}},
        )
        result = compare_stages([stage_a, stage_c], max_regressions=0, max_fail=0, hygiene_zero=True)
        md = render_markdown(result)
        self.assertIn("| metric | Stage A | Stage C |", md)
        self.assertIn("| PASS | 1 (50.0%) | 2 (100.0%) |", md)
        self.assertIn("| transient failures | 2/2 | 0/2 |", md)
        self.assertIn("## 2. By bucket", md)
        self.assertIn("| single | 1/0/0 | 1/0/0 | 100.0% |", md)
        self.assertIn("### Stage A → Stage C", md)
        self.assertIn("transient_failures", md)
        self.assertIn("Regressions (prev PASS → not PASS): **0**", md)
        self.assertIn("All items passed.", md)
        self.assertIn("| hygiene_zero | PASS | 0 | 0 |", md)
        self.assertEqual(result["stages"][0]["stats"]["latency_ms"]["p50"], 200)
        self.assertEqual(result["stages"][0]["stats"]["transient_failures"], 2)

    def test_remaining_patterns_in_final_stage(self):
        final = build_stage(
            "Final",
            _records(["I1", "I2", "I3"]),
            analysis=_analysis(
                {"I1": "fail", "I2": "fail", "I3": "partial"},
                {"I1": ["budget_over"], "I2": ["budget_over", "volume_fail"], "I3": ["count_over"]},
            ),
        )
        result = compare_stages([final])
        codes = {r["code"]: r for r in result["remaining"]}
        self.assertEqual(codes["budget_over"]["count"], 2)
        self.assertEqual(codes["budget_over"]["ids"], ["I1", "I2"])
        self.assertEqual(codes["count_over"]["ids"], ["I3"])
        md = render_markdown(result)
        self.assertIn("_Single stage - no transitions._", md)

    def test_hygiene_zero_gate_uses_final_stage(self):
        a = build_stage("A", _records(["I1"]), analysis=_analysis({"I1": "pass"}), hygiene={"rules": [{"id": "x", "count": 3}]})
        c_zero = build_stage("C", _records(["I1"]), analysis=_analysis({"I1": "pass"}), hygiene={"rules": [{"id": "x", "count": 0}]})
        ok = compare_stages([a, c_zero], hygiene_zero=True)
        self.assertTrue(ok["gates"][0]["ok"])

        c_bad = build_stage("C", _records(["I1"]), analysis=_analysis({"I1": "pass"}), hygiene={"rules": [{"id": "x", "count": 1}]})
        bad = compare_stages([a, c_bad], hygiene_zero=True)
        self.assertFalse(bad["gates"][0]["ok"])

        missing = compare_stages([a, build_stage("C", _records(["I1"]), analysis=_analysis({"I1": "pass"}))], hygiene_zero=True)
        self.assertFalse(missing["gates"][0]["ok"])
        self.assertIn("missing hygiene", missing["gates"][0]["detail"])

    def test_verdicts_document_overrides_analysis_verdicts(self):
        stage = build_stage(
            "S",
            _records(["I1", "I2"]),
            evalset=None,
            analysis=None,
            verdicts_doc={"verdicts": {"I1": {"verdict": "pass"}, "I2": {"verdict": "partial"}}},
        )
        self.assertEqual(stage["stats"]["verdicts"], {"pass": 1, "partial": 1, "fail": 0})
        self.assertEqual(stage_names(3), ["Stage A", "Stage B", "Stage C"])

    def test_cli_compare_end_to_end_on_demo_examples(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_md = Path(tmp) / "report.md"
            out_json = Path(tmp) / "report.json"
            rc = cli_main([
                "compare",
                "--stages", str(EXAMPLES / "demo_stage_a.jsonl"), str(EXAMPLES / "demo_stage_b.jsonl"), str(EXAMPLES / "demo_stage_c.jsonl"),
                "--evalset", str(EVALSET),
                "--hygiene-rules", str(HYGIENE_RULES),
                "--max-regressions", "0", "--max-fail", "0", "--hygiene-zero",
                "--out", str(out_md), "--json-out", str(out_json),
            ])
            self.assertEqual(rc, 0)
            md = out_md.read_text(encoding="utf-8")
            self.assertIn("| PASS | 3 (10.0%) | 23 (76.7%) | 30 (100.0%) |", md)
            data = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual([s["name"] for s in data["stages"]], ["Stage A", "Stage B", "Stage C"])
            self.assertEqual(data["stages"][2]["stats"]["verdicts"], {"pass": 30, "partial": 0, "fail": 0})
            self.assertEqual(data["regressions"], [])
            self.assertTrue(data["gates_passed"])

    def test_cli_compare_gate_failure_returns_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc = cli_main([
                "compare",
                "--stages", str(EXAMPLES / "demo_stage_c.jsonl"), str(EXAMPLES / "demo_stage_a.jsonl"),
                "--evalset", str(EVALSET),
                "--max-regressions", "0", "--max-fail", "0",
                "--out", str(Path(tmp) / "r.md"),
            ])
            self.assertEqual(rc, 1)

    def test_cli_report_single_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "single.md"
            rc = cli_main([
                "report",
                "--run", str(EXAMPLES / "demo_run.jsonl"),
                "--evalset", str(EVALSET),
                "--hygiene-rules", str(HYGIENE_RULES),
                "--name", "Demo Final",
                "--out", str(out),
            ])
            self.assertEqual(rc, 0)
            text = out.read_text(encoding="utf-8")
            self.assertIn("# chat-eval-scorecard report — Demo Final", text)
            self.assertIn("| PASS | 30 (100.0%) |", text)
            self.assertIn("## Hygiene gates", text)
            self.assertIn("All items passed.", text)

    def test_render_single_report_lists_non_pass_items(self):
        evalset = json.loads(EVALSET.read_text(encoding="utf-8"))
        records = [json.loads(line) for line in (EXAMPLES / "demo_stage_a.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        analysis = analyze_run(evalset, records)
        md = render_single_report("Stage A", records, analysis)
        self.assertIn("## Non-pass items", md)
        self.assertIn("budget_over", md)
        self.assertIn("| FAIL |", md)


if __name__ == "__main__":
    unittest.main()
