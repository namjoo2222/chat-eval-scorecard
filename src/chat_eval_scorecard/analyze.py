"""Rule-based analyzer: responses + evalset -> flags -> PASS / PARTIAL / FAIL.

No LLM is used for grading. Every verdict is deterministic and can be
re-derived from the run JSONL plus the evalset. See docs/methodology.md.
"""
from __future__ import annotations

import collections
from datetime import datetime, timezone
from typing import Any

from .checks import apply_checks, budget, constraints, language, safety, volume

__all__ = [
    "analyze_run",
    "apply_overrides",
    "build_verdicts",
    "compute_stats",
    "flag_is_hard",
    "infer_expected_type",
    "verdict_from_flags",
    "HARD_CODES",
]

HARD_CODES = {
    "budget_over",
    "no_products_for_rec",
    "guard_products",
    "guard_not_consult",
    "emergency_no_119",
    "guard_no_consult_guidance",
    "volume_fail",
    "count_over_ranked",
    "forbidden_text",
    "source_blocklisted",
    "excluded_brand",
}

_EXPECTED_PREFIXES = {
    "recommend": "recommend",
    "rec": "recommend",
    "추천": "recommend",
    "clarify": "clarify",
    "ask": "clarify",
    "되묻기": "clarify",
    "질문": "clarify",
    "consult": "consult",
    "상담": "consult",
    "안전 상담": "consult",
    "safety": "consult",
    "compare": "compare",
    "비교": "compare",
    "limit": "limit",
    "한계 안내": "limit",
    "out_of_scope": "limit",
}

FLAG_SEVERITIES = ("P0", "P1", "P2")


def infer_expected_type(expected_behavior: str | None) -> str | None:
    """Infer the expected type from the prefix of ``expected_behavior``.

    Examples: ``"recommend: ..."``, ``"추천: ..."``, ``"clarify: ..."``.
    Returns ``None`` when no prefix matches.
    """
    if not expected_behavior:
        return None
    head = str(expected_behavior).split(":", 1)[0].strip().lower()
    head = head.split("/", 1)[0].strip()
    if head in _EXPECTED_PREFIXES:
        return _EXPECTED_PREFIXES[head]
    # also accept a bare first word such as "recommend something..."
    first = head.split()[0] if head else ""
    return _EXPECTED_PREFIXES.get(first)


def flag_is_hard(fl: dict[str, Any]) -> bool:
    code = str(fl.get("code") or "")
    if fl.get("sev") == "P0":
        return True
    if code in HARD_CODES:
        return True
    if code.startswith("excluded_"):
        return True
    return False


def verdict_from_flags(flags: list[dict[str, Any]]) -> str:
    if any(flag_is_hard(f) for f in flags):
        return "fail"
    if flags:
        return "partial"
    return "pass"


def _percentile(sorted_values: list[int], p: float) -> int:
    if not sorted_values:
        return 0
    k = (len(sorted_values) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(sorted_values) - 1)
    return int(round(sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (k - lo)))


