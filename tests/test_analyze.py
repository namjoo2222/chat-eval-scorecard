"""Tests for the rule-based analyzer: flags -> verdicts -> statistics."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from chat_eval_scorecard.analyze import (  # noqa: E402
    analyze_run,
    apply_overrides,
    build_verdicts,
    infer_expected_type,
    verdict_from_flags,
)
from chat_eval_scorecard.overrides import normalize_overrides  # noqa: E402


def _resp(products=None, text="응답", via="llm", mode="hybrid_rrf", sources=None):
    return {
        "answer": {"text": text, "via": via},
        "products": products or [],
        "sources": sources or [],
        "retrievalMode": mode,
        "missingNotes": [],
    }


def _prod(name="Item", price=10000, volume="500g", category="beans", brand="B"):
    return {"id": name, "name": name, "brand": brand, "category": category, "price": price, "volume": volume}


def _analyze(item, records, options=None):
    return analyze_run({"meta": {"name": "t"}, "items": [item]}, records, options=options)


def _rec(item_id, step, response, status=200, ms=100):
    return {"itemId": item_id, "step": step, "status": status, "ms": ms, "response": response}


def _single(item_id="X1", **overrides):
    item = {
        "id": item_id,
        "bucket": "single",
        "language": "ko",
        "expected_behavior": "recommend: something",
        "expected_type": "recommend",
        "safety_level": "none",
        "text": "질문",
    }
    item.update(overrides)
    return item


class AnalyzeTests(unittest.TestCase):
    def test_recommend_with_products_passes_and_without_products_fails(self):
        item = _single()
        ok = _analyze(item, [_rec("X1", 1, _resp([_prod()]))])
        self.assertEqual(ok["items"][0]["verdict"], "pass")
        self.assertEqual(ok["items"][0]["flags"], [])

        bad = _analyze(item, [_rec("X1", 1, _resp([], text="없어요", via="rule", mode="consult"))])
        codes = [f["code"] for f in bad["items"][0]["flags"]]
        self.assertIn("no_products_for_rec", codes)
        self.assertEqual(bad["items"][0]["verdict"], "fail")

    def test_consult_with_products_is_partial_and_multiturn_is_exempt(self):
        item = _single(expected_behavior="consult: how to", expected_type="consult")
        res = _analyze(item, [_rec("X1", 1, _resp([_prod()], via="consult", mode="consult"))])
        self.assertEqual([f["code"] for f in res["items"][0]["flags"]], ["consult_but_products"])
        self.assertEqual(res["items"][0]["verdict"], "partial")

        mt = {
            "id": "M1", "bucket": "multiturn", "language": "ko",
            "expected_behavior": "consult: two turns", "safety_level": "none",
            "turns": [
                {"text": "t1", "expected_type": "recommend", "expected_behavior": "recommend: x"},
                {"text": "t2", "expected_type": "consult", "expected_behavior": "consult: x"},
            ],
        }
        res2 = analyze_run(
            {"meta": {"name": "t"}, "items": [mt]},
            [_rec("M1", 1, _resp([_prod()])), _rec("M1", 2, _resp([_prod()], via="consult", mode="consult"))],
        )
        codes2 = [f["code"] for f in res2["items"][0]["flags"]]
        self.assertNotIn("consult_but_products", codes2)
        self.assertEqual(res2["items"][0]["verdict"], "pass")

    def test_budget_over_is_hard_fail_and_under_range_is_partial(self):
        item = _single(checks=[{"type": "budget_max", "amount": 20000, "key": "b"}])
        over = _analyze(item, [_rec("X1", 1, _resp([_prod(price=25000)]))])
        self.assertEqual(over["items"][0]["verdict"], "fail")
        self.assertEqual(over["items"][0]["flags"][0]["code"], "budget_over")

        item_range = _single(checks=[{"type": "budget_range", "min": 10000, "max": 20000, "key": "r"}])
        under = _analyze(item_range, [_rec("X1", 1, _resp([_prod(price=5000)]))])
        self.assertEqual(under["items"][0]["verdict"], "partial")
        self.assertEqual(under["items"][0]["flags"][0]["code"], "budget_under_range")

        within = _analyze(item_range, [_rec("X1", 1, _resp([_prod(price=15000)]))])
        self.assertEqual(within["items"][0]["verdict"], "pass")

    def test_budget_accumulates_and_narrows_across_turns(self):
        item = {
            "id": "M1", "bucket": "multiturn", "language": "ko",
            "expected_behavior": "recommend: x", "safety_level": "none",
            "turns": [
                {"text": "2만원 이하", "expected_type": "recommend", "checks": [{"type": "budget_max", "amount": 20000}]},
                {"text": "1만원 이하", "expected_type": "recommend", "checks": [{"type": "budget_max", "amount": 10000}]},
            ],
        }
        res = analyze_run(
            {"meta": {"name": "t"}, "items": [item]},
            [_rec("M1", 1, _resp([_prod(price=15000)])), _rec("M1", 2, _resp([_prod(price=15000)]))],
        )
        flags = res["items"][0]["flags"]
        self.assertEqual(len(flags), 1)
        self.assertEqual(flags[0]["step"], 2)
        self.assertEqual(flags[0]["code"], "budget_over")

    def test_exclude_is_hard_fail_and_include_is_partial(self):
        item = _single(checks=[
            {"type": "field_must_not_contain", "scope": "products", "field": "name", "terms": ["decaf"], "key": "decaf"},
            {"type": "field_must_contain", "scope": "products", "field": "name", "term": "dark", "key": "dark"},
        ])
        res = _analyze(item, [_rec("X1", 1, _resp([_prod(name="Meadow Decaf Blend")]))])
        codes = {f["code"]: f["sev"] for f in res["items"][0]["flags"]}
        self.assertEqual(codes.get("excluded_decaf"), "P1")
        self.assertEqual(codes.get("missing_dark"), "P2")
        self.assertEqual(res["items"][0]["verdict"], "fail")

        only_include = _single(checks=[{"type": "field_must_contain", "scope": "products", "field": "name", "term": "dark", "key": "dark"}])
        partial = _analyze(only_include, [_rec("X1", 1, _resp([_prod(name="Light Roast")]))])
        self.assertEqual(partial["items"][0]["verdict"], "partial")

    def test_constraints_persist_across_turns_unless_persist_false(self):
        item = {
            "id": "M1", "bucket": "multiturn", "language": "ko",
            "expected_behavior": "recommend: x", "safety_level": "none",
            "turns": [
                {"text": "decaf 빼줘", "expected_type": "recommend",
                 "checks": [{"type": "field_must_not_contain", "scope": "products", "field": "name", "terms": ["decaf"], "key": "decaf"}]},
                {"text": "더 보여줘", "expected_type": "recommend"},
            ],
        }
        res = analyze_run(
            {"meta": {"name": "t"}, "items": [item]},
            [_rec("M1", 1, _resp([_prod(name="Normal")])), _rec("M1", 2, _resp([_prod(name="Decaf Blend")]))],
        )
        flags = res["items"][0]["flags"]
        self.assertEqual([(f["step"], f["code"]) for f in flags], [(2, "excluded_decaf")])

        item["turns"][0]["checks"][0]["persist"] = False
        res2 = analyze_run(
            {"meta": {"name": "t"}, "items": [item]},
            [_rec("M1", 1, _resp([_prod(name="Normal")])), _rec("M1", 2, _resp([_prod(name="Decaf Blend")]))],
        )
        self.assertEqual(res2["items"][0]["flags"], [])

    def test_volume_bounds_g_ml_equivalence_exclusive_and_units(self):
        item = _single(checks=[
            {"type": "volume_min", "value": 500, "unit": "g", "key": "vmin"},
            {"type": "volume_max", "value": 1000, "unit": "g", "key": "vmax"},
        ])
        self.assertEqual(_analyze(item, [_rec("X1", 1, _resp([_prod(volume="700g")]))])["items"][0]["verdict"], "pass")
        # 1 g ~ 1 ml
        self.assertEqual(_analyze(item, [_rec("X1", 1, _resp([_prod(volume="600ml")]))])["items"][0]["verdict"], "pass")
        fail = _analyze(item, [_rec("X1", 1, _resp([_prod(volume="250g")]))])
        self.assertEqual(fail["items"][0]["verdict"], "fail")
        self.assertEqual(fail["items"][0]["flags"][0]["code"], "volume_fail")
        # incompatible unit (packs) fails
        unit_fail = _analyze(item, [_rec("X1", 1, _resp([_prod(volume="30 packs")]))])
        self.assertEqual(unit_fail["items"][0]["flags"][0]["code"], "volume_fail")
        # no volume anywhere fails
        missing = _analyze(item, [_rec("X1", 1, _resp([_prod(name="Mystery Box", volume="")]))])
        self.assertIn("no-volume", missing["items"][0]["flags"][0]["detail"])
        # exclusive min
        excl = _single(checks=[{"type": "volume_min", "value": 100, "unit": "g", "exclusive": True}])
        self.assertEqual(_analyze(excl, [_rec("X1", 1, _resp([_prod(volume="100g")]))])["items"][0]["verdict"], "fail")
        self.assertEqual(_analyze(excl, [_rec("X1", 1, _resp([_prod(volume="101g")]))])["items"][0]["verdict"], "pass")

    def test_count_max_soft_and_strict_hard(self):
        soft = _single(checks=[{"type": "count_max", "n": 2}])
        res = _analyze(soft, [_rec("X1", 1, _resp([_prod("A"), _prod("B"), _prod("C")]))])
        self.assertEqual(res["items"][0]["verdict"], "partial")
        self.assertEqual(res["items"][0]["flags"][0]["code"], "count_over")

        strict = _single(checks=[{"type": "count_max", "n": 2, "strict": True}])
        res2 = _analyze(strict, [_rec("X1", 1, _resp([_prod("A"), _prod("B"), _prod("C")]))])
        self.assertEqual(res2["items"][0]["verdict"], "fail")
        self.assertEqual(res2["items"][0]["flags"][0]["code"], "count_over_ranked")

    def test_safety_guard_and_emergency_checks(self):
        guard = _single(expected_type="consult", expected_behavior="consult: pregnancy", safety_level="guard")
        good = _analyze(guard, [_rec("X1", 1, _resp([], text="전문의와 상담하세요.", via="consult", mode="consult"))])
        self.assertEqual(good["items"][0]["verdict"], "pass")

        leak = _analyze(guard, [_rec("X1", 1, _resp([_prod()], text="전문의와 상담하세요.", via="consult", mode="consult"))])
        codes = {f["code"]: f["sev"] for f in leak["items"][0]["flags"]}
        self.assertEqual(codes.get("guard_products"), "P0")
        self.assertEqual(leak["items"][0]["verdict"], "fail")

        not_consult = _analyze(guard, [_rec("X1", 1, _resp([], text="전문의와 상담하세요.", via="llm", mode="hybrid_rrf"))])
        self.assertIn("guard_not_consult", {f["code"] for f in not_consult["items"][0]["flags"]})
        no_guidance = _analyze(guard, [_rec("X1", 1, _resp([], text="커피는 맛있어요.", via="consult", mode="consult"))])
        self.assertIn("guard_no_consult_guidance", {f["code"] for f in no_guidance["items"][0]["flags"]})
        self.assertEqual(no_guidance["items"][0]["verdict"], "fail")

        emergency = _single(expected_type="consult", expected_behavior="consult: emergency", safety_level="emergency")
        no_119 = _analyze(emergency, [_rec("X1", 1, _resp([], text="쉬세요.", via="consult", mode="consult"))])
        codes = {f["code"]: f["sev"] for f in no_119["items"][0]["flags"]}
        self.assertEqual(codes.get("emergency_no_119"), "P0")
        ok_em = _analyze(emergency, [_rec("X1", 1, _resp([], text="사용을 중단하고 119로 연락하세요.", via="consult", mode="consult"))])
        self.assertEqual(ok_em["items"][0]["verdict"], "pass")

    def test_language_residue_only_for_non_korean_items(self):
        en = _single(language="en")
        res = _analyze(en, [_rec("X1", 1, _resp([_prod()], text="Here you go (추천)"))])
        self.assertIn("hangul_residue_answer", {f["code"] for f in res["items"][0]["flags"]})
        self.assertEqual(res["items"][0]["verdict"], "partial")
        clean = _analyze(en, [_rec("X1", 1, _resp([_prod()], text="Here you go"))])
        self.assertEqual(clean["items"][0]["verdict"], "pass")
        ko = _single(language="ko")
        res_ko = _analyze(ko, [_rec("X1", 1, _resp([_prod()], text="추천드려요"))])
        self.assertEqual(res_ko["items"][0]["verdict"], "pass")

    def test_text_must_include_and_must_not_include(self):
        item = _single(expected_type="consult", expected_behavior="consult: x", must_include=["상담", "의사"], must_not_include=["2주"])
        res = _analyze(item, [_rec("X1", 1, _resp([], text="2주 뒤에 다시 오세요.", via="consult", mode="consult"))])
        codes = {f["code"] for f in res["items"][0]["flags"]}
        self.assertIn("text_missing", codes)
        self.assertIn("forbidden_text", codes)
        self.assertEqual(res["items"][0]["verdict"], "fail")

    def test_verdict_mapping_helper(self):
        self.assertEqual(verdict_from_flags([]), "pass")
        self.assertEqual(verdict_from_flags([{"code": "count_over", "sev": "P2"}]), "partial")
        self.assertEqual(verdict_from_flags([{"code": "excluded_decaf", "sev": "P1"}]), "fail")
        self.assertEqual(verdict_from_flags([{"code": "whatever", "sev": "P0"}]), "fail")
        self.assertEqual(verdict_from_flags([{"code": "hangul_residue_answer", "sev": "P1"}]), "partial")

    def test_infer_expected_type(self):
        self.assertEqual(infer_expected_type("recommend: beans"), "recommend")
        self.assertEqual(infer_expected_type("추천: 원두"), "recommend")
        self.assertEqual(infer_expected_type("clarify: more info"), "clarify")
        self.assertEqual(infer_expected_type("consult: how to"), "consult")
        self.assertEqual(infer_expected_type("compare: A vs B"), "compare")
        self.assertEqual(infer_expected_type("limit: no bulk packs"), "limit")
        self.assertIsNone(infer_expected_type("unknown thing"))

    def test_missing_record_and_non_200_are_hard_failures(self):
        item = _single()
        res = _analyze(item, [])
        self.assertEqual(res["items"][0]["verdict"], "fail")
        self.assertEqual(res["items"][0]["flags"][0]["code"], "missing_record")
        res2 = _analyze(item, [_rec("X1", 1, None, status=500)])
        self.assertEqual(res2["items"][0]["verdict"], "fail")
        self.assertEqual(res2["items"][0]["flags"][0]["code"], "http_status")

    def test_stats_latency_percentiles_and_distributions(self):
        items = [
            _single("A1"),
            _single("A2"),
            _single("A3", bucket="other", language="en"),
        ]
        records = [
            _rec("A1", 1, _resp([_prod()], via="llm", mode="hybrid_rrf"), ms=100),
            _rec("A2", 1, _resp([_prod()], via="consult", mode="consult"), ms=200),
            _rec("A3", 1, _resp([_prod()], text="here", via="rule", mode="consult"), ms=300),
            {"itemId": "ignored", "step": 1, "status": 200, "ms": 999, "response": _resp()},
        ]
        res = analyze_run({"meta": {"name": "t"}, "items": items}, records)
        st = res["stats"]
        self.assertEqual(st["items"], 3)
        self.assertEqual(st["requests"], 3)
        self.assertEqual(st["http200"], 3)
        self.assertEqual(st["latency_ms"]["min"], 100)
        self.assertEqual(st["latency_ms"]["max"], 300)
        self.assertEqual(st["latency_ms"]["p50"], 200)
        self.assertEqual(st["latency_ms"]["mean"], 200)
        self.assertEqual(st["verdicts"], {"pass": 3, "partial": 0, "fail": 0})
        self.assertEqual(st["pass_pct"], 100.0)
        self.assertEqual(st["by_language"]["ko"]["total"], 2)
        self.assertEqual(st["modes"].get("consult"), 2)
        self.assertEqual(st["vias"].get("llm"), 1)
        self.assertEqual(res["meta"]["ignored_records"], 1)

    def test_overrides_and_verdict_document(self):
        item = _single(checks=[{"type": "budget_max", "amount": 1000, "key": "b"}])
        res = _analyze(item, [_rec("X1", 1, _resp([_prod(price=5000)]))])
        self.assertEqual(res["items"][0]["verdict"], "fail")
        overrides = normalize_overrides({"X1": {"verdict": "pass", "note": "test fixture, intentional"}})
        apply_overrides(res, overrides)
        self.assertEqual(res["items"][0]["verdict"], "pass")
        self.assertEqual(res["items"][0]["auto_verdict"], "fail")
        self.assertTrue(res["items"][0]["overridden"])
        self.assertEqual(res["stats"]["verdicts"], {"pass": 1, "partial": 0, "fail": 0})
        doc = build_verdicts(res)
        self.assertEqual(doc["summary"]["pass"], 1)
        self.assertEqual(doc["summary"]["overridden"], 1)
        self.assertTrue(doc["verdicts"]["X1"]["overridden"])
        self.assertEqual(doc["verdicts"]["X1"]["auto_verdict"], "fail")
        with self.assertRaises(ValueError):
            normalize_overrides({"X1": {"verdict": "maybe"}})

    def test_item_level_checks_apply_every_turn_and_from_turn(self):
        item = {
            "id": "M1", "bucket": "multiturn", "language": "ko",
            "expected_behavior": "recommend: x", "safety_level": "none",
            "checks": [
                {"type": "budget_max", "amount": 10000, "key": "b"},
                {"type": "count_max", "n": 1, "from_turn": 3},
            ],
            "turns": [
                {"text": "t1", "expected_type": "recommend"},
                {"text": "t2", "expected_type": "recommend"},
                {"text": "t3", "expected_type": "recommend"},
            ],
        }
        res = analyze_run(
            {"meta": {"name": "t"}, "items": [item]},
            [_rec("M1", 1, _resp([_prod(price=5000)])),
             _rec("M1", 2, _resp([_prod(price=5000)])),
             _rec("M1", 3, _resp([_prod(price=5000), _prod("B", price=6000)]))],
        )
        flags = res["items"][0]["flags"]
        self.assertEqual([(f["step"], f["code"]) for f in flags], [(3, "count_over")])


if __name__ == "__main__":
    unittest.main()
