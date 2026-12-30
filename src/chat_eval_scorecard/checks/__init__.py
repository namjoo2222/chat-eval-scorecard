"""Declarative response checks.

Every check module exposes ``apply(check, ctx) -> list[flag]`` where ``ctx`` is
a dict::

    {
      "item": <evalset item>,
      "turn": <turn dict (or the item for single-turn items)>,
      "step": <1-based turn number>,
      "response": <normalized response>,
      "state": <dict carried across turns: budget / constraints / volume>,
      "is_multiturn": bool,
      "bucket": str,
      "language": str,
      "options": {...}  # optional check options (e.g. emergency keywords)
    }

A flag is ``{"code", "sev", "detail"}``; the analyzer adds ``step``.
"""
from __future__ import annotations

from typing import Any

from .common import flag, parse_price, product_strings, slug
from . import budget, constraints, volume, count_limit, safety, language

CHECK_MODULES = (budget, constraints, volume, count_limit, safety, language)

CHECK_TYPES = {
    "budget_max": budget,
    "budget_range": budget,
    "field_must_contain": constraints,
    "field_must_not_contain": constraints,
    "source_blocklist": constraints,
    "volume_min": volume,
    "volume_max": volume,
    "count_max": count_limit,
}

__all__ = ["apply_check", "apply_checks", "flag", "CHECK_TYPES", "slug",
           "product_strings", "parse_price"]


def apply_check(check: dict[str, Any], ctx: dict[str, Any]) -> list[dict[str, str]]:
    ctype = check.get("type")
    if ctype not in CHECK_TYPES:
        raise ValueError(f"unknown check type: {ctype!r}")
    # optional from_turn: skip checks that start at a later turn
    from_turn = check.get("from_turn")
    if from_turn is not None and int(ctx.get("step", 1)) < int(from_turn):
        return []
    return CHECK_TYPES[ctype].apply(check, ctx)


def apply_checks(checks: list[dict[str, Any]] | None, ctx: dict[str, Any]) -> list[dict[str, str]]:
    flags: list[dict[str, str]] = []
    for check in checks or []:
        if isinstance(check, dict):
            flags.extend(apply_check(check, ctx))
    return flags