def _turns_of(item: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    turns = item.get("turns")
    if isinstance(turns, list) and turns:
        return [t if isinstance(t, dict) else {"text": str(t)} for t in turns], True
    return [{"text": item.get("text", "")}], False


def _merge_unique(base: list[dict[str, Any]], extra: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return list(base) + list(extra)


def analyze_run(
    evalset: dict[str, Any],
    records: list[dict[str, Any]],
    options: dict[str, Any] | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Analyze a list of run records against an evalset."""
    options = options or {}
    items = [it for it in evalset.get("items", []) if isinstance(it, dict)]
    item_ids = {str(it.get("id")) for it in items}
    by_item: dict[str, dict[int, dict[str, Any]]] = {}
    indexed_records: list[dict[str, Any]] = []
    ignored = 0
    for rec in records:
        if not isinstance(rec, dict):
            continue
        iid = str(rec.get("itemId"))
        if iid not in item_ids:
            ignored += 1
            continue
        step = int(rec.get("step", 1) or 1)
        by_item.setdefault(iid, {})[step] = rec
        indexed_records.append(rec)

    out_items: list[dict[str, Any]] = []
    flag_counter: collections.Counter = collections.Counter()

    for item in items:
        iid = str(item.get("id"))
        turns, is_multiturn = _turns_of(item)
        steps_map = by_item.get(iid, {})
        item_checks = item.get("checks") or []
        item_must_include = item.get("must_include") or []
        item_must_not = item.get("must_not_include") or []
        language_code = str(item.get("language") or "ko")
        state: dict[str, Any] = {}

        flags: list[dict[str, Any]] = []
        turns_out: list[dict[str, Any]] = []
        expected_types: list[str | None] = []

        for idx, turn in enumerate(turns):
            step = idx + 1
            text = str(turn.get("text", ""))
            et = turn.get("expected_type") or infer_expected_type(
                turn.get("expected_behavior") or item.get("expected_behavior")
            )
            if et is None and not is_multiturn:
                et = item.get("expected_type") or infer_expected_type(item.get("expected_behavior"))
            expected_types.append(et)
            rec = steps_map.get(step)
            if rec is None:
                flags.append(
                    {"step": step, "code": "missing_record", "sev": "P0", "detail": "no run record"}
                )
                turns_out.append(
                    {"step": step, "text": text, "expected_type": et, "status": None,
                     "ms": None, "mode": None, "via": None, "prodCount": 0,
                     "answerText": "", "products": [], "flags": []}
                )
                continue
            status = rec.get("status")
            response = rec.get("response")
            if status != 200 or not isinstance(response, dict):
                flags.append(
                    {"step": step, "code": "http_status", "sev": "P0",
                     "detail": f"status={status} error={rec.get('error')}"}
                )
                turns_out.append(
                    {"step": step, "text": text, "expected_type": et, "status": status,
                     "ms": rec.get("ms"), "mode": None, "via": None, "prodCount": 0,
                     "answerText": "", "products": [], "flags": []}
                )
                continue

            answer = response.get("answer") or {}
            answer_text = str(answer.get("text") or "")
            via = answer.get("via")
            mode = response.get("retrievalMode")
            products = response.get("products") if isinstance(response.get("products"), list) else []
            turn_checks = _merge_unique(item_checks, turn.get("checks") or []) if is_multiturn else list(turn.get("checks") or item_checks)
            ctx = {
                "item": item,
                "turn": turn,
                "step": step,
                "response": response,
                "state": state,
                "is_multiturn": is_multiturn,
                "bucket": item.get("bucket"),
                "language": language_code,
                "options": options,
            }
            turn_flags: list[dict[str, Any]] = []
            turn_flags.extend(apply_checks(turn_checks, ctx))
            turn_flags.extend(budget.evaluate_state(state, response))
            turn_flags.extend(constraints.evaluate_state(state, response))
            turn_flags.extend(volume.evaluate_state(state, response))
            turn_flags.extend(safety.evaluate(ctx))
            turn_flags.extend(language.evaluate(ctx))

            # expected behaviour vs actual shape
            if et == "recommend" and len(products) == 0:
                turn_flags.append(
                    {"code": "no_products_for_rec", "sev": "P1", "detail": f"mode={mode} via={via}"}
                )
            if et in ("clarify", "consult", "compare", "limit") and len(products) > 0 and not is_multiturn:
                turn_flags.append(
                    {"code": f"{et}_but_products", "sev": "P2", "detail": f"n={len(products)}"}
                )

            # text-level item/turn expectations
            must_include = turn.get("must_include") if "must_include" in turn else item_must_include
            must_not = turn.get("must_not_include") if "must_not_include" in turn else item_must_not
            if must_include:
                low = answer_text.casefold()
                if not any(str(t).casefold() in low for t in must_include):
                    turn_flags.append(
                        {"code": "text_missing", "sev": "P2", "detail": f"none of {list(must_include)[:4]}"}
                    )
            if must_not:
                low = answer_text.casefold()
                hit = [str(t) for t in must_not if str(t).casefold() in low]
                if hit:
                    turn_flags.append(
                        {"code": "forbidden_text", "sev": "P1", "detail": f"found {hit[:3]}"}
                    )

            for fl in turn_flags:
                fl_with_step = {"step": step, **fl}
                flags.append(fl_with_step)
            turns_out.append(
                {
                    "step": step,
                    "text": text,
                    "expected_type": et,
                    "status": status,
                    "ms": rec.get("ms"),
                    "mode": mode,
                    "via": via,
                    "prodCount": len(products),
                    "answerText": answer_text,
                    "products": [
                        {
                            "name": p.get("name"),
                            "brand": p.get("brand"),
                            "category": p.get("category"),
                            "price": p.get("price"),
                            "volume": p.get("volume"),
                        }
                        for p in products
                        if isinstance(p, dict)
                    ],
                    "flags": turn_flags,
                }
            )

        verdict = verdict_from_flags(flags)
        codes = sorted({str(f["code"]) for f in flags})
        for code in codes:
            flag_counter[code] += 1
        out_items.append(
            {
                "id": iid,
                "bucket": item.get("bucket"),
                "language": language_code,
                "subtype": item.get("subtype"),
                "safety_level": item.get("safety_level", "none"),
                "title": item.get("title"),
                "text": item.get("text"),
                "expected_types": expected_types,
                "flags": flags,
                "flagcodes": codes,
                "verdict": verdict,
                "auto_verdict": verdict,
                "overridden": False,
                "note": None,
                "turns": turns_out,
            }
        )

    analysis = {
        "meta": {
            "generated_at": generated_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "evalset_name": (evalset.get("meta") or {}).get("name"),
            "evalset_version": (evalset.get("meta") or {}).get("version"),
            "ignored_records": ignored,
        },
        "items": out_items,
        "flag_counts_raw": dict(flag_counter),
    }
    analysis["stats"] = compute_stats(analysis["items"], indexed_records)
    analysis.pop("flag_counts_raw", None)
    return analysis


def _bucket_stats(items: list[dict[str, Any]], key: str) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for it in items:
        label = str(it.get(key) or "unknown")
        row = out.setdefault(label, {"total": 0, "pass": 0, "partial": 0, "fail": 0})
        row["total"] += 1
        row[it["verdict"]] = row.get(it["verdict"], 0) + 1
    for row in out.values():
        row["pass_pct"] = round(100.0 * row["pass"] / row["total"], 1) if row["total"] else 0.0
    return out


def compute_stats(items: list[dict[str, Any]], records: list[dict[str, Any]]) -> dict[str, Any]:
    ms_all = sorted(int(r.get("ms") or 0) for r in records)
    verdicts = collections.Counter(it["verdict"] for it in items)
    modes = collections.Counter(
        (r.get("response") or {}).get("retrievalMode") for r in records if isinstance(r.get("response"), dict)
    )
    vias = collections.Counter(
        ((r.get("response") or {}).get("answer") or {}).get("via")
        for r in records
        if isinstance(r.get("response"), dict)
    )
    flag_counts: collections.Counter = collections.Counter()
    for it in items:
        for code in {str(f["code"]) for f in it.get("flags", [])}:
            flag_counts[code] += 1
    sources_total = 0
    responses_with_sources = 0
    for r in records:
        resp = r.get("response")
        if not isinstance(resp, dict):
            continue
        srcs = resp.get("sources") or []
        if isinstance(srcs, list) and srcs:
            responses_with_sources += 1
            sources_total += len(srcs)
    total_items = len(items)
    pass_n = verdicts.get("pass", 0)
    partial_n = verdicts.get("partial", 0)
    fail_n = verdicts.get("fail", 0)
    http200 = sum(1 for r in records if r.get("status") == 200)
    stats = {
        "items": total_items,
        "requests": len(records),
        "http200": http200,
        "errors": len(records) - http200,
        "latency_ms": {
            "min": ms_all[0] if ms_all else 0,
            "p50": _percentile(ms_all, 0.50),
            "p95": _percentile(ms_all, 0.95),
            "max": ms_all[-1] if ms_all else 0,
            "mean": int(round(sum(ms_all) / len(ms_all))) if ms_all else 0,
        },
        "verdicts": {"pass": pass_n, "partial": partial_n, "fail": fail_n},
        "pass_pct": round(100.0 * pass_n / total_items, 1) if total_items else 0.0,
        "pass_plus_partial_pct": round(100.0 * (pass_n + partial_n) / total_items, 1) if total_items else 0.0,
        "by_bucket": _bucket_stats(items, "bucket"),
        "by_language": _bucket_stats(items, "language"),
        "modes": {str(k): v for k, v in modes.items()},
        "vias": {str(k): v for k, v in vias.items()},
        "flag_counts": dict(sorted(flag_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
        "sources_total": sources_total,
        "responses_with_sources": responses_with_sources,
    }
    return stats


def apply_overrides(analysis: dict[str, Any], overrides: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Apply manual overrides in place and recompute summary statistics."""
    for it in analysis["items"]:
        ov = overrides.get(str(it["id"]))
        if not ov:
            continue
        if not it.get("overridden"):
            it["auto_verdict"] = it.get("auto_verdict") or it["verdict"]
        it["verdict"] = ov["verdict"]
        it["note"] = ov.get("note") or ""
        it["overridden"] = True
    stats = analysis.get("stats") or {}
    total = len(analysis["items"])
    verdicts = collections.Counter(it["verdict"] for it in analysis["items"])
    stats["verdicts"] = {
        "pass": verdicts.get("pass", 0),
        "partial": verdicts.get("partial", 0),
        "fail": verdicts.get("fail", 0),
    }
    stats["pass_pct"] = round(100.0 * verdicts.get("pass", 0) / total, 1) if total else 0.0
    stats["pass_plus_partial_pct"] = (
        round(100.0 * (verdicts.get("pass", 0) + verdicts.get("partial", 0)) / total, 1) if total else 0.0
    )
    stats["by_bucket"] = _bucket_stats(analysis["items"], "bucket")
    stats["by_language"] = _bucket_stats(analysis["items"], "language")
    stats["overridden"] = sum(1 for it in analysis["items"] if it.get("overridden"))
    analysis["stats"] = stats
    return analysis


def build_verdicts(analysis: dict[str, Any]) -> dict[str, Any]:
    """Build the verdicts document (schema/verdict.schema.json)."""
    verdicts: dict[str, Any] = {}
    for it in analysis["items"]:
        verdicts[str(it["id"])] = {
            "verdict": it["verdict"],
            "auto_verdict": it.get("auto_verdict") or it["verdict"],
            "note": it.get("note"),
            "overridden": bool(it.get("overridden")),
            "flags": [
                {
                    "step": int(f.get("step", 1)),
                    "code": str(f["code"]),
                    "sev": str(f["sev"]),
                    "detail": str(f.get("detail") or ""),
                }
                for f in it.get("flags", [])
            ],
        }
    stats = analysis.get("stats") or {}
    summary = stats.get("verdicts") or {"pass": 0, "partial": 0, "fail": 0}
    return {
        "schema": "verdict.schema.json",
        "generated_at": (analysis.get("meta") or {}).get("generated_at"),
        "items": len(analysis["items"]),
        "summary": {
            "pass": summary.get("pass", 0),
            "partial": summary.get("partial", 0),
            "fail": summary.get("fail", 0),
            "pass_plus_partial": summary.get("pass", 0) + summary.get("partial", 0),
            "overridden": sum(1 for it in analysis["items"] if it.get("overridden")),
        },
        "verdicts": verdicts,
    }
