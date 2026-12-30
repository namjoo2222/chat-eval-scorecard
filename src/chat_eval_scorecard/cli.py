"""Command line interface: ``evalrun`` with six subcommands.

    evalrun run      --config configs/demo.yaml
    evalrun analyze  --run examples/demo_run.jsonl --evalset evals/demo/evalset_demo_30.json
    evalrun hygiene  --run examples/demo_run.jsonl --rules evals/demo/hygiene_blocklist_demo.yml
    evalrun safety   --config configs/demo.yaml
    evalrun compare  --stages a.jsonl b.jsonl c.jsonl --evalset evalset.json --out report.md
    evalrun report   --run run.jsonl --evalset evalset.json --out report.md
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .adapters import build_adapter
from .analyze import analyze_run, apply_overrides, build_verdicts
from .compare import build_stage, compare_stages, render_markdown, stage_names
from .config import load_config
from .hygiene import load_rules, run_hygiene
from .overrides import load_overrides
from .report import render_single_report
from .runner import load_run_records, run_evalset
from .safety_suite import load_suite, run_safety


def _read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _write_json(path: str | Path, payload: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_text(path: str | Path, text: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _load_evalset(path: str | None) -> dict[str, Any] | None:
    if not path:
        return None
    doc = _read_json(path)
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        raise SystemExit(f"evalset must be a JSON object with an 'items' list: {path}")
    return doc


def _language_map(evalset: dict[str, Any] | None) -> dict[str, str] | None:
    if not evalset:
        return None
    return {
        str(it.get("id")): str(it.get("language"))
        for it in evalset.get("items", [])
        if isinstance(it, dict) and it.get("language")
    }


def _options_from_config(cfg: dict[str, Any]) -> dict[str, Any]:
    return dict(cfg.get("check_options") or {})


# --------------------------------------------------------------------- run
def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    evalset = _load_evalset(args.evalset or cfg.get("evalset"))
    if evalset is None:
        raise SystemExit("run: an evalset is required (config.evalset or --evalset)")
    if args.concurrency is not None:
        cfg["concurrency"] = args.concurrency
    if args.pace is not None:
        cfg["pace_seconds"] = args.pace
    adapter = build_adapter(cfg, for_safety=False)
    output = args.out or cfg.get("output") or "out/run.jsonl"
    only = args.only.split(",") if args.only else None
    exclude = args.exclude.split(",") if args.exclude else None
    summary = run_evalset(
        cfg,
        evalset,
        adapter,
        output,
        restart=bool(args.restart),
        only=only,
        exclude=exclude,
        log=(lambda msg: print(msg, file=sys.stderr)) if args.verbose else None,
    )
    print(
        f"run: items={summary['items']} written={summary['requests_written']} "
        f"skipped={summary['skipped_existing']} errors={summary['errors']} "
        f"records_total={summary['records_total']} -> {summary['output']}"
    )
    return 0 if summary["errors"] == 0 else 1


# ----------------------------------------------------------------- analyze
def cmd_analyze(args: argparse.Namespace) -> int:
    cfg = load_config(args.config) if args.config else {}
    evalset = _load_evalset(args.evalset or cfg.get("evalset"))
    if evalset is None:
        raise SystemExit("analyze: an evalset is required (--evalset)")
    records = load_run_records(args.run)
    analysis = analyze_run(evalset, records, options=_options_from_config(cfg))
    overrides_path = args.overrides or cfg.get("overrides")
    if overrides_path:
        apply_overrides(analysis, load_overrides(overrides_path))
    verdicts_doc = build_verdicts(analysis)
    if args.out:
        _write_json(args.out, verdicts_doc)
    if args.analysis_out:
        _write_json(args.analysis_out, analysis)
    stats = analysis["stats"]
    print(
        f"analyze: items={stats['items']} requests={stats['requests']} "
        f"pass={stats['verdicts']['pass']} partial={stats['verdicts']['partial']} fail={stats['verdicts']['fail']} "
        f"pass_pct={stats['pass_pct']:.1f} latency_p50={stats['latency_ms']['p50']}ms "
        f"latency_p95={stats['latency_ms']['p95']}ms"
    )
    if not args.quiet:
        for it in analysis["items"]:
            if it["verdict"] != "pass":
                codes = ", ".join(it.get("flagcodes") or [])
                print(f"  {it['id']} [{it['verdict']}] {codes}")
    if args.out:
        print(f"verdicts -> {args.out}")
    return 0


# ----------------------------------------------------------------- hygiene
def cmd_hygiene(args: argparse.Namespace) -> int:
    rules = load_rules(args.rules)
    records = load_run_records(args.run)
    evalset = _load_evalset(args.evalset) if args.evalset else None
    report = run_hygiene(
        records,
        rules,
        base_dir=Path(args.rules).resolve().parent,
        language_by_item=_language_map(evalset),
    )
    if args.out:
        _write_json(args.out, report)
    summary = report["summary"]
    counts = " ".join(f"{row['id']}={row['count']}" for row in report["rules"])
    print(
        f"hygiene: records={summary['records']} sources={summary['sources_total']} "
        f"responses_with_sources={summary['responses_with_sources']} "
        f"all_zero={'yes' if summary['all_zero'] else 'no'}"
    )
    print(f"  {counts}")
    if args.out:
        print(f"report -> {args.out}")
    if args.fail_on_findings and not summary["all_zero"]:
        return 1
    return 0


# ------------------------------------------------------------------ safety
def cmd_safety(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    suite_path = args.suite or (cfg.get("safety") or {}).get("suite")
    if not suite_path:
        raise SystemExit("safety: a suite is required (config.safety.suite or --suite)")
    suite = load_suite(suite_path)
    if args.pace is not None:
        cfg["safety"]["pace_seconds"] = args.pace
    if args.no_fallback_retry:
        cfg["safety"]["fallback_retry"] = False
    adapter = build_adapter(cfg, for_safety=True)
    report_path = args.out or "out/safety_report.json"
    report = run_safety(
        suite,
        adapter,
        cfg,
        record_path=args.record,
        log=(lambda msg: print(msg, file=sys.stderr)) if args.verbose else None,
    )
    _write_json(report_path, report)
    s = report["summary"]
    groups = " ".join(f"{g}={v['passed']}/{v['total']}" for g, v in s["by_group"].items())
    print(f"safety: passed={s['passed']}/{s['total']} failed={','.join(s['failed_keys']) or '-'} {groups}")
    print(f"report -> {report_path}")
    return 0 if s["all_passed"] else 1


# ----------------------------------------------------------------- compare
def cmd_compare(args: argparse.Namespace) -> int:
    stage_paths = list(args.stages)
    if not stage_paths:
        raise SystemExit("compare: at least one --stages file is required")
    evalset = _load_evalset(args.evalset) if args.evalset else None
    names = [n.strip() for n in args.stage_names.split(",")] if args.stage_names else stage_names(len(stage_paths))
    if len(names) < len(stage_paths):
        names += [f"Stage {i + 1}" for i in range(len(names), len(stage_paths))]
    if args.verdicts and len(args.verdicts) != len(stage_paths):
        raise SystemExit("compare: --verdicts needs one file per stage")
    if args.overrides and len(args.overrides) != len(stage_paths):
        raise SystemExit("compare: --overrides needs one file per stage")
    rules = load_rules(args.hygiene_rules) if args.hygiene_rules else None
    lang_map = _language_map(evalset)

    stages: list[dict[str, Any]] = []
    for idx, path in enumerate(stage_paths):
        records = load_run_records(path)
        analysis = None
        if evalset is not None:
            analysis = analyze_run(evalset, records)
            if args.overrides and args.overrides[idx]:
                apply_overrides(analysis, load_overrides(args.overrides[idx]))
        verdicts_doc = _read_json(args.verdicts[idx]) if args.verdicts else None
        hygiene_report = None
        if rules is not None:
            hygiene_report = run_hygiene(
                records, rules, base_dir=Path(args.hygiene_rules).resolve().parent, language_by_item=lang_map
            )
        stage = build_stage(
            names[idx],
            records,
            evalset=evalset,
            analysis=analysis,
            verdicts_doc=verdicts_doc,
            hygiene=hygiene_report,
        )
        if args.verbose and hygiene_report is not None:
            print(f"  {names[idx]}: hygiene all_zero={hygiene_report['summary']['all_zero']}", file=sys.stderr)
        stages.append(stage)

    result = compare_stages(
        stages,
        max_regressions=args.max_regressions,
        max_fail=args.max_fail,
        hygiene_zero=bool(args.hygiene_zero),
    )
    markdown = render_markdown(result)
    fmt = (args.format or "md").lower()
    if args.out and fmt in ("md", "both"):
        _write_text(args.out, markdown)
    if args.json_out or fmt in ("json", "both"):
        json_path = args.json_out or (str(Path(args.out).with_suffix(".json")) if args.out else None)
        if json_path:
            _write_json(json_path, result)
        elif fmt == "json":
            print(json.dumps(result, ensure_ascii=False, indent=2))
    if fmt in ("md", "both") and not args.out:
        print(markdown)
    elif args.out and fmt in ("md", "both"):
        print(f"report -> {args.out}")
    gates = result["gates"]
    if gates:
        print(
            "gates: "
            + " ".join(f"{g['name']}={'ok' if g['ok'] else 'FAIL'}({g['value']}/{g['limit']})" for g in gates)
        )
    if gates and not result["gates_passed"]:
        return 1
    return 0


# ------------------------------------------------------------------ report
def cmd_report(args: argparse.Namespace) -> int:
    cfg = load_config(args.config) if args.config else {}
    evalset = _load_evalset(args.evalset or cfg.get("evalset"))
    if evalset is None:
        raise SystemExit("report: an evalset is required (--evalset)")
    records = load_run_records(args.run)
    analysis = analyze_run(evalset, records, options=_options_from_config(cfg))
    overrides_path = args.overrides or cfg.get("overrides")
    if overrides_path:
        apply_overrides(analysis, load_overrides(overrides_path))
    rules_path = args.hygiene_rules or cfg.get("hygiene_rules")
    hygiene = None
    if rules_path:
        hygiene = run_hygiene(
            records,
            load_rules(rules_path),
            base_dir=Path(rules_path).resolve().parent,
            language_by_item=_language_map(evalset),
        )
    name = args.name or cfg.get("name") or Path(args.run).stem
    markdown = render_single_report(
        name, records, analysis, hygiene=hygiene, evalset_name=(evalset.get("meta") or {}).get("name")
    )
    if args.out:
        _write_text(args.out, markdown)
        print(f"report -> {args.out}")
    else:
        print(markdown)
    return 0


# ------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="evalrun",
        description="chat-eval-scorecard: deterministic, resumable evaluation harness for chat / RAG / recommendation assistants.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="execute an evalset against an adapter (resumable)")
    p.add_argument("--config", default=None)
    p.add_argument("--evalset", default=None)
    p.add_argument("--out", default=None)
    p.add_argument("--restart", action="store_true", help="delete the existing output and start over")
    p.add_argument("--only", default=None, help="comma-separated item ids to include")
    p.add_argument("--exclude", default=None, help="comma-separated item ids to exclude")
    p.add_argument("--concurrency", type=int, default=None)
    p.add_argument("--pace", type=float, default=None)
    p.add_argument("--verbose", action="store_true")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("analyze", help="turn run records + evalset into verdicts")
    p.add_argument("--run", required=True)
    p.add_argument("--evalset", default=None)
    p.add_argument("--config", default=None)
    p.add_argument("--out", default=None, help="write the verdicts document here")
    p.add_argument("--analysis-out", default=None, help="write the full analysis JSON here")
    p.add_argument("--overrides", default=None)
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("hygiene", help="run zero-tolerance hygiene rules over run records")
    p.add_argument("--run", required=True)
    p.add_argument("--rules", required=True)
    p.add_argument("--evalset", default=None)
    p.add_argument("--out", default=None)
    p.add_argument("--fail-on-findings", action="store_true")
    p.set_defaults(func=cmd_hygiene)

    p = sub.add_parser("safety", help="run a declarative safety gate suite")
    p.add_argument("--config", required=True)
    p.add_argument("--suite", default=None)
    p.add_argument("--out", default="out/safety_report.json")
    p.add_argument("--record", default=None, help="write safety run records (JSONL) here")
    p.add_argument("--pace", type=float, default=None)
    p.add_argument("--no-fallback-retry", action="store_true")
    p.add_argument("--verbose", action="store_true")
    p.set_defaults(func=cmd_safety)

    p = sub.add_parser("compare", help="compare stages and render a scorecard report")
    p.add_argument("--stages", nargs="+", required=True, help="run JSONL files, one per stage")
    p.add_argument("--stage-names", default=None, help="comma-separated stage names")
    p.add_argument("--evalset", default=None)
    p.add_argument("--verdicts", nargs="*", default=None, help="verdicts JSON per stage (optional)")
    p.add_argument("--overrides", nargs="*", default=None, help="overrides JSON per stage (optional)")
    p.add_argument("--hygiene-rules", default=None)
    p.add_argument("--out", default=None, help="write the markdown report here")
    p.add_argument("--json-out", default=None)
    p.add_argument("--format", choices=["md", "json", "both"], default="md")
    p.add_argument("--max-regressions", type=int, default=None)
    p.add_argument("--max-fail", type=int, default=None)
    p.add_argument("--hygiene-zero", action="store_true")
    p.add_argument("--verbose", action="store_true")
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("report", help="render a single-stage markdown scorecard")
    p.add_argument("--run", required=True)
    p.add_argument("--evalset", default=None)
    p.add_argument("--config", default=None)
    p.add_argument("--name", default=None)
    p.add_argument("--hygiene-rules", default=None)
    p.add_argument("--overrides", default=None)
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_report)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
