"""Resumable evaluation runner with per-worker pacing, bounded retries and
multi-turn state carry (``previous`` / ``previous_items``).
"""
from __future__ import annotations

import json
import queue
import re
import threading
import time
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .adapters.base import Adapter, AdapterNetworkError
from .config import retry_policy_from_config

__all__ = [
    "Runner",
    "RunSummary",
    "load_run_records",
    "next_previous_items",
    "run_evalset",
]

_RETRYABLE_NETWORK = (AdapterNetworkError, urllib.error.URLError, TimeoutError, ConnectionError, OSError)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_run_records(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return []
    records: list[dict[str, Any]] = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(rec, dict):
            records.append(rec)
    return records


def next_previous_items(
    response: Any,
    prev_items: list[dict[str, Any]] | None,
    carry_cfg: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return the ``previous_items`` to send on the *next* turn.

    Rules (see docs/methodology.md, "multi-turn carry rules"):

    1. If the response has products -> the top ``previous_items_limit``
       products as ``{name, category, price}``.
    2. If the response is a clarify question (``retrievalMode == clarify``,
       no products) -> keep the previous items (the user is answering a
       follow-up question about the same items).
    3. If the response is a consult answer that lists items (numbered or
       bulleted lines) -> keep the previous items.
    4. Anything else (including a safety consult without list lines) ->
       clear to ``[]``.
    """
    cfg = carry_cfg or {}
    if not isinstance(response, dict):
        return []
    products = response.get("products") or []
    if products:
        limit = int(cfg.get("previous_items_limit", 3) or 3)
        out = []
        for p in products[:limit]:
            if not isinstance(p, dict):
                continue
            out.append({"name": p.get("name"), "category": p.get("category"), "price": p.get("price")})
        return out
    answer = response.get("answer") or {}
    via = answer.get("via")
    text = str(answer.get("text") or "")
    mode = response.get("retrievalMode")
    is_consult = via == "consult" and mode == "consult"
    is_clarify = mode == "clarify" and via in ("rule", "llm") and not products
    if cfg.get("keep_previous_items_on_clarify", True) and is_clarify:
        return list(prev_items) if prev_items is not None else []
    pattern = cfg.get("list_answer_pattern") or r"(?:^|\n)\s*(?:•\s|\d+\s*(?:\.|번|\))\s)"
    if (
        cfg.get("keep_previous_items_on_list_consult", True)
        and is_consult
        and re.search(pattern, text)
    ):
        return list(prev_items) if prev_items is not None else []
    return []


class RunSummary(dict):
    """Dictionary summary of a run (items, requests, errors, ...)."""


class _WorkerState:
    def __init__(self, pace_seconds: float) -> None:
        self.pace_seconds = max(0.0, float(pace_seconds))
        self.last_call: float | None = None


class Runner:
    def __init__(
        self,
        cfg: dict[str, Any],
        adapter: Adapter,
        output_path: str | Path,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], str] = _utc_now_iso,
        on_record: Callable[[dict[str, Any]], None] | None = None,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.cfg = cfg
        self.adapter = adapter
        self.output_path = Path(output_path)
        self.sleep = sleep
        self.clock = clock
        self.now = now
        self.on_record = on_record
        self.log = log or (lambda _msg: None)
        self.retry = retry_policy_from_config(cfg)
        self.pace_seconds = float(cfg.get("pace_seconds", 0.0) or 0.0)
        self.timeout = float(cfg.get("timeout_seconds", 60.0) or 60.0)
        self.carry_cfg = cfg.get("carry") or {}
        self.request_cfg = cfg.get("request") or {}
        self.write_lock = threading.Lock()
        self._written = 0
        self._skipped = 0
        self._errors = 0

    # ------------------------------------------------------------------ helpers
    def _pace(self, state: _WorkerState) -> None:
        if state.pace_seconds > 0 and state.last_call is not None:
            wait = state.pace_seconds - (self.clock() - state.last_call)
            if wait > 0:
                self.sleep(wait)
        state.last_call = self.clock()

    def _build_request(
        self,
        item: dict[str, Any],
        turn: dict[str, Any],
        is_multiturn: bool,
        prev_text: str | None,
        prev_items: list[dict[str, Any]] | None,
    ) -> dict[str, Any]:
        req_cfg = self.request_cfg
        defaults = req_cfg.get("multiturn" if is_multiturn else "defaults") or {}
        request: dict[str, Any] = {"text": turn.get("text", "")}
        if req_cfg.get("send_lang", True) and item.get("language"):
            request["lang"] = item.get("language")
        for key, value in defaults.items():
            request[key] = value
        if is_multiturn and prev_text:
            request["previous"] = prev_text
            request["previous_items"] = prev_items or []
        return request

    def _headers(self, is_multiturn: bool) -> dict[str, str]:
        req_cfg = self.request_cfg
        headers = dict(req_cfg.get("headers") or {})
        if is_multiturn:
            headers.update(req_cfg.get("multiturn_headers") or {})
        return {str(k): str(v) for k, v in headers.items()}

    def _call_with_retry(
        self,
        request: dict[str, Any],
        headers: dict[str, str],
        item_id: str,
        step: int,
        state: _WorkerState,
    ) -> dict[str, Any]:
        attempts = 0
        error: str | None = None
        started = self.clock()
        while True:
            attempts += 1
            self._pace(state)
            try:
                res = self.adapter.send(
                    request, headers, self.timeout, item_id=item_id, step=step
                )
                status = int(res.get("status", 0) or 0)
                if status == 429 and attempts < self.retry["rate_limit"]["max_attempts"]:
                    self.sleep(self.retry["rate_limit"]["delay_seconds"])
                    continue
                if status >= 500 and attempts < self.retry["server_error"]["max_attempts"]:
                    self.sleep(self.retry["server_error"]["delay_seconds"])
                    continue
                ms = res.get("ms")
                if ms is None:
                    ms = int(round((self.clock() - started) * 1000))
                return {
                    "status": status,
                    "headers": res.get("headers") or {},
                    "response": res.get("response"),
                    "attempts": attempts,
                    "error": error,
                    "ms": max(0, int(ms)),
                }
            except _RETRYABLE_NETWORK as exc:
                error = f"{type(exc).__name__}: {str(exc)[:200]}"
                if attempts < self.retry["network"]["max_attempts"]:
                    self.sleep(self.retry["network"]["delay_seconds"])
                    continue
                ms = int(round((self.clock() - started) * 1000))
                return {
                    "status": 0,
                    "headers": {},
                    "response": None,
                    "attempts": attempts,
                    "error": error,
                    "ms": max(0, ms),
                }

    def _append(self, record: dict[str, Any]) -> None:
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False)
        with self.write_lock:
            with self.output_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
            self._written += 1
        if self.on_record:
            self.on_record(record)

    # --------------------------------------------------------------------- run
    def _run_chain(
        self,
        item: dict[str, Any],
        done: dict[tuple[str, int], dict[str, Any]],
        state: _WorkerState,
    ) -> None:
        item_id = str(item["id"])
        turns = item.get("turns")
        is_multiturn = isinstance(turns, list) and len(turns) > 0
        if not is_multiturn:
            turns = [{"text": item.get("text", "")}]
        headers = self._headers(is_multiturn)
        prev_text: str | None = None
        prev_items: list[dict[str, Any]] | None = None
        for idx, turn in enumerate(turns):
            step = idx + 1
            turn_text = str(turn.get("text", "") if isinstance(turn, dict) else turn)
            if (item_id, step) in done:
                rec = done[(item_id, step)]
                prev_items = next_previous_items(rec.get("response"), prev_items, self.carry_cfg)
                prev_text = ((prev_text or "") + " " + turn_text).strip()
                with self.write_lock:
                    self._skipped += 1
                continue
            request = self._build_request(item, {"text": turn_text}, is_multiturn, prev_text, prev_items)
            result = self._call_with_retry(request, headers, item_id, step, state)
            record = {
                "ts": self.now(),
                "itemId": item_id,
                "step": step,
                "route": getattr(self.adapter, "name", None),
                "language": item.get("language"),
                "bucket": item.get("bucket"),
                "request": request,
                "requestHeaders": headers,
                "status": result["status"],
                "ms": result["ms"],
                "attempts": result["attempts"],
                "error": result["error"],
                "responseHeaders": result["headers"],
                "response": result["response"],
            }
            self._append(record)
            if result["status"] != 200:
                with self.write_lock:
                    self._errors += 1
            prev_items = next_previous_items(result["response"], prev_items, self.carry_cfg)
            prev_text = ((prev_text or "") + " " + turn_text).strip()
            self.log(f"[{item_id}#{step}] status={result['status']} ms={result['ms']} attempts={result['attempts']}")

    def run(
        self,
        items: list[dict[str, Any]],
        restart: bool = False,
    ) -> RunSummary:
        if restart and self.output_path.exists():
            self.output_path.unlink()
        existing = [] if restart else load_run_records(self.output_path)
        done: dict[tuple[str, int], dict[str, Any]] = {}
        for rec in existing:
            item_id = rec.get("itemId")
            if item_id is None:
                continue
            if rec.get("status") == 200 and isinstance(rec.get("response"), dict):
                done[(str(item_id), int(rec.get("step", 1) or 1))] = rec

        self._written = 0
        self._skipped = 0
        self._errors = 0
        concurrency = max(1, int(self.cfg.get("concurrency", 1) or 1))
        q: "queue.Queue[dict[str, Any]]" = queue.Queue()
        for item in items:
            q.put(item)

        def worker() -> None:
            ws = _WorkerState(self.pace_seconds)
            while True:
                try:
                    item = q.get_nowait()
                except queue.Empty:
                    return
                try:
                    self._run_chain(item, done, ws)
                except Exception as exc:  # keep other items going
                    self.log(f"[ERROR {item.get('id')}] {type(exc).__name__}: {exc}")
                    with self.write_lock:
                        self._errors += 1
                finally:
                    q.task_done()

        if concurrency == 1:
            worker()
        else:
            threads = [threading.Thread(target=worker, daemon=True) for _ in range(concurrency)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

        all_records = load_run_records(self.output_path)
        status_counts: dict[str, int] = {}
        for rec in all_records:
            key = str(rec.get("status"))
            status_counts[key] = status_counts.get(key, 0) + 1
        summary = RunSummary(
            items=len(items),
            requests_written=self._written,
            skipped_existing=self._skipped,
            errors=self._errors,
            records_total=len(all_records),
            status_counts=status_counts,
            output=str(self.output_path),
        )
        return summary


def run_evalset(
    cfg: dict[str, Any],
    evalset: dict[str, Any],
    adapter: Adapter,
    output_path: str | Path,
    restart: bool = False,
    only: list[str] | None = None,
    exclude: list[str] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], str] = _utc_now_iso,
    log: Callable[[str], None] | None = None,
) -> RunSummary:
    items = [it for it in evalset.get("items", []) if isinstance(it, dict)]
    if only:
        only_set = set(only)
        items = [it for it in items if it.get("id") in only_set]
    if exclude:
        excl_set = set(exclude)
        items = [it for it in items if it.get("id") not in excl_set]
    runner = Runner(cfg, adapter, output_path, sleep=sleep, clock=clock, now=now, log=log)
    return runner.run(items, restart=restart)
