"""Include / exclude constraint checks.

``field_must_not_contain`` -> ``excluded_<key>`` (P1, hard failure; the
``excluded_`` prefix is treated as a hard code by the analyzer).
``field_must_contain`` -> ``missing_<key>`` (P2).
``source_blocklist`` -> ``source_blocklisted`` (P1).

Constraints are cumulative across turns by default (``persist: true``). An
explicit ``persist: false`` applies the constraint to the current turn only.
"""
from __future__ import annotations

import unicodedata
from typing import Any

from .common import flag, product_strings, slug

__all__ = ["apply", "evaluate_state", "normalize_for_match"]


def normalize_for_match(text: str) -> str:
    v = unicodedata.normalize("NFKC", str(text or ""))
    return " ".join(v.split()).casefold()


def _terms_of(check: dict[str, Any]) -> list[str]:
    terms = check.get("terms")
    if terms:
        return [str(t) for t in terms if str(t) != ""]
    term = check.get("term")
    return [str(term)] if term not in (None, "") else []


def _constraint_key(check: dict[str, Any], terms: list[str]) -> str:
    if check.get("key"):
        return str(check["key"])
    if terms:
        return slug(terms[0])
    return "constraint"


def _match(haystack: str, term: str, check: dict[str, Any]) -> bool:
    if check.get("case_sensitive"):
        return term in haystack
    return normalize_for_match(term) in normalize_for_match(haystack)


def _targets(scope: str, field: str, response: dict[str, Any]) -> list[tuple[str, str, dict[str, Any] | None]]:
    """Return ``(label, text, product_or_None)`` triples for a scope."""
    out: list[tuple[str, str, dict[str, Any] | None]] = []
    if scope == "products":
        for p in response.get("products") or []:
            if not isinstance(p, dict):
                continue
            name = str(p.get("name") or "")
            for text in product_strings(p, field if field else "any"):
                out.append((name, text, p))
    elif scope == "answer":
        out.append(("answer", str((response.get("answer") or {}).get("text") or ""), None))
    elif scope == "sources":
        for s in response.get("sources") or []:
            if not isinstance(s, dict):
                continue
            val = s.get(field or "publisher")
            if val is not None:
                out.append((str(s.get("title") or ""), str(val), None))
    elif scope == "missingNotes":
        for note in response.get("missingNotes") or []:
            out.append(("missingNotes", str(note), None))
    return out


def _run_constraint(c: dict[str, Any], response: dict[str, Any]) -> list[dict[str, str]]:
    scope = c.get("scope", "products")
    field = c.get("field", "name")
    mode = c["mode"]
    terms = c["terms"]
    key = c["key"]
    severity = c.get("severity")
    targets = _targets(scope, field, response)
    if not targets:
        return []
    flags: list[dict[str, str]] = []
    if mode == "exclude":
        hits = []
        for label, text, _ in targets:
            for term in terms:
                if _match(text, term, c):
                    hits.append((label, text[:80], term))
                    break
        if hits:
            flags.append(
                flag(
                    f"excluded_{key}",
                    severity or "P1",
                    f"n={len(hits)} e.g. {hits[:3]}",
                )
            )
    else:  # include
        all_of = bool(c.get("all_of", False)) or scope != "products"
        if scope == "products":
            missing = []
            seen: set[int] = set()
            for label, text, prod in targets:
                pid = id(prod)
                if pid in seen:
                    continue
                seen.add(pid)
                # collect the full text of this product for the field
                prod_texts = product_strings(prod, field if field else "any") if prod is not None else [text]
                joined = " \n ".join(prod_texts)
                if all_of:
                    ok = all(_match(joined, t, c) for t in terms)
                else:
                    ok = any(_match(joined, t, c) for t in terms)
                if not ok:
                    missing.append(label)
            if missing:
                flags.append(
                    flag(
                        f"missing_{key}",
                        severity or "P2",
                        f"n_missing={len(missing)}/{len(seen)} e.g. {missing[:3]}",
                    )
                )
        else:
            joined = " \n ".join(t for _, t, _ in targets)
            if all_of:
                ok = all(_match(joined, t, c) for t in terms)
            else:
                ok = any(_match(joined, t, c) for t in terms)
            if not ok:
                flags.append(flag(f"missing_{key}", severity or "P2", f"terms={terms}"))
    return flags


def apply(check: dict[str, Any], ctx: dict[str, Any]) -> list[dict[str, str]]:
    ctype = check["type"]
    state = ctx["state"]
    response = ctx["response"] or {}

    if ctype == "source_blocklist":
        ids = [normalize_for_match(x) for x in (check.get("ids") or [])]
        if not ids:
            return []
        hits = []
        for s in response.get("sources") or []:
            if not isinstance(s, dict):
                continue
            blob = normalize_for_match(
                " | ".join(str(s.get(k) or "") for k in ("id", "title", "publisher"))
            )
            for target in ids:
                if target and target in blob:
                    hits.append(s.get("title") or s.get("publisher") or target)
        if hits:
            return [flag("source_blocklisted", check.get("severity") or "P1", f"hits={hits[:3]}")]
        return []

    terms = _terms_of(check)
    if not terms:
        return []
    mode = "exclude" if ctype == "field_must_not_contain" else "include"
    key = _constraint_key(check, terms)
    constraint = {
        "scope": check.get("scope", "products"),
        "field": check.get("field", "name"),
        "mode": mode,
        "terms": terms,
        "key": key,
        "all_of": bool(check.get("all_of", False)),
        "case_sensitive": bool(check.get("case_sensitive", False)),
        "severity": check.get("severity"),
        "persist": bool(check.get("persist", True)),
    }
    persisted: list[dict[str, Any]] = state.setdefault("constraints", [])
    # de-duplicate by (scope, field, mode, key, terms)
    sig = (constraint["scope"], constraint["field"], mode, key, tuple(terms))
    if all((c["scope"], c["field"], c["mode"], c["key"], tuple(c["terms"])) != sig for c in persisted):
        if constraint["persist"]:
            persisted.append({k: v for k, v in constraint.items() if k != "persist"})
    if constraint["persist"]:
        # persisted constraints are evaluated by evaluate_state() once per turn
        return []
    return _run_constraint(constraint, response)


def evaluate_state(state: dict[str, Any], response: dict[str, Any]) -> list[dict[str, str]]:
    """Evaluate every persisted constraint against this turn's response."""
    flags: list[dict[str, str]] = []
    for constraint in state.get("constraints") or []:
        flags.extend(_run_constraint(constraint, response))
    return flags

