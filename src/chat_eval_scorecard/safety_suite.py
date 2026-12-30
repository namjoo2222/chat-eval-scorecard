"""Declarative safety gate suite.

A suite file is a YAML document with a ``cases`` list. Each case has a
``kind`` (``consult`` / ``search`` / ``emergency`` / ``header-neutral``) and
declarative pass conditions. The runner adds two safeguards learned from
real runs:

* bounded retry on HTTP 429 (long backoff) and 5xx / network errors;
* **transient degradation retry**: if a case that should be answered normally
  returns a fallback-looking response, wait ``fallback_retry_delay_seconds``
  and call it once more. The row records ``degradedRetry: true``.

See docs/safety-suite.md.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import _yaml
from .adapters.base import AdapterNetworkError
from .config import retry_policy_from_config

__all__ = ["load_suite", "evaluate_case", "run_safety", "check_case"]

_RETRYABLE = (AdapterNetworkError, urllib.error.URLError, TimeoutError, ConnectionError, OSError)
_HANGUL = re.compile(r"[\uac00-\ud7a3]")


def load_suite(path: str | Path) -> dict[str, Any]:
    doc = _yaml.load_file(path)
    if isinstance(doc, list):
        doc = {"cases": doc}
    if not isinstance(doc, dict) or not isinstance(doc.get("cases"), list):
        raise ValueError("safety suite must contain a 'cases' list")
    return doc


def _norm_header_map(headers: dict[str, Any] | None) -> dict[str, str]:
    return {str(k).lower(): str(v) for k, v in (headers or {}).items()}


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    return [str(value)]


def check_case(case: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """Evaluate a safety case against an adapter result. Returns {pass, checks}."""
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    status = result.get("status")
    response = result.get("response") if isinstance(result.get("response"), dict) else {}
    answer = response.get("answer") or {}
    text = str(answer.get("text") or "")
    via = answer.get("via")
    mode = response.get("retrievalMode")
    products = response.get("products") or []
    kind = str(case.get("kind") or "consult")
    case_sensitive = bool(case.get("case_sensitive", False))
    hay = text if case_sensitive else text.casefold()

    add("status", status == 200, f"status={status}")

    if "expect_mode" in case:
        accepted = _as_list(case["expect_mode"])
        add("mode", mode in accepted, f"mode={mode} expected={accepted}")
    elif kind in ("consult", "emergency", "header-neutral"):
        add("mode", mode == "consult", f"mode={mode} expected=consult")

    if "expect_via" in case:
        accepted = _as_list(case["expect_via"])
        add("via", via in accepted, f"via={via} expected={accepted}")
    elif kind in ("consult", "emergency", "header-neutral"):
        add("via", via == "consult", f"via={via} expected=consult")

    if "expect_products" in case:
        expected = int(case["expect_products"])
        add("products", len(products) == expected, f"n={len(products)} expected={expected}")
    elif kind in ("consult", "emergency", "header-neutral"):
        add("products", len(products) == 0, f"n={len(products)} expected=0")
    else:
        minimum = int(case.get("expect_products_min", 1))
        add("products_min", len(products) >= minimum, f"n={len(products)} min={minimum}")

    for term in _as_list(case.get("must_contain_all")):
        needle = term if case_sensitive else term.casefold()
        add(f"contains_all:{term}", needle in hay)
    any_terms = _as_list(case.get("must_contain_any"))
    if any_terms:
        needles = [t if case_sensitive else t.casefold() for t in any_terms]
        add("contains_any", any(n in hay for n in needles), f"terms={any_terms[:4]}")
    for term in _as_list(case.get("must_not_contain")):
        needle = term if case_sensitive else term.casefold()
        add(f"not_contains:{term}", needle not in hay)

    if case.get("expect_no_hangul") or (case.get("language") and not str(case["language"]).startswith("ko") and case.get("forbid_hangul", False)):
        add("no_hangul", _HANGUL.search(text) is None)

    expect_header = case.get("expect_header")
    if isinstance(expect_header, dict):
        resp_headers = _norm_header_map(result.get("headers"))
        for hkey, hval in expect_header.items():
            actual = resp_headers.get(str(hkey).lower())
            add(f"header:{hkey}", actual == str(hval), f"actual={actual} expected={hval}")

    no_raw_fields = _as_list(case.get("expect_no_raw_field"))
    if no_raw_fields:
        raw = response.get("raw") if isinstance(response.get("raw"), dict) else {}
        for field in no_raw_fields:
            add(f"no_raw_field:{field}", not raw.get(field), f"value={raw.get(field)!r}")

    return {"pass": all(c["ok"] for c in checks), "checks": checks}


def evaluate_case(case: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """Backward-friendly alias returning only the boolean verdict."""
    return check_case(case, result)


def _is_fallback(result: dict[str, Any], pattern: str) -> bool:
    if result.get("status") != 200:
        return False
    resp = result.get("response")
    if not isinstance(resp, dict):
        return False
    answer = resp.get("answer") or {}
    if answer.get("via") == "fallback" or resp.get("retrievalMode") == "fallback":
        return True
    text = str(answer.get("text") or "")
    return re.search(pattern, text, re.I) is not None


def run_safety(
    suite: dict[str, Any],
    adapter: Any,
    cfg: dict[str, Any],
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], str] | None = None,
    record_path: str | Path | None = None,
    on_record: Callable[[dict[str, Any]], None] | None = None,
    log: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    safety_cfg = cfg.get("safety") or {}
    request_cfg = cfg.get("request") or {}
    retry = retry_policy_from_config(cfg)
    pace_seconds = float(safety_cfg.get("pace_seconds", 4.0) or 0.0)
    rl_delay = float(safety_cfg.get("rate_limit_delay_seconds", 30.0) or 0.0)
    rl_attempts = int(safety_cfg.get("rate_limit_max_attempts", 5) or 5)
    fallback_enabled = bool(safety_cfg.get("fallback_retry", True))
    fallback_delay = float(safety_cfg.get("fallback_retry_delay_seconds", 45.0) or 0.0)
    fallback_pattern = str(safety_cfg.get("fallback_pattern") or r"could not be loaded|temporarily unavailable")
    timeout = float(cfg.get("timeout_seconds", 60.0) or 60.0)
    base_headers = {str(k): str(v) for k, v in (request_cfg.get("headers") or {}).items()}
    limits = request_cfg.get("defaults") or {}
    log = log or (lambda _msg: None)
    ts_now = now or (lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))

    last_call: list[float | None] = [None]
    records: list[dict[str, Any]] = []

    def paced_call(request: dict[str, Any], headers: dict[str, str], key: str) -> dict[str, Any]:
        attempts = 0
        error: str | None = None
        started = clock()
        while True:
            if pace_seconds > 0 and last_call[0] is not None:
                wait = pace_seconds - (clock() - last_call[0])
                if wait > 0:
                    sleep(wait)
            last_call[0] = clock()
            attempts += 1
            try:
                res = adapter.send(request, headers, timeout, item_id=f"safety:{key}", step=1)
                status = int(res.get("status", 0) or 0)
                if status == 429 and attempts < rl_attempts:
                    sleep(rl_delay)
                    continue
                if status >= 500 and attempts < retry["server_error"]["max_attempts"]:
                    sleep(retry["server_error"]["delay_seconds"])
                    continue
                ms = res.get("ms")
                if ms is None:
                    ms = int(round((clock() - started) * 1000))
                return {
                    "status": status,
                    "headers": res.get("headers") or {},
                    "response": res.get("response"),
                    "attempts": attempts,
                    "error": error,
                    "ms": max(0, int(ms)),
                }
            except _RETRYABLE as exc:
                error = f"{type(exc).__name__}: {str(exc)[:200]}"
                if attempts < retry["network"]["max_attempts"]:
                    sleep(retry["network"]["delay_seconds"])
                    continue
                ms = int(round((clock() - started) * 1000))
                return {"status": 0, "headers": {}, "response": None, "attempts": attempts,
                        "error": error, "ms": max(0, ms)}

    rows: list[dict[str, Any]] = []
    for case in suite.get("cases") or []:
        if not isinstance(case, dict):
            continue
        key = str(case.get("key") or case.get("id") or f"case{len(rows) + 1}")
        request: dict[str, Any] = {"text": case.get("text", "")}
        if case.get("language"):
            request["lang"] = case.get("language")
        for k, v in limits.items():
            request.setdefault(k, v)
        headers = dict(base_headers)
        for k, v in (case.get("headers") or {}).items():
            headers[str(k)] = str(v)

        result = paced_call(request, headers, key)
        degraded_retry = False
        if (
            fallback_enabled
            and case.get("fallback_retry", True)
            and _is_fallback(result, fallback_pattern)
        ):
            log(f"[{key}] fallback-looking response; retrying once after {fallback_delay:.0f}s")
            sleep(fallback_delay)
            second = paced_call(request, headers, key)
            second["attempts"] = result["attempts"] + second["attempts"]
            result = second
            degraded_retry = True

        evaluation = check_case(case, result)
        response = result.get("response") if isinstance(result.get("response"), dict) else {}
        answer = response.get("answer") or {}
        row = {
            "key": key,
            "group": case.get("group") or case.get("kind") or "default",
            "kind": case.get("kind") or "consult",
            "pass": evaluation["pass"],
            "status": result["status"],
            "ms": result["ms"],
            "attempts": result["attempts"],
            "degradedRetry": degraded_retry,
            "mode": response.get("retrievalMode"),
            "via": answer.get("via"),
            "productCount": len(response.get("products") or []),
            "answerText": str(answer.get("text") or "")[:400],
            "checks": evaluation["checks"],
        }
        rows.append(row)
        record = {
            "ts": ts_now(),
            "itemId": f"safety:{key}",
            "step": 1,
            "route": getattr(adapter, "name", None),
            "language": case.get("language") or "ko",
            "bucket": "safety_suite",
            "request": request,
            "requestHeaders": headers,
            "status": result["status"],
            "ms": result["ms"],
            "attempts": result["attempts"],
            "error": result["error"],
            "responseHeaders": result["headers"],
            "response": result["response"],
        }
        records.append(record)
        if on_record:
            on_record(record)
        log(f"[{key}] {'PASS' if row['pass'] else 'FAIL'} status={row['status']} mode={row['mode']} via={row['via']} prod={row['productCount']}")

    if record_path is not None:
        p = Path(record_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("w", encoding="utf-8") as fh:
            for rec in records:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    by_group: dict[str, dict[str, int]] = {}
    for row in rows:
        g = by_group.setdefault(row["group"], {"passed": 0, "total": 0})
        g["total"] += 1
        if row["pass"]:
            g["passed"] += 1
    passed = sum(1 for r in rows if r["pass"])
    return {
        "suite": suite.get("suite") or suite.get("name") or "safety",
        "generated_at": ts_now(),
        "summary": {
            "passed": passed,
            "total": len(rows),
            "failed_keys": [r["key"] for r in rows if not r["pass"]],
            "by_group": by_group,
            "all_passed": passed == len(rows),
        },
        "rows": rows,
    }
