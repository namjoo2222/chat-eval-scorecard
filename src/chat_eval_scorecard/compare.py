"""Stage comparison: three (or more) runs of the same evalset -> scorecard.

Produces a machine-readable result (``--format json``) and a markdown report
(``--format md``) with:

1. summary table (items, requests, HTTP 200, latency, sources, verdicts,
   regressions)
2. per-bucket and per-language tables
3. transitions between consecutive stages and regression detection
4. hygiene gate table across stages
5. remaining non-pass patterns in the final stage
6. CI gate results (``--max-regressions``, ``--max-fail``, ``--hygiene-zero``)
"""
from __future__ import annotations

import collections
from datetime import datetime, timezone
from typing import Any

from .analyze import analyze_run, flag_is_hard

__all__ = [
    "build_stage",
    "compare_stages",
    "render_markdown",
    "stage_names",
]

VERDICTS = ("pass", "partial", "fail")


def stage_names(count: int) -> list[str]:
    names = []
    for i in range(count):
        if i < 26:
            names.append(f"Stage {chr(ord('A') + i)}")
        else:
            names.append(f"Stage {i + 1}")
    return names


def _pct(sorted_values: list[int], p: float) -> int:
    if not sorted_values:
        return 0
    k = (len(sorted_values) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(sorted_values) - 1)
    return int(round(sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (k - lo)))


def _verdict_map_from_doc(doc: dict[str, Any] | None) -> dict[str, str] | None:
    if not isinstance(doc, dict):
        return None
    body = doc.get("verdicts") if isinstance(doc.get("verdicts"), dict) else None
    if body is None:
        return None
    out: dict[str, str] = {}
    for iid, val in body.items():
        if isinstance(val, dict) and val.get("verdict") in VERDICTS:
            out[str(iid)] = val["verdict"]
    return out


def _hygiene_counts(hygiene: dict[str, Any] | None) -> dict[str, int] | None:
    if not isinstance(hygiene, dict):
        return None
    if isinstance(hygiene.get("summary"), dict) and isinstance(hygiene["summary"].get("rule_counts"), dict):
        return {str(k): int(v) for k, v in hygiene["summary"]["rule_counts"].items()}
    if isinstance(hygiene.get("rule_counts"), dict):
        return {str(k): int(v) for k, v in hygiene["rule_counts"].items()}
    if isinstance(hygiene.get("rules"), list):
        return {str(r["id"]): int(r.get("count", 0)) for r in hygiene["rules"] if isinstance(r, dict) and "id" in r}
    return None


