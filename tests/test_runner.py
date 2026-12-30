"""Tests for the resumable runner, adapters and multi-turn carry rules."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from chat_eval_scorecard.adapters import ReplayAdapter, HttpJsonAdapter  # noqa: E402
from chat_eval_scorecard.config import normalize_config  # noqa: E402
from chat_eval_scorecard.runner import (  # noqa: E402
    Runner,
    load_run_records,
    next_previous_items,
    run_evalset,
)


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length) if length else b"{}"
        body = json.loads(raw.decode("utf-8"))
        plan = self.server.plan  # type: ignore[attr-defined]
        self.server.requests.append(  # type: ignore[attr-defined]
            {"body": body, "headers": {k.lower(): v for k, v in self.headers.items()}}
        )
        queue = plan.get(body.get("text"))
        if queue:
            status, payload = queue.pop(0) if len(queue) > 1 else queue[0]
        else:
            status, payload = 200, {
                "answer": {"text": "기본 응답", "via": "llm"},
                "products": [],
                "sources": [],
                "retrievalMode": "hybrid_rrf",
                "missingNotes": [],
            }
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):  # silence test server
        return


class _Server:
    def __init__(self, plan):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.plan = plan  # type: ignore[attr-defined]
        self.httpd.requests = []  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/api/chat"

    @property
    def requests(self):
        return self.httpd.requests  # type: ignore[attr-defined]


def _cfg(endpoint, **overrides):
    raw = {
        "concurrency": 1,
        "pace_seconds": 0,
        "timeout_seconds": 5,
        "adapter": {"type": "http_json", "endpoint": endpoint},
        "request": {"send_lang": False},
    }
    raw.update(overrides)
    return normalize_config(raw)


def _evalset(*items):
    return {"meta": {"name": "test"}, "items": list(items)}


class RunnerTests(unittest.TestCase):
    def test_single_turn_http_json_run_writes_normalized_records(self):
        plan = {
            "원두 추천": [(
                200,
                {
                    "answer": {"text": "추천드려요", "via": "llm"},
                    "products": [{"id": "P1", "name": "Bean A", "brand": "B", "category": "beans", "priceKrw": "12000", "volume": "500g"}],
                    "studies": [{"journal": "J", "title": "T", "summary": "S"}],
                    "retrievalMode": "hybrid_rrf",
                    "missingNotes": [],
                },
            )]
        }
        with _Server(plan) as srv, tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "run.jsonl"
            cfg = normalize_config({
                "concurrency": 1,
                "pace_seconds": 0,
                "timeout_seconds": 5,
                "adapter": {"type": "http_json", "endpoint": srv.url},
                "response_map": {
                    "answer_text": "answer.text",
                    "answer_via": "answer.via",
                    "products": "products",
                    "sources": "studies",
                    "retrieval_mode": "retrievalMode",
                    "missing_notes": "missingNotes",
                },
                "product_map": {
                    "id": "id", "name": "name", "brand": "brand", "category": "category",
                    "price": "priceKrw", "volume": "volume",
                },
                "source_map": {"title": "title", "publisher": "journal", "kind": "kind", "summary": "summary"},
            })
            ev = _evalset({"id": "A1", "bucket": "single", "language": "ko", "expected_behavior": "recommend: x", "text": "원두 추천"})
            summary = run_evalset(cfg, ev, HttpJsonAdapter(
                endpoint=srv.url,
                request_map=cfg["request_map"],
                response_map=cfg["response_map"],
                product_map=cfg["product_map"],
                source_map=cfg["source_map"],
            ), out)
            self.assertEqual(summary["requests_written"], 1)
            self.assertEqual(summary["errors"], 0)
            records = load_run_records(out)
            self.assertEqual(len(records), 1)
            rec = records[0]
            self.assertEqual(rec["status"], 200)
            self.assertEqual(rec["itemId"], "A1")
            self.assertEqual(rec["response"]["answer"]["text"], "추천드려요")
            self.assertEqual(rec["response"]["products"][0]["name"], "Bean A")
            self.assertEqual(rec["response"]["products"][0]["price"], 12000)
            self.assertEqual(rec["response"]["sources"][0]["publisher"], "J")
            self.assertEqual(rec["response"]["retrievalMode"], "hybrid_rrf")
            self.assertEqual(srv.requests[0]["body"]["text"], "원두 추천")

    def test_retry_on_429_then_success(self):
        plan = {
            "질문": [
                (429, {"error": "rate limited"}),
                (200, {"answer": {"text": "ok", "via": "llm"}, "products": []}),
            ]
        }
        sleeps = []
        with _Server(plan) as srv, tempfile.TemporaryDirectory() as tmp:
            cfg = _cfg(srv.url)
            adapter = HttpJsonAdapter(srv.url, cfg["request_map"], cfg["response_map"], cfg["product_map"], cfg["source_map"])
            runner = Runner(cfg, adapter, Path(tmp) / "run.jsonl", sleep=sleeps.append)
            ev = _evalset({"id": "A1", "bucket": "single", "language": "ko", "expected_behavior": "consult: x", "text": "질문"})
            runner.run(ev["items"])
            recs = load_run_records(Path(tmp) / "run.jsonl")
            self.assertEqual(recs[0]["attempts"], 2)
            self.assertEqual(recs[0]["status"], 200)
            self.assertEqual(sleeps, [25.0])

    def test_retry_on_5xx_and_give_up_after_max_attempts(self):
        plan = {
            "질문": [(500, {"error": "boom"}), (500, {"error": "boom"}), (200, {"answer": {"text": "ok", "via": "llm"}, "products": []})],
            "계속실패": [(503, {"error": "down"})],
        }
        sleeps = []
        with _Server(plan) as srv, tempfile.TemporaryDirectory() as tmp:
            cfg = _cfg(srv.url)
            adapter = HttpJsonAdapter(srv.url, cfg["request_map"], cfg["response_map"], cfg["product_map"], cfg["source_map"])
            out = Path(tmp) / "run.jsonl"
            runner = Runner(cfg, adapter, out, sleep=sleeps.append)
            ev = _evalset(
                {"id": "A1", "bucket": "single", "language": "ko", "expected_behavior": "consult: x", "text": "질문"},
                {"id": "A2", "bucket": "single", "language": "ko", "expected_behavior": "consult: x", "text": "계속실패"},
            )
            runner.run(ev["items"])
            recs = {r["itemId"]: r for r in load_run_records(out)}
            self.assertEqual(recs["A1"]["attempts"], 3)
            self.assertEqual(recs["A1"]["status"], 200)
            self.assertEqual(recs["A2"]["attempts"], 3)
            self.assertEqual(recs["A2"]["status"], 503)
            # 8s + 8s for A1, 8s + 8s for A2
            self.assertEqual(sleeps.count(8.0), 4)

    def test_network_error_is_retried_then_recorded(self):
        class FlakyAdapter:
            name = "flaky"

            def __init__(self):
                self.calls = 0

            def send(self, request, headers, timeout, item_id=None, step=1):
                self.calls += 1
                if self.calls < 2:
                    raise ConnectionError("reset by peer")
                return {"status": 200, "headers": {}, "response": {"answer": {"text": "ok", "via": "llm"}, "products": []}}

        sleeps = []
        with tempfile.TemporaryDirectory() as tmp:
            cfg = normalize_config({})
            out = Path(tmp) / "run.jsonl"
            runner = Runner(cfg, FlakyAdapter(), out, sleep=sleeps.append)
            ev = _evalset({"id": "A1", "bucket": "single", "language": "ko", "expected_behavior": "consult: x", "text": "q"})
            runner.run(ev["items"])
            rec = load_run_records(out)[0]
            self.assertEqual(rec["attempts"], 2)
            self.assertEqual(rec["status"], 200)
            self.assertEqual(sleeps, [6.0])

    def test_resume_skips_completed_records(self):
        plan = {
            "첫번째": [(200, {"answer": {"text": "1", "via": "llm"}, "products": []})],
            "두번째": [(200, {"answer": {"text": "2", "via": "llm"}, "products": []})],
        }
        with _Server(plan) as srv, tempfile.TemporaryDirectory() as tmp:
            cfg = _cfg(srv.url)
            adapter = HttpJsonAdapter(srv.url, cfg["request_map"], cfg["response_map"], cfg["product_map"], cfg["source_map"])
            out = Path(tmp) / "run.jsonl"
            ev = _evalset(
                {"id": "A1", "bucket": "single", "language": "ko", "expected_behavior": "consult: x", "text": "첫번째"},
                {"id": "A2", "bucket": "single", "language": "ko", "expected_behavior": "consult: x", "text": "두번째"},
            )
            first = run_evalset(cfg, ev, adapter, out, only=["A1"])
            self.assertEqual(first["requests_written"], 1)
            second = run_evalset(cfg, ev, adapter, out)
            self.assertEqual(second["skipped_existing"], 1)
            self.assertEqual(second["requests_written"], 1)
            self.assertEqual(len(load_run_records(out)), 2)
            self.assertEqual(len(srv.requests), 2)

    def test_multiturn_previous_and_previous_items_carry(self):
        plan = {
            "t1": [(200, {
                "answer": {"text": "추천", "via": "llm"},
                "products": [
                    {"name": "A", "category": "beans", "price": 1000},
                    {"name": "B", "category": "beans", "price": 2000},
                    {"name": "C", "category": "beans", "price": 3000},
                    {"name": "D", "category": "beans", "price": 4000},
                ],
                "retrievalMode": "hybrid_rrf",
            })],
            "t2": [(200, {
                "answer": {"text": "어떤 기준인가요?", "via": "llm"},
                "products": [],
                "retrievalMode": "clarify",
            })],
            "t3": [(200, {"answer": {"text": "정리", "via": "llm"}, "products": [], "retrievalMode": "hybrid_rrf"})],
        }
        with _Server(plan) as srv, tempfile.TemporaryDirectory() as tmp:
            cfg = _cfg(srv.url, request={
                "defaults": {"limit": 10},
                "multiturn": {"limit": 9, "input_source": "chat"},
                "send_lang": False,
            })
            adapter = HttpJsonAdapter(srv.url, cfg["request_map"], cfg["response_map"], cfg["product_map"], cfg["source_map"])
            out = Path(tmp) / "run.jsonl"
            ev = _evalset({
                "id": "M1", "bucket": "multiturn", "language": "ko", "expected_behavior": "recommend: x",
                "turns": [{"text": "t1"}, {"text": "t2"}, {"text": "t3"}],
            })
            run_evalset(cfg, ev, adapter, out)
            sent = [r["body"] for r in srv.requests]
            self.assertNotIn("previous", sent[0])
            self.assertEqual(sent[0]["limit"], 9)
            self.assertEqual(sent[0]["input_source"], "chat")
            self.assertEqual(sent[1]["previous"], "t1")
            self.assertEqual([p["name"] for p in sent[1]["previous_items"]], ["A", "B", "C"])
            self.assertEqual(sent[1]["previous_items"][0], {"name": "A", "category": "beans", "price": 1000})
            # clarify with no products keeps previous items
            self.assertEqual(sent[2]["previous"], "t1 t2")
            self.assertEqual([p["name"] for p in sent[2]["previous_items"]], ["A", "B", "C"])

    def test_next_previous_items_rules(self):
        prods = [{"name": f"P{i}", "category": "c", "price": i} for i in range(5)]
        resp_products = {"products": prods, "answer": {"text": "x", "via": "llm"}, "retrievalMode": "hybrid_rrf"}
        self.assertEqual(len(next_previous_items(resp_products, [])), 3)
        clarify = {"products": [], "answer": {"text": "어떤 걸 원해?", "via": "llm"}, "retrievalMode": "clarify"}
        keep = [{"name": "old", "category": "c", "price": 1}]
        self.assertEqual(next_previous_items(clarify, keep), keep)
        list_consult = {
            "products": [],
            "answer": {"text": "1번 A\n2번 B", "via": "consult"},
            "retrievalMode": "consult",
        }
        self.assertEqual(next_previous_items(list_consult, keep), keep)
        plain_consult = {
            "products": [],
            "answer": {"text": "상담이 필요합니다.", "via": "consult"},
            "retrievalMode": "consult",
        }
        self.assertEqual(next_previous_items(plain_consult, keep), [])
        empty = {"products": [], "answer": {"text": "???", "via": "rule"}, "retrievalMode": "hybrid_rrf"}
        self.assertEqual(next_previous_items(empty, keep), [])

    def test_pacing_waits_between_requests_per_worker(self):
        now = [0.0]
        sleeps = []

        def clock():
            return now[0]

        def sleep(seconds):
            sleeps.append(round(seconds, 3))
            now[0] += seconds

        class SlowAdapter:
            name = "slow"

            def send(self, request, headers, timeout, item_id=None, step=1):
                now[0] += 0.5  # simulated work
                return {"status": 200, "headers": {}, "response": {"answer": {"text": "ok", "via": "llm"}, "products": []}}

        with tempfile.TemporaryDirectory() as tmp:
            cfg = normalize_config({"pace_seconds": 3.0})
            out = Path(tmp) / "run.jsonl"
            runner = Runner(cfg, SlowAdapter(), out, sleep=sleep, clock=clock)
            ev = _evalset(
                {"id": "A1", "bucket": "single", "language": "ko", "expected_behavior": "consult: x", "text": "1"},
                {"id": "A2", "bucket": "single", "language": "ko", "expected_behavior": "consult: x", "text": "2"},
            )
            runner.run(ev["items"])
            self.assertEqual(sleeps, [2.5])

    def test_replay_adapter_returns_recorded_response_and_ms(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rec.jsonl"
            path.write_text("\n".join([
                json.dumps({"itemId": "A1", "step": 1, "status": 200, "ms": 1234,
                            "response": {"answer": {"text": "replayed", "via": "llm"}, "products": []}}),
            ]) + "\n", encoding="utf-8")
            adapter = ReplayAdapter([path])
            res = adapter.send({"text": "q"}, {}, 5, item_id="A1", step=1)
            self.assertEqual(res["status"], 200)
            self.assertEqual(res["response"]["answer"]["text"], "replayed")
            self.assertEqual(res["ms"], 1234)
            missing = adapter.send({"text": "q"}, {}, 5, item_id="Z9", step=1)
            self.assertEqual(missing["status"], 404)


if __name__ == "__main__":
    unittest.main()
