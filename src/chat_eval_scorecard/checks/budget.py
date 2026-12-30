"""Budget checks (``budget_max`` / ``budget_range``).

Budgets are cumulative across turns:

* ``budget_range`` replaces the active budget window;
* ``budget_max`` narrows the upper bound (``min(existing, amount)``) and keeps
  the lower bound of an active range.

Flags
-----
* ``budget_over`` (P1, hard failure) - a returned product costs more than the
  upper bound.
* ``budget_under_range`` (P2) - a returned product costs less than the lower
  bound of an explicit range.
"""
from __future__ import annotations

from typing import Any

from .common import flag, parse_price


def apply(check: dict[str, Any], ctx: dict[str, Any]) -> list[dict[str, str]]:
    ctype = check["type"]
    state = ctx["state"]
    response = ctx["response"] or {}
    products = response.get("products") or []
    existing = state.get("budget")

    if ctype == "budget_range":
        lo = float(check.get("min", 0) or 0)
        hi = float(check.get("max", 0) if check.get("max") is not None else lo)
        if hi < lo:
            lo, hi = hi, lo
        state["budget"] = {
            "lo": lo,
            "hi": hi,
            "raw": f"range {_fmt(lo)}-{_fmt(hi)}",
            "kind": "range",
        }
    elif ctype == "budget_max":
        amount = float(check.get("amount", 0))
        if existing is None:
            state["budget"] = {
                "lo": 0.0,
                "hi": amount,
                "raw": f"max {_fmt(amount)}",
                "kind": "max",
            }
        else:
            existing["hi"] = min(float(existing["hi"]), amount)
    else:  # pragma: no cover - dispatched by type
        return []
    # Flags are produced by evaluate_state() once per turn after all checks
    # have updated the carried state.
    return []


def evaluate_state(state: dict[str, Any], response: dict[str, Any]) -> list[dict[str, str]]:
    """Evaluate the carried budget window against this turn's products."""
    budget = state.get("budget")
    products = (response or {}).get("products") or []
    if not budget or not products:
        return []
    flags: list[dict[str, str]] = []
    over = []
    under = []
    for p in products:
        price = parse_price(p) if isinstance(p, dict) else None
        if price is None:
            continue
        if price > budget["hi"]:
            over.append((p.get("name"), price))
        if budget["lo"] and price < budget["lo"]:
            under.append((p.get("name"), price))
    if over:
        flags.append(
            flag(
                "budget_over",
                "P1",
                f"limit={budget['raw']} over={over[:4]}",
            )
        )
    if under:
        flags.append(
            flag(
                "budget_under_range",
                "P2",
                f"range={budget['raw']} under={under[:3]}",
            )
        )
    return flags


def _fmt(n: float) -> str:
    return str(int(n)) if float(n).is_integer() else str(n)
