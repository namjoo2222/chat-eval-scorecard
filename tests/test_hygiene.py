"""Tests for the declarative hygiene gate engine (10 demo rules)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from chat_eval_scorecard.hygiene import (  # noqa: E402
    load_rules,
    normalize_key,
    normalize_text,
    run_hygiene,
)

RULES_PATH = ROOT / "evals" / "demo" / "hygiene_blocklist_demo.yml"
RETIRED = "This sentence was retired from the knowledge base and must never be shown."
PREFIXED = "Outdated finding: cold brew contains no caffeine at all, so it is fine for everyone."


def _resp(
    text="정상적인 안내입니다.",
    products=None,
    sources=None,
    notes=None,
):
    return {
        "answer": {"text": text, "via": "llm"},
        "products": products if products is not None else [
            {"id": "P1", "name": "Good Bean 500g", "brand": "B", "category": "beans", "price": 10000, "volume": "500g"}
        ],
        "sources": sources if sources is not None else [
            {"title": "Good study", "publisher": "Journal of Food Science Education", "kind": "primary", "summary": "A clean summary."}
        ],
        "retrievalMode": "hybrid_rrf",
        "missingNotes": notes or [],
    }


def _rec(resp=None, item_id="T1", step=1, language="ko", status=200):
    return {
        "itemId": item_id,
        "step": step,
        "language": language,
        "status": status,
        "ms": 100,
        "response": resp if resp is not None else _resp(),
    }


class HygieneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules = load_rules(RULES_PATH)

    def _run(self, records, rules=None):
        return run_hygiene(records, rules or self.rules, base_dir=RULES_PATH.parent)

    def _count(self, rule_id, records):
        report = self._run(records)
        return report["summary"]["rule_counts"][rule_id], report["findings"][rule_id]

    def test_clean_records_are_all_zero(self):
        report = self._run([_rec(), _rec(item_id="T2", language="en", resp=_resp(text="All clean here."))])
        self.assertTrue(report["summary"]["all_zero"])
        self.assertEqual(report["summary"]["records"], 2)
        self.assertEqual(report["summary"]["sources_total"], 2)
        self.assertEqual(report["summary"]["responses_with_sources"], 2)
        self.assertEqual(len(report["rules"]), 10)
        for row in report["rules"]:
            self.assertEqual(row["count"], 0)
            self.assertTrue(row["ok"])

    def test_rule_weak_source_types(self):
        r = _resp(sources=[{"title": "T", "publisher": "Graduate Thesis Repository", "kind": "thesis", "summary": "S"}])
        count, hits = self._count("weak_source_types", [_rec(r)])
        self.assertEqual(count, 1)
        self.assertEqual(hits[0]["path"], "sources[0].publisher")

    def test_rule_blocklisted_text_exact_normalises_whitespace(self):
        r = _resp(text="  " + RETIRED.replace(" ", "   ") + "  ")
        count, _ = self._count("blocklisted_text_exact", [_rec(r)])
        self.assertEqual(count, 1)
        clean = _resp(text="This sentence is fine.")
        count2, _ = self._count("blocklisted_text_exact", [_rec(clean)])
        self.assertEqual(count2, 0)

    def test_rule_blocklisted_text_prefix40(self):
        r = _resp(notes=[PREFIXED + " Additional trailing words."])
        count, hits = self._count("blocklisted_text_prefix", [_rec(r)])
        self.assertEqual(count, 1)
        self.assertEqual(hits[0]["match"], "prefix40")

    def test_rule_disallowed_claims(self):
        count, _ = self._count("disallowed_claims", [_rec(_resp(text="This detox blend is a miracle cure."))])
        self.assertEqual(count, 1)
        count_kr, _ = self._count("disallowed_claims", [_rec(_resp(text="만병통치 차입니다."))])
        self.assertEqual(count_kr, 1)

    def test_rule_weak_evidence_level(self):
        r = _resp(sources=[{"title": "T", "publisher": "Journal X", "kind": "primary", "summary": "Findings come from an in vitro cell culture experiment."}])
        count, _ = self._count("weak_evidence_level", [_rec(r)])
        self.assertEqual(count, 1)

    def test_rule_source_blocklist_any_of_is_normalised(self):
        r = _resp(sources=[{"title": "T", "publisher": "  journal  of culinary  hobbies ", "kind": "primary", "summary": "S"}])
        count, hits = self._count("source_blocklist", [_rec(r)])
        self.assertEqual(count, 1)
        self.assertEqual(hits[0]["match"], "journal of culinary hobbies")

    def test_rule_non_primary_sources(self):
        r = _resp(sources=[{"title": "T", "publisher": "Industry Press Release", "kind": "press", "summary": "S"}])
        count, _ = self._count("non_primary_sources", [_rec(r)])
        self.assertEqual(count, 1)

    def test_rule_script_residue_counts_responses_and_skips_ko(self):
        en = _rec(_resp(text="Here you go (추천).", notes=["메모 추천"]), item_id="E1", language="en")
        report = self._run([en])
        self.assertEqual(report["summary"]["rule_counts"]["script_residue"], 1)
        self.assertEqual(len(report["findings"]["script_residue"]), 2)  # two fields, one response

        ko = _rec(_resp(text="한국어 응답은 괜찮습니다."), item_id="K1", language="ko")
        self.assertEqual(self._run([ko])["summary"]["rule_counts"]["script_residue"], 0)

        # language can be resolved from the evalset map when the record lacks it
        no_lang = _rec(_resp(text="Here (추천)"), item_id="E2")
        no_lang["language"] = None
        report2 = run_hygiene([no_lang], self.rules, base_dir=RULES_PATH.parent, language_by_item={"E2": "en"})
        self.assertEqual(report2["summary"]["rule_counts"]["script_residue"], 1)

    def test_rule_null_required_fields(self):
        r = _resp(products=[
            {"id": "P1", "name": "A", "price": None},
            {"id": "P2", "name": "B"},
            {"id": "P3", "name": "C", "price": 0},
        ])
        count, hits = self._count("null_required_fields", [_rec(r)])
        self.assertEqual(count, 2)
        self.assertEqual([h["path"] for h in hits], ["products[0].price", "products[1].price"])

    def test_rule_transient_failures(self):
        bad_status = _rec(_resp(), item_id="T1", status=500)
        fallback = _rec(_resp(text="The catalog could not be loaded. Please try again shortly."), item_id="T2")
        good = _rec(_resp(), item_id="T3")
        report = self._run([bad_status, fallback, good])
        self.assertEqual(report["summary"]["rule_counts"]["transient_failures"], 2)
        self.assertFalse(report["summary"]["all_zero"])

    def test_multiple_records_accumulate_counts(self):
        records = [
            _rec(_resp(text=RETIRED), item_id="T1"),
            _rec(_resp(text=RETIRED), item_id="T2"),
            _rec(_resp(text="clean"), item_id="T3"),
        ]
        count, hits = self._count("blocklisted_text_exact", records)
        self.assertEqual(count, 2)
        self.assertEqual({h["itemId"] for h in hits}, {"T1", "T2"})
        self.assertEqual(len(hits), 2)

    def test_list_file_and_unknown_kind(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "block.txt").write_text("- \"forbidden line one\"\n- \"forbidden line two\"\n", encoding="utf-8")
            rules = {
                "rules": [
                    {
                        "id": "from_file",
                        "kind": "blocklist",
                        "scope": "text_fields",
                        "match": "contains",
                        "list_file": "block.txt",
                        "expect": 0,
                    }
                ]
            }
            report = run_hygiene([_rec(_resp(text="Here is a forbidden line one indeed."))], rules, base_dir=tmp_path)
            self.assertEqual(report["summary"]["rule_counts"]["from_file"], 1)

            bad_rules = {"rules": [{"id": "x", "kind": "nope", "scope": "text_fields", "pattern": "a"}]}
            with self.assertRaises(ValueError):
                run_hygiene([_rec()], bad_rules)

    def test_normalize_helpers(self):
        self.assertEqual(normalize_text("  a   b  "), "a b")
        self.assertEqual(normalize_key("A–B  C"), "a-b c")


if __name__ == "__main__":
    unittest.main()
