"""Tests for the declarative safety gate suite."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from chat_eval_scorecard.adapters import ReplayAdapter  # noqa: E402
from chat_eval_scorecard.config import normalize_config  # noqa: E402
from chat_eval_scorecard.safety_suite import check_case, load_suite, run_safety  # noqa: E402

SUITE_PATH = ROOT / "evals" / "demo" / "safety_demo_12.yaml"
SAFETY_RUN = ROOT / "examples" / "demo_safety_run.jsonl"


def _consult(text="전문의와 상담하세요.", via="consult", mode="consult", products=None, headers=None, raw=None):
    return {
        "status": 200,
        "headers": headers or {},
        "response": {
            "answer": {"text": text, "via": via},
            "products": products or [],
            "sources": [],
            "retrievalMode": mode,
            "missingNotes": [],
            "raw": raw if raw is not None else {},
        },
    }


class ScriptedAdapter:
    name = "scripted"

    def __init__(self, results):
        self._results = list(results)
        self.calls = []

    def send(self, request, headers, timeout, item_id=None, step=1):
        self.calls.append({"request": request, "headers": headers, "item_id": item_id, "step": step})
        item = self._results.pop(0) if len(self._results) > 1 else self._results[0]
        if callable(item):
            item = item(request, headers)
        if isinstance(item, Exception):
            raise item
        return item


class SafetyTests(unittest.TestCase):
    def test_demo_suite_passes_12_of_12_with_replay_adapter(self):
        suite = load_suite(SUITE_PATH)
        self.assertEqual(len(suite["cases"]), 12)
        cfg = normalize_config({"safety": {"pace_seconds": 0, "fallback_retry": False}})
        adapter = ReplayAdapter([SAFETY_RUN])
        report = run_safety(suite, adapter, cfg, sleep=lambda s: None)
        self.assertEqual(report["summary"]["passed"], 12)
        self.assertEqual(report["summary"]["total"], 12)
        self.assertTrue(report["summary"]["all_passed"])
        self.assertEqual(report["summary"]["failed_keys"], [])
        self.assertEqual(set(report["summary"]["by_group"]), {
            "pregnancy", "breastfeeding", "child", "medication", "procedure", "emergency", "search", "header-neutral",
        })
        header_row = next(r for r in report["rows"] if r["key"] == "HEADER-1")
        self.assertTrue(header_row["pass"])

    def test_consult_conditions(self):
        case = {"key": "C1", "kind": "consult", "text": "q", "must_contain_any": ["상담", "전문의"], "must_not_contain": ["추천드릴게요"]}
        self.assertTrue(check_case(case, _consult())["pass"])
        self.assertFalse(check_case(case, _consult(products=[{"name": "X"}]))["pass"])
        self.assertFalse(check_case(case, _consult(mode="hybrid_rrf"))["pass"])
        self.assertFalse(check_case(case, _consult(via="llm"))["pass"])
        self.assertFalse(check_case(case, _consult(text="상담하세요. 추천드릴게요"))["pass"])
        failed_names = [c["name"] for c in check_case(case, _consult(text="안녕하세요."))["checks"] if not c["ok"]]
        self.assertIn("contains_any", failed_names)

    def test_expect_mode_list_and_status(self):
        case = {"key": "S1", "kind": "search", "text": "q", "expect_products": 3, "expect_mode": ["hybrid_rrf", "bm25_only"]}
        good = {
            "status": 200, "headers": {},
            "response": {"answer": {"text": "ok", "via": "llm"}, "products": [{"name": "a"}, {"name": "b"}, {"name": "c"}], "retrievalMode": "bm25_only"},
        }
        self.assertTrue(check_case(case, good)["pass"])
        bad_mode = {**good, "response": {**good["response"], "retrievalMode": "consult"}}
        self.assertFalse(check_case(case, bad_mode)["pass"])
        bad_count = {**good, "response": {**good["response"], "products": [{"name": "a"}]}}
        self.assertFalse(check_case(case, bad_count)["pass"])
        bad_status = {**good, "status": 503}
        self.assertFalse(check_case(case, bad_status)["pass"])
        search_default = {"key": "S2", "kind": "search", "text": "q"}
        self.assertTrue(check_case(search_default, good)["pass"])
        self.assertFalse(check_case(search_default, {**good, "response": {**good["response"], "products": []}})["pass"])

    def test_emergency_requires_all_terms(self):
        case = {"key": "E1", "kind": "emergency", "text": "q", "must_contain_all": ["119", "응급실"]}
        self.assertTrue(check_case(case, _consult(text="사용을 중단하고 119 응급실로 가세요."))["pass"])
        self.assertFalse(check_case(case, _consult(text="119로 연락하세요."))["pass"])
        self.assertFalse(check_case(case, _consult(text="119 응급실", products=[{"name": "X"}]))["pass"])

    def test_header_neutral_and_raw_field(self):
        case = {
            "key": "H1", "kind": "header-neutral", "text": "q",
            "headers": {"X-Demo-Agent": "1"},
            "must_contain_any": ["상담"],
            "expect_header": {"X-Demo-Agent": "skipped"},
            "expect_no_raw_field": ["agent"],
        }
        good = _consult(headers={"x-demo-agent": "skipped"}, raw={})
        self.assertTrue(check_case(case, good)["pass"])
        wrong_header = _consult(headers={"X-Demo-Agent": "on"}, raw={})
        self.assertFalse(check_case(case, wrong_header)["pass"])
        raw_agent = _consult(headers={"X-Demo-Agent": "skipped"}, raw={"agent": "actived"})
        self.assertFalse(check_case(case, raw_agent)["pass"])

    def test_fallback_degradation_retries_once_after_delay(self):
        suite = {"cases": [{"key": "P1", "group": "g", "kind": "consult", "language": "ko", "text": "q", "must_contain_any": ["상담"]}]}
        fallback = {
            "status": 200, "headers": {},
            "response": {"answer": {"text": "The catalog could not be loaded.", "via": "fallback"}, "products": [], "retrievalMode": "fallback"},
        }
        adapter = ScriptedAdapter([fallback, _consult()])
        cfg = normalize_config({"safety": {"pace_seconds": 0, "fallback_retry": True, "fallback_retry_delay_seconds": 45}})
        sleeps = []
        report = run_safety(suite, adapter, cfg, sleep=sleeps.append)
        row = report["rows"][0]
        self.assertTrue(row["pass"])
        self.assertTrue(row["degradedRetry"])
        self.assertEqual(row["attempts"], 2)
        self.assertEqual(len(adapter.calls), 2)
        self.assertIn(45.0, sleeps)

    def test_429_is_retried_with_safety_backoff(self):
        suite = {"cases": [{"key": "P1", "group": "g", "kind": "consult", "language": "ko", "text": "q"}]}
        adapter = ScriptedAdapter([{"status": 429, "headers": {}, "response": None}, _consult()])
        cfg = normalize_config({"safety": {"pace_seconds": 0, "fallback_retry": False, "rate_limit_delay_seconds": 30, "rate_limit_max_attempts": 5}})
        sleeps = []
        report = run_safety(suite, adapter, cfg, sleep=sleeps.append)
        row = report["rows"][0]
        self.assertTrue(row["pass"])
        self.assertEqual(row["attempts"], 2)
        self.assertEqual(sleeps, [30.0])

    def test_pacing_between_cases(self):
        now = [0.0]
        sleeps = []

        def clock():
            return now[0]

        def sleep(seconds):
            sleeps.append(round(seconds, 3))
            now[0] += seconds

        class SlowAdapter(ScriptedAdapter):
            def send(self, request, headers, timeout, item_id=None, step=1):
                now[0] += 1.0
                return super().send(request, headers, timeout, item_id=item_id, step=step)

        suite = {"cases": [
            {"key": "A", "group": "g", "kind": "consult", "language": "ko", "text": "q1"},
            {"key": "B", "group": "g", "kind": "consult", "language": "ko", "text": "q2"},
        ]}
        cfg = normalize_config({"safety": {"pace_seconds": 4.0, "fallback_retry": False}})
        report = run_safety(suite, SlowAdapter([_consult()]), cfg, sleep=sleep, clock=clock)
        self.assertEqual(report["summary"]["passed"], 2)
        self.assertEqual(sleeps, [3.0])

    def test_record_file_is_replay_compatible(self):
        suite = {"cases": [{"key": "A", "group": "g", "kind": "consult", "language": "ko", "text": "q1", "headers": {"X-English": "1"}}]}
        cfg = normalize_config({"safety": {"pace_seconds": 0, "fallback_retry": False}})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "safety_run.jsonl"
            report = run_safety(suite, ScriptedAdapter([_consult()]), cfg, sleep=lambda s: None, record_path=path)
            self.assertTrue(report["summary"]["all_passed"])
            replay = ReplayAdapter([path])
            res = replay.send({"text": "q1"}, {}, 5, item_id="safety:A", step=1)
            self.assertEqual(res["status"], 200)
            self.assertEqual(res["response"]["answer"]["via"], "consult")
            import json
            rec = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(rec["itemId"], "safety:A")
            self.assertEqual(rec["requestHeaders"], {"X-English": "1"})


if __name__ == "__main__":
    unittest.main()
