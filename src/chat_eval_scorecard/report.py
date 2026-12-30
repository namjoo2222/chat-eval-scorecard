"""Single-stage markdown scorecard (``evalrun report``)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .compare import _fmt_int, _table, _triplet
from .analyze import flag_is_hard

__all__ = ["render_single_report"]


def render_single_report(
    name: str,
    records: list[dict[str, Any]],
    analysis: dict[str, Any],
    hygiene: dict[str, Any] | None = None,
    evalset_name: str | None = None,
) -> str:
    stats = analysis["stats"]
    items = analysis["items"]
    lines: list[str] = []
    lines.append(f"# chat-eval-scorecard report — {name}")
    lines.append("")
    lines.append(f"Generated: {datetime.now(timezone.utc).isoformat(timespec='seconds')}")
    if evalset_name:
        lines.append("")
        lines.append(f"Evalset: {evalset_name}")
    lines.append("")

    lines.append("## Summary")
    lines.append("")
    lat = stats["latency_ms"]
    rows = [
        ["items / requests", f"{stats['items']} / {stats['requests']}"],
        ["HTTP 200", f"{stats['http200']}/{stats['requests']}"],
        ["HTTP errors", str(stats["errors"])],
        ["latency p50 / p95 / max (mean) ms",
         f"{_fmt_int(lat['p50'])} / {_fmt_int(lat['p95'])} / {_fmt_int(lat['max'])} ({_fmt_int(lat['mean'])})"],
        ["sources (responses with sources)",
         f"{_fmt_int(stats['sources_total'])} ({stats['responses_with_sources']})"],
        ["PASS", f"{stats['verdicts']['pass']} ({stats['pass_pct']:.1f}%)"],
        ["PARTIAL", f"{stats['verdicts']['partial']}"],
        ["FAIL", f"{stats['verdicts']['fail']}"],
        ["PASS+PARTIAL", f"{stats['pass_plus_partial_pct']:.1f}%"],
    ]
    lines.extend(_table(["metric", "value"], rows, align=["---", "---"]))
    lines.append("")

    lines.append("## By bucket (PASS / PARTIAL / FAIL)")
    lines.append("")
    rows = []
    for bucket, row in stats["by_bucket"].items():
        rows.append([bucket, _triplet(row), str(row["total"]), f"{row['pass_pct']:.1f}%"])
    lines.extend(_table(["bucket", "PASS/PARTIAL/FAIL", "total", "pass rate"], rows))
    lines.append("")

    lines.append("## By language (PASS / PARTIAL / FAIL)")
    lines.append("")
    rows = []
    for lang, row in stats["by_language"].items():
        rows.append([lang, _triplet(row), str(row["total"]), f"{row['pass_pct']:.1f}%"])
    lines.extend(_table(["language", "PASS/PARTIAL/FAIL", "total", "pass rate"], rows))
    lines.append("")

    lines.append("## Flag distribution (items)")
    lines.append("")
    if stats["flag_counts"]:
        lines.extend(
            _table(["flag", "items"], [[code, str(n)] for code, n in stats["flag_counts"].items()])
        )
    else:
        lines.append("No flags.")
    lines.append("")

    lines.append("## Modes / vias (requests)")
    lines.append("")
    lines.append(
        "- retrievalMode: "
        + (", ".join(f"{k} {v}" for k, v in sorted(stats["modes"].items(), key=lambda kv: -kv[1])) or "—")
    )
    lines.append(
        "- answer.via: "
        + (", ".join(f"{k} {v}" for k, v in sorted(stats["vias"].items(), key=lambda kv: -kv[1])) or "—")
    )
    lines.append("")

    if hygiene is not None:
        lines.append("## Hygiene gates")
        lines.append("")
        rows = []
        for rule in hygiene.get("rules", []):
            rows.append(
                [
                    str(rule["id"]),
                    str(rule.get("kind", "")),
                    str(rule.get("count", 0)),
                    str(rule.get("expect", 0)),
                    "PASS" if rule.get("ok") else "FAIL",
                ]
            )
        lines.extend(_table(["rule", "kind", "count", "expect", "status"], rows, align=["---", "---", "---:", "---:", "---"]))
        lines.append("")

    lines.append("## Non-pass items")
    lines.append("")
    non_pass = [it for it in items if it["verdict"] != "pass"]
    if non_pass:
        rows = []
        for it in non_pass:
            hard = [f["code"] for f in it["flags"] if flag_is_hard(f)]
            codes = ", ".join(it.get("flagcodes") or []) or "—"
            rows.append([str(it["id"]), it["verdict"], str(it.get("bucket")), codes, "yes" if hard else "no"])
        lines.extend(_table(["item", "verdict", "bucket", "flags", "hard"], rows, align=["---", "---", "---", "---", "---"]))
    else:
        lines.append("All items passed.")
    lines.append("")
    return "\n".join(lines).rstrip() + "\n"