def build_stage(
    name: str,
    records: list[dict[str, Any]],
    evalset: dict[str, Any] | None = None,
    analysis: dict[str, Any] | None = None,
    verdicts_doc: dict[str, Any] | None = None,
    hygiene: dict[str, Any] | None = None,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble the per-stage statistics used by :func:`compare_stages`."""
    if analysis is None and evalset is not None:
        analysis = analyze_run(evalset, records, options=options)
    verdicts: dict[str, str] = {}
    primary_codes: dict[str, str] = {}
    item_meta: dict[str, dict[str, str]] = {}
    if analysis is not None:
        for it in analysis.get("items", []):
            verdicts[str(it["id"])] = it["verdict"]
            item_meta[str(it["id"])] = {
                "bucket": str(it.get("bucket") or "unknown"),
                "language": str(it.get("language") or "unknown"),
            }
            hard = [f for f in it.get("flags", []) if flag_is_hard(f)]
            if hard:
                primary_codes[str(it["id"])] = str(hard[0]["code"])
            elif it.get("flags"):
                primary_codes[str(it["id"])] = str(it["flags"][0]["code"])
            else:
                primary_codes[str(it["id"])] = "manual"
    doc_verdicts = _verdict_map_from_doc(verdicts_doc)
    if doc_verdicts is not None:
        verdicts.update(doc_verdicts)

    ms_all = sorted(int(r.get("ms") or 0) for r in records)
    verdict_counts = collections.Counter(verdicts.values())
    sources_total = 0
    responses_with_sources = 0
    for rec in records:
        resp = rec.get("response")
        if not isinstance(resp, dict):
            continue
        srcs = resp.get("sources") or []
        if isinstance(srcs, list) and srcs:
            responses_with_sources += 1
            sources_total += len(srcs)

    by_bucket: dict[str, dict[str, Any]] = {}
    by_language: dict[str, dict[str, Any]] = {}
    for iid, v in verdicts.items():
        meta = item_meta.get(iid) or {"bucket": "unknown", "language": "unknown"}
        for target, key in ((by_bucket, meta["bucket"]), (by_language, meta["language"])):
            row = target.setdefault(key, {"total": 0, "pass": 0, "partial": 0, "fail": 0})
            row["total"] += 1
            row[v] = row.get(v, 0) + 1
    for table in (by_bucket, by_language):
        for row in table.values():
            row["pass_pct"] = round(100.0 * row["pass"] / row["total"], 1) if row["total"] else 0.0

    total_items = len(verdicts) if verdicts else (len(analysis["items"]) if analysis else 0)
    pass_n = verdict_counts.get("pass", 0)
    partial_n = verdict_counts.get("partial", 0)
    fail_n = verdict_counts.get("fail", 0)
    h_counts = _hygiene_counts(hygiene)
    stats = {
        "items": total_items,
        "requests": len(records),
        "http200": sum(1 for r in records if r.get("status") == 200),
        "errors": sum(1 for r in records if r.get("status") != 200),
        "transient_failures": h_counts.get("transient_failures") if h_counts is not None else None,
        "latency_ms": {
            "min": ms_all[0] if ms_all else 0,
            "p50": _pct(ms_all, 0.50),
            "p95": _pct(ms_all, 0.95),
            "max": ms_all[-1] if ms_all else 0,
            "mean": int(round(sum(ms_all) / len(ms_all))) if ms_all else 0,
        },
        "sources_total": sources_total,
        "responses_with_sources": responses_with_sources,
        "verdicts": {"pass": pass_n, "partial": partial_n, "fail": fail_n},
        "pass_pct": round(100.0 * pass_n / total_items, 1) if total_items else 0.0,
        "pass_plus_partial_pct": round(100.0 * (pass_n + partial_n) / total_items, 1) if total_items else 0.0,
        "by_bucket": by_bucket,
        "by_language": by_language,
        "hygiene_counts": h_counts,
    }
    return {
        "name": name,
        "stats": stats,
        "verdicts": verdicts,
        "item_meta": item_meta,
        "primary_codes": primary_codes,
        "hygiene": h_counts,
        "hygiene_counts": h_counts,
    }


def compare_stages(
    stages: list[dict[str, Any]],
    max_regressions: int | None = None,
    max_fail: int | None = None,
    hygiene_zero: bool = False,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Compare consecutive stages, detect regressions and evaluate CI gates."""
    if not stages:
        raise ValueError("at least one stage is required")
    transitions: list[dict[str, Any]] = []
    regressions: list[dict[str, Any]] = []
    for i in range(1, len(stages)):
        prev, cur = stages[i - 1], stages[i]
        counts: collections.Counter = collections.Counter()
        changes: list[dict[str, str]] = []
        for iid in prev["verdicts"]:
            if iid not in cur["verdicts"]:
                continue
            a, b = prev["verdicts"][iid], cur["verdicts"][iid]
            counts[f"{a.upper()}→{b.upper()}"] += 1
            if a != b:
                changes.append({"id": iid, "from": a, "to": b})
            if a == "pass" and b != "pass":
                regressions.append({"id": iid, "from": a, "to": b, "from_stage": prev["name"], "to_stage": cur["name"]})
        transitions.append(
            {
                "from": prev["name"],
                "to": cur["name"],
                "counts": dict(counts),
                "changes": changes,
                "changed": len(changes),
                "regressions": [
                    {"id": r["id"], "from": r["from"], "to": r["to"]}
                    for r in regressions
                    if r["from_stage"] == prev["name"] and r["to_stage"] == cur["name"]
                ],
            }
        )

    final = stages[-1]
    remaining = []
    by_code: dict[str, list[str]] = {}
    for iid, v in final["verdicts"].items():
        if v == "pass":
            continue
        code = final["primary_codes"].get(iid, "manual")
        by_code.setdefault(code, []).append(iid)
    for code, ids in sorted(by_code.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        remaining.append({"code": code, "count": len(ids), "ids": sorted(ids)})

    gates: list[dict[str, Any]] = []
    if max_regressions is not None:
        gates.append(
            {
                "name": "max_regressions",
                "ok": len(regressions) <= int(max_regressions),
                "value": len(regressions),
                "limit": int(max_regressions),
            }
        )
    if max_fail is not None:
        fail_n = final["stats"]["verdicts"]["fail"]
        gates.append({"name": "max_fail", "ok": fail_n <= int(max_fail), "value": fail_n, "limit": int(max_fail)})
    if hygiene_zero:
        # The gate applies to the final stage: every hygiene rule must be zero there.
        final_hygiene = final.get("hygiene_counts")
        if final_hygiene is None:
            gates.append(
                {
                    "name": "hygiene_zero",
                    "ok": False,
                    "value": 0,
                    "limit": 0,
                    "detail": "missing hygiene data for the final stage",
                }
            )
        else:
            nonzero = {rid: count for rid, count in final_hygiene.items() if count != 0}
            gates.append(
                {
                    "name": "hygiene_zero",
                    "ok": not nonzero,
                    "value": sum(nonzero.values()),
                    "limit": 0,
                    "detail": "all zero" if not nonzero else nonzero,
                }
            )

    return {
        "generated_at": generated_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "stages": [
            {
                "name": s["name"],
                "stats": s["stats"],
                "hygiene_counts": s["hygiene_counts"],
                "verdicts": dict(s["verdicts"]),
            }
            for s in stages
        ],
        "transitions": transitions,
        "regressions": regressions,
        "remaining": remaining,
        "gates": gates,
        "gates_passed": all(g["ok"] for g in gates),
    }


def _fmt_int(n: int) -> str:
    return f"{int(n):,}"


def _join_row(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def _table(headers: list[str], rows: list[list[str]], align: list[str] | None = None) -> list[str]:
    align = align or (["---"] + ["---:"] * (len(headers) - 1))
    lines = [_join_row(headers), _join_row(align)]
    for row in rows:
        lines.append(_join_row(row))
    return lines


def _triplet(row: dict[str, Any]) -> str:
    return f"{row.get('pass', 0)}/{row.get('partial', 0)}/{row.get('fail', 0)}"


def render_markdown(result: dict[str, Any]) -> str:
    stages = result["stages"]
    names = [s["name"] for s in stages]
    lines: list[str] = []
    lines.append("# chat-eval-scorecard report")
    lines.append("")
    lines.append(f"Generated: {result.get('generated_at')}")
    lines.append("")
    lines.append(f"Stages: {' → '.join(names)}")
    lines.append("")

    # 1. summary
    lines.append("## 1. Summary")
    lines.append("")

    def row(label: str, values: list[str]) -> list[str]:
        return [label] + values

    rows: list[list[str]] = []
    rows.append(row("items / requests", [f"{s['stats']['items']} / {s['stats']['requests']}" for s in stages]))
    rows.append(row("HTTP 200", [f"{s['stats']['http200']}/{s['stats']['requests']}" for s in stages]))
    rows.append(row("HTTP errors", [str(s["stats"]["errors"]) for s in stages]))
    rows.append(
        row(
            "transient failures",
            [
                (f"{s['stats']['transient_failures']}/{s['stats']['requests']}" if s["stats"]["transient_failures"] is not None else "—")
                for s in stages
            ],
        )
    )
    rows.append(
        row(
            "latency p50 / p95 / max (mean) ms",
            [
                f"{_fmt_int(s['stats']['latency_ms']['p50'])} / {_fmt_int(s['stats']['latency_ms']['p95'])} / "
                f"{_fmt_int(s['stats']['latency_ms']['max'])} ({_fmt_int(s['stats']['latency_ms']['mean'])})"
                for s in stages
            ],
        )
    )
    rows.append(
        row(
            "sources (responses with sources)",
            [f"{_fmt_int(s['stats']['sources_total'])} ({s['stats']['responses_with_sources']})" for s in stages],
        )
    )
    rows.append(
        row(
            "PASS",
            [f"{s['stats']['verdicts']['pass']} ({s['stats']['pass_pct']:.1f}%)" for s in stages],
        )
    )
    rows.append(
        row(
            "PARTIAL",
            [
                f"{s['stats']['verdicts']['partial']} ({round(100.0 * s['stats']['verdicts']['partial'] / s['stats']['items'], 1) if s['stats']['items'] else 0:.1f}%)"
                for s in stages
            ],
        )
    )
    rows.append(
        row(
            "FAIL",
            [
                f"{s['stats']['verdicts']['fail']} ({round(100.0 * s['stats']['verdicts']['fail'] / s['stats']['items'], 1) if s['stats']['items'] else 0:.1f}%)"
                for s in stages
            ],
        )
    )
    rows.append(row("PASS+PARTIAL", [f"{s['stats']['pass_plus_partial_pct']:.1f}%" for s in stages]))
    reg_by_stage = ["—"] + [
        str(sum(1 for r in result["regressions"] if r["to_stage"] == s["name"])) for s in stages[1:]
    ]
    rows.append(row("regressions (prev PASS → not PASS)", reg_by_stage))
    lines.extend(_table(["metric"] + names, rows))
    lines.append("")

    # 2. buckets
    lines.append("## 2. By bucket (PASS / PARTIAL / FAIL)")
    lines.append("")
    buckets: list[str] = []
    for s in stages:
        for b in s["stats"]["by_bucket"]:
            if b not in buckets:
                buckets.append(b)
    rows = []
    for b in buckets:
        cells = []
        for s in stages:
            st = s["stats"]["by_bucket"].get(b)
            cells.append(_triplet(st) if st else "—")
        final_row = stages[-1]["stats"]["by_bucket"].get(b)
        cells.append(f"{final_row['pass_pct']:.1f}%" if final_row else "—")
        rows.append([b] + cells)
    lines.extend(_table(["bucket"] + names + ["final pass rate"], rows))
    lines.append("")

    # 3. languages
    lines.append("## 3. By language (PASS / PARTIAL / FAIL)")
    lines.append("")
    languages: list[str] = []
    for s in stages:
        for lang in s["stats"]["by_language"]:
            if lang not in languages:
                languages.append(lang)
    rows = []
    for lang in languages:
        cells = []
        for s in stages:
            st = s["stats"]["by_language"].get(lang)
            cells.append(_triplet(st) if st else "—")
        final_row = stages[-1]["stats"]["by_language"].get(lang)
        cells.append(f"{final_row['pass_pct']:.1f}%" if final_row else "—")
        rows.append([lang] + cells)
    lines.extend(_table(["language"] + names + ["final pass rate"], rows))
    lines.append("")

    # 4. transitions
    lines.append("## 4. Transitions")
    lines.append("")
    if not result["transitions"]:
        lines.append("_Single stage - no transitions._")
        lines.append("")
    for tr in result["transitions"]:
        lines.append(f"### {tr['from']} → {tr['to']}")
        lines.append("")
        summary = " · ".join(f"{k} {v}" for k, v in sorted(tr["counts"].items()) if v)
        lines.append(f"Changed items: **{tr['changed']}** — {summary or 'no changes'}")
        lines.append("")
        if tr["changes"]:
            lines.extend(_table(["item", "from", "to"], [[c["id"], c["from"], c["to"]] for c in tr["changes"]]))
            lines.append("")
        if tr["regressions"]:
            lines.append(
                "**Regressions:** "
                + ", ".join(f"{r['id']} ({r['from']}→{r['to']})" for r in tr["regressions"])
            )
        else:
            lines.append("Regressions (prev PASS → not PASS): **0**")
        lines.append("")

    # 5. hygiene
    lines.append("## 5. Hygiene gates")
    lines.append("")
    rule_ids: list[str] = []
    for s in stages:
        for rid in (s.get("hygiene_counts") or {}):
            if rid not in rule_ids:
                rule_ids.append(rid)
    if rule_ids:
        rows = []
        for rid in rule_ids:
            cells = []
            for s in stages:
                counts = s.get("hygiene_counts")
                cells.append(str(counts.get(rid, 0)) if counts is not None else "—")
            rows.append([rid] + cells)
        lines.extend(_table(["rule"] + names, rows))
    else:
        lines.append("_No hygiene results attached._")
    lines.append("")

    # 6. remaining
    lines.append(f"## 6. Remaining non-pass items — {names[-1]}")
    lines.append("")
    if result["remaining"]:
        lines.extend(
            _table(
                ["pattern", "count", "items"],
                [[r["code"], str(r["count"]), ", ".join(r["ids"])] for r in result["remaining"]],
                align=["---", "---:", "---"],
            )
        )
    else:
        lines.append("All items passed.")
    lines.append("")

    # 7. gates
    lines.append("## 7. Gates")
    lines.append("")
    if result["gates"]:
        rows = []
        for g in result["gates"]:
            rows.append([g["name"], "PASS" if g["ok"] else "FAIL", str(g["value"]), str(g["limit"])])
        lines.extend(_table(["gate", "result", "value", "limit"], rows, align=["---", "---", "---:", "---:"]))
        lines.append("")
    else:
        lines.append("_No gates configured._")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
