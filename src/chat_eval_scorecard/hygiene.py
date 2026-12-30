"""Declarative zero-tolerance hygiene gates.

A hygiene rules file is a YAML document::

    rules:
      - id: weak_source_types
        kind: pattern
        scope: sources
        field: publisher
        pattern: "(thesis|dissertation|석사|박사|학위논문)"
        expect: 0

Every rule must find **zero** matches across all responses. Supported rule
kinds: ``pattern``, ``blocklist``, ``any_of``, ``script_residue``,
``null_field`` and ``transient``. See docs/hygiene-gates.md.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable

from . import _yaml

__all__ = ["run_hygiene", "load_rules", "normalize_text", "normalize_key"]

_DASHES = re.compile(r"[\u2010-\u2015\u2212]")


def normalize_text(value: Any) -> str:
    v = unicodedata.normalize("NFKC", str(value if value is not None else ""))
    return " ".join(v.split()).strip()


def normalize_key(value: Any) -> str:
    v = _DASHES.sub("-", normalize_text(value))
    return v.casefold()


def _regex_flags(rule: dict[str, Any]) -> int:
    if rule.get("flags"):
        flags = 0
        letters = str(rule["flags"])
        if "i" in letters:
            flags |= re.I
        if "m" in letters:
            flags |= re.M
        if "s" in letters:
            flags |= re.S
        return flags
    if rule.get("case_sensitive"):
        return 0
    return re.I


def _walk(obj: Any, path: str, exclude_keys: set[str], exclude_suffixes: tuple[str, ...], out: list[tuple[str, Any]]) -> None:
    if isinstance(obj, str):
        out.append((path, obj))
    elif isinstance(obj, dict):
        for key, val in obj.items():
            if key in exclude_keys or any(key.endswith(s) for s in exclude_suffixes):
                continue
            _walk(val, f"{path}.{key}" if path else key, exclude_keys, exclude_suffixes, out)
    elif isinstance(obj, list):
        for idx, val in enumerate(obj):
            _walk(val, f"{path}[{idx}]", exclude_keys, exclude_suffixes, out)


def _scope_fields(
    response: dict[str, Any],
    scope: str,
    field: str | None,
    exclude_keys: tuple[str, ...],
    exclude_suffixes: tuple[str, ...],
) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    answer = response.get("answer") or {}
    products = response.get("products") or []
    sources = response.get("sources") or []
    notes = response.get("missingNotes") or []

    def add_str(path: str, val: Any) -> None:
        if isinstance(val, str) and val.strip() != "":
            out.append((path, val))
        elif isinstance(val, (int, float)) and not isinstance(val, bool):
            out.append((path, str(val)))

    if scope == "answer":
        add_str("answer.text", answer.get("text"))
    elif scope == "missingNotes":
        for i, note in enumerate(notes):
            add_str(f"missingNotes[{i}]", note)
    elif scope == "products":
        for i, p in enumerate(products):
            if not isinstance(p, dict):
                continue
            if field:
                out.append((f"products[{i}].{field}", p.get(field)))
            else:
                for k, v in p.items():
                    if k == "id" or any(k.endswith(s) for s in exclude_suffixes):
                        continue
                    if isinstance(v, (str, int, float)) and not isinstance(v, bool):
                        out.append((f"products[{i}].{k}", v))
    elif scope == "sources":
        for i, s in enumerate(sources):
            if not isinstance(s, dict):
                continue
            if field:
                out.append((f"sources[{i}].{field}", s.get(field)))
            else:
                for k, v in s.items():
                    if k == "id" or any(k.endswith(suf) for suf in exclude_suffixes):
                        continue
                    if isinstance(v, (str, int, float)) and not isinstance(v, bool):
                        out.append((f"sources[{i}].{k}", v))
    elif scope in ("text_fields", "display_fields"):
        add_str("answer.text", answer.get("text"))
        product_keys = ["name", "category"]
        if scope == "display_fields":
            product_keys += ["brand", "volume"]
        for i, p in enumerate(products):
            if not isinstance(p, dict):
                continue
            for k in product_keys:
                add_str(f"products[{i}].{k}", p.get(k))
        source_keys = ["title", "summary"]
        if scope == "display_fields":
            source_keys.append("publisher")
        for i, s in enumerate(sources):
            if not isinstance(s, dict):
                continue
            for k in source_keys:
                add_str(f"sources[{i}].{k}", s.get(k))
        for i, note in enumerate(notes):
            add_str(f"missingNotes[{i}]", note)
    elif scope == "all_fields":
        banned = {"id", "url", "doi", "raw"} | set(exclude_keys)
        _walk(response, "", banned, exclude_suffixes, out)
    else:
        raise ValueError(f"unknown hygiene scope: {scope!r}")
    return out


def _record_language(rec: dict[str, Any], language_by_item: dict[str, str] | None) -> str | None:
    lang = rec.get("language")
    if lang:
        return str(lang)
    if language_by_item:
        return language_by_item.get(str(rec.get("itemId")))
    return None


def _when_matches(when: dict[str, Any] | None, lang: str | None) -> bool:
    if not when:
        return True
    if "language_not" in when:
        if lang is None or lang == when["language_not"]:
            return False
    if "languages" in when:
        if lang is None or lang not in when["languages"]:
            return False
    return True


def _load_blocklist(rule: dict[str, Any], base_dir: Path | None) -> list[str]:
    entries: list[str] = []
    if isinstance(rule.get("list"), list):
        entries.extend(str(x) for x in rule["list"])
    if rule.get("list_file"):
        p = Path(rule["list_file"])
        if base_dir is not None and not p.is_absolute():
            p = base_dir / p
        doc = _yaml.load_file(p)
        if isinstance(doc, list):
            entries.extend(str(x) for x in doc)
        elif isinstance(doc, dict):
            entries.extend(str(x) for x in (doc.get("entries") or doc.get("list") or []))
    return [e for e in entries if e]


def _eval_rule(
    rule: dict[str, Any],
    records: list[dict[str, Any]],
    base_dir: Path | None,
    language_by_item: dict[str, str] | None,
) -> tuple[int, list[dict[str, Any]]]:
    kind = str(rule.get("kind") or "pattern")
    scope = str(rule.get("scope") or "text_fields")
    field = rule.get("field")
    exclude_keys = tuple(rule.get("exclude_keys") or [])
    exclude_suffixes = tuple(rule.get("exclude_suffixes") or ["_ko"])
    count_mode = str(rule.get("count_mode") or "instances")
    when = rule.get("when")
    if kind == "script_residue" and not when:
        when = {"language_not": "ko"}
        scope = rule.get("scope") or "display_fields"

    findings: list[dict[str, Any]] = []
    responses_hit = 0

    for rec in records:
        resp = rec.get("response")
        meta = {"itemId": rec.get("itemId"), "step": rec.get("step", 1)}
        hit_before = len(findings)
        if kind == "transient":
            reasons = []
            status_not = rule.get("status_not")
            if status_not is not None and rec.get("status") != int(status_not):
                reasons.append(f"status={rec.get('status')}")
            if rule.get("pattern") and isinstance(resp, dict):
                text = str((resp.get("answer") or {}).get("text") or "")
                m = re.search(rule["pattern"], text, _regex_flags(rule))
                if m:
                    reasons.append(f"text match: {m.group(0)[:60]}")
            if reasons:
                responses_hit += 1
                findings.append({**meta, "reason": "; ".join(reasons)})
            continue
        if not isinstance(resp, dict):
            continue
        lang = _record_language(rec, language_by_item)
        if not _when_matches(when, lang):
            continue

        if kind == "pattern" or kind == "script_residue":
            rx = re.compile(rule["pattern"], _regex_flags(rule))
            for path, val in _scope_fields(resp, scope, field, exclude_keys, exclude_suffixes):
                if val is None:
                    continue
                text = str(val)
                m = rx.search(text)
                if m:
                    findings.append({**meta, "path": path, "value": text[:200], "match": m.group(0)[:80]})
        elif kind == "blocklist":
            entries = _load_blocklist(rule, base_dir)
            match_mode = str(rule.get("match") or "exact")
            norm_entries = [normalize_text(e) for e in entries]
            exact = {e for e in norm_entries if e}
            prefix = {e[:40] for e in norm_entries if len(e) >= 40}
            for path, val in _scope_fields(resp, scope, field, exclude_keys, exclude_suffixes):
                if val is None:
                    continue
                text = normalize_text(val)
                matched = None
                if match_mode in ("exact", "exact_or_prefix40") and text in exact:
                    matched = "exact"
                elif match_mode in ("prefix40", "exact_or_prefix40") and len(text) >= 40 and text[:40] in prefix:
                    matched = "prefix40"
                elif match_mode == "contains" and any(e and e in text for e in norm_entries):
                    matched = "contains"
                if matched:
                    findings.append({**meta, "path": path, "value": text[:200], "match": matched})
        elif kind == "any_of":
            targets = {normalize_key(x) for x in (rule.get("any_of") or []) if str(x) != ""}
            for path, val in _scope_fields(resp, scope, field, exclude_keys, exclude_suffixes):
                if val is None:
                    continue
                if normalize_key(val) in targets:
                    findings.append({**meta, "path": path, "value": str(val)[:200], "match": normalize_key(val)})
        elif kind == "null_field":
            for path, val in _scope_fields(resp, scope, field, exclude_keys, exclude_suffixes):
                if val is None:
                    findings.append({**meta, "path": path, "value": None})
        else:
            raise ValueError(f"unknown hygiene rule kind: {kind!r}")
        if len(findings) > hit_before:
            responses_hit += 1

    count = responses_hit if count_mode == "responses" else len(findings)
    return count, findings


def load_rules(path: str | Path) -> dict[str, Any]:
    doc = _yaml.load_file(path)
    if not isinstance(doc, dict) or not isinstance(doc.get("rules"), list):
        raise ValueError("hygiene rules file must contain a 'rules' list")
    return doc


def run_hygiene(
    records: Iterable[dict[str, Any]],
    rules_doc: dict[str, Any],
    base_dir: str | Path | None = None,
    language_by_item: dict[str, str] | None = None,
) -> dict[str, Any]:
    recs = [r for r in records if isinstance(r, dict)]
    bd = Path(base_dir) if base_dir is not None else None
    rule_rows: list[dict[str, Any]] = []
    rule_counts: dict[str, int] = {}
    findings: dict[str, list[dict[str, Any]]] = {}

    for rule in rules_doc.get("rules") or []:
        if not isinstance(rule, dict):
            continue
        rid = str(rule.get("id") or "unnamed")
        expect = int(rule.get("expect", 0))
        count, hits = _eval_rule(rule, recs, bd, language_by_item)
        rule_counts[rid] = count
        findings[rid] = hits
        rule_rows.append(
            {
                "id": rid,
                "kind": rule.get("kind") or "pattern",
                "description": rule.get("description") or "",
                "count": count,
                "expect": expect,
                "ok": count == expect,
            }
        )

    sources_total = 0
    responses_with_sources = 0
    for rec in recs:
        resp = rec.get("response")
        if not isinstance(resp, dict):
            continue
        srcs = resp.get("sources") or []
        if isinstance(srcs, list) and srcs:
            responses_with_sources += 1
            sources_total += len(srcs)

    return {
        "rules": rule_rows,
        "summary": {
            "all_zero": all(row["ok"] for row in rule_rows),
            "rule_counts": rule_counts,
            "records": len(recs),
            "sources_total": sources_total,
            "responses_with_sources": responses_with_sources,
        },
        "findings": findings,
    }
