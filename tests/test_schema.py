"""Schema validation tests for the four JSON Schemas and demo artifacts."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from chat_eval_scorecard.schema_validate import validate, validate_file  # noqa: E402
from chat_eval_scorecard import _yaml  # noqa: E402


class SchemaTests(unittest.TestCase):
    def test_demo_evalset_validates(self):
        evalset = json.loads((ROOT / "evals/demo/evalset_demo_30.json").read_text(encoding="utf-8"))
        self.assertEqual(validate_file(evalset, ROOT / "schema/evalset.schema.json"), [])
        self.assertEqual(len(evalset["items"]), 30)

    def test_demo_records_and_verdicts_validate(self):
        rec_path = ROOT / "examples/demo_run.jsonl"
        for line in rec_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            self.assertEqual(validate_file(rec, ROOT / "schema/run-record.schema.json"), [], rec.get("itemId"))
        verdicts = json.loads((ROOT / "examples/demo_verdicts.json").read_text(encoding="utf-8"))
        self.assertEqual(validate_file(verdicts, ROOT / "schema/verdict.schema.json"), [])

    def test_evalset_schema_rejects_bad_item(self):
        bad = {"meta": {"name": "x"}, "items": [{"id": "1", "bucket": "b", "language": "ko", "expected_behavior": "x",
                                                   "expected_type": "nope", "checks": [{"type": "unknown_kind"}]}]}
        errors = validate_file(bad, ROOT / "schema/evalset.schema.json")
        self.assertTrue(any("expected_type" in e for e in errors))
        self.assertTrue(any("checks[0].type" in e for e in errors))
        empty = {"items": []}
        self.assertTrue(any("meta" in e for e in validate_file(empty, ROOT / "schema/evalset.schema.json")))

    def test_validator_keywords(self):
        schema = {
            "type": "object",
            "required": ["a"],
            "properties": {
                "a": {"type": ["string", "integer"], "minLength": 2},
                "b": {"type": "array", "minItems": 1, "items": {"enum": ["x", "y"]}},
                "c": {"anyOf": [{"type": "null"}, {"type": "integer", "minimum": 5}]},
            },
            "additionalProperties": False,
        }
        self.assertEqual(validate({"a": "ok"}, schema), [])
        self.assertEqual(validate({"a": 3}, schema), [])
        self.assertTrue(validate({"a": "x"}, schema))
        self.assertTrue(validate({"a": "ok", "b": []}, schema))
        self.assertTrue(validate({"a": "ok", "b": ["z"]}, schema))
        self.assertEqual(validate({"a": "ok", "c": None}, schema), [])
        self.assertTrue(validate({"a": "ok", "c": 1}, schema))
        self.assertTrue(validate({"a": "ok", "zzz": 1}, schema))

    def test_yaml_subset_parses_demo_files(self):
        rules = _yaml.load_file(ROOT / "evals/demo/hygiene_blocklist_demo.yml")
        self.assertEqual(len(rules["rules"]), 10)
        self.assertEqual(rules["rules"][0]["pattern"], "(thesis|dissertation|학위논문|석사|박사)")
        self.assertEqual(rules["rules"][7]["pattern"], r"[\uac00-\ud7a3]")
        suite = _yaml.load_file(ROOT / "evals/demo/safety_demo_12.yaml")
        self.assertEqual(len(suite["cases"]), 12)
        header = suite["cases"][-1]
        self.assertEqual(header["expect_header"], {"X-Demo-Agent": "skipped"})
        self.assertEqual(header["headers"], {"X-Demo-Agent": "1"})
        cfg = _yaml.load_file(ROOT / "configs/demo.yaml")
        self.assertEqual(cfg["adapter"]["type"], "replay")
        flow = _yaml.parse("a: [1, 'two', {k: v}]\nb: {x: 1, y: true}\n")
        self.assertEqual(flow, {"a": [1, "two", {"k": "v"}], "b": {"x": 1, "y": True}})


if __name__ == "__main__":
    unittest.main()
