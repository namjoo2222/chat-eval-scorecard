"""Count limit check (``count_max``).

Per-turn by default. When ``strict: true`` the flag is ``count_over_ranked``
(P1, hard failure) instead of ``count_over`` (P2).
"""
from __future__ import annotations

from typing import Any

from .common import flag


def apply(check: dict[str, Any], ctx: dict[str, Any]) -> list[dict[str, str]]:
    n = int(check.get("n", 0))
    products = (ctx["response"] or {}).get("products") or []
    if len(products) <= n:
        return []
    strict = bool(check.get("strict", False))
    code = "count_over_ranked" if strict else "count_over"
    sev = check.get("severity") or ("P1" if strict else "P2")
    return [flag(code, sev, f"limit={n} nprod={len(products)}")]
