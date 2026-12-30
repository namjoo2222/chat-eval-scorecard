"""Volume checks (``volume_min`` / ``volume_max``).

Products declare ``volume`` either as a string (``"500g"``, ``"20 packs"``) or
as ``{"value": 500, "unit": "g"}``; when ``volume`` is missing the product
``name`` is scanned for a number + unit. Mass and volume units are treated as
equivalent (1 g ~ 1 ml) so ``200ml`` satisfies a ``200 g`` minimum.

Volume constraints persist across turns. ``volume_min`` and ``volume_max`` are
stored separately, so both bounds can be active at the same time (the latest
constraint of each kind replaces the previous one of that kind).

Flag: ``volume_fail`` (P1, hard failure) - a product has no parseable volume,
an incompatible unit, or falls outside an active bound.
"""
from __future__ import annotations

import re
from typing import Any

from .common import flag

__all__ = ["apply", "evaluate_state", "parse_volume", "convert_volume"]

_VOLUME_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([A-Za-z가-힣]+)")

_MASS = {"g": 1.0, "kg": 1000.0, "mg": 0.001}
_VOL = {"ml": 1.0, "l": 1000.0, "cl": 10.0}
_COUNT_ALIASES = {
    "p": "p",
    "pc": "p",
    "pcs": "p",
    "pack": "p",
    "packs": "p",
    "매": "p",
    "개": "p",
    "개입": "p",
    "입": "p",
    "count": "p",
    "ct": "p",
}


def _norm_unit(unit: str) -> str:
    u = str(unit or "").strip().lower()
    return _COUNT_ALIASES.get(u, u)


def parse_volume(product: dict[str, Any]) -> tuple[float | None, str | None]:
    """Extract ``(value, unit)`` from a product's volume field or name."""
    v = product.get("volume")
    if isinstance(v, dict) and v.get("value") is not None:
        try:
            return float(v["value"]), _norm_unit(v.get("unit") or "")
        except (TypeError, ValueError):
            return None, None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v), ""
    if isinstance(v, str) and v.strip():
        m = _VOLUME_RE.search(v)
        if m:
            return float(m.group(1)), _norm_unit(m.group(2))
        return None, None
    name = str(product.get("name") or "")
    m = _VOLUME_RE.search(name)
    if m:
        return float(m.group(1)), _norm_unit(m.group(2))
    return None, None


def _family(unit: str) -> str | None:
    if unit in _MASS:
        return "mass"
    if unit in _VOL:
        return "vol"
    if unit == "p":
        return "count"
    return None


def _to_base(value: float, unit: str) -> float | None:
    if unit in _MASS:
        return value * _MASS[unit]
    if unit in _VOL:
        return value * _VOL[unit]
    if unit == "p":
        return value
    return None


def convert_volume(value: float, unit: str, target_unit: str) -> float | None:
    """Convert ``value unit`` into ``target_unit`` (g ~ ml). ``None`` if incompatible."""
    u = _norm_unit(unit)
    t = _norm_unit(target_unit)
    if u == t:
        return value
    fam_u, fam_t = _family(u), _family(t)
    if fam_u is None or fam_t is None:
        return None
    if fam_u != fam_t:
        if {fam_u, fam_t} == {"mass", "vol"}:
            base = _to_base(value, u)
            assert base is not None
            if fam_t == "mass":
                return base / _MASS.get(t, 1.0)
            return base / _VOL.get(t, 1.0)
        return None
    base = _to_base(value, u)
    assert base is not None
    if fam_t == "mass":
        return base / _MASS[t]
    if fam_t == "vol":
        return base / _VOL[t]
    return base


def apply(check: dict[str, Any], ctx: dict[str, Any]) -> list[dict[str, str]]:
    ctype = check["type"]
    state = ctx["state"]
    value = float(check.get("value", 0))
    unit = _norm_unit(check.get("unit") or "")
    exclusive = bool(check.get("exclusive", False))
    vol_state = state.setdefault("volume", {})
    if ctype == "volume_min":
        vol_state["min"] = {"value": value, "unit": unit, "exclusive": exclusive}
    elif ctype == "volume_max":
        vol_state["max"] = {"value": value, "unit": unit, "exclusive": exclusive}
    return []


def _bound_fails(converted: float, bound: dict[str, Any], is_min: bool) -> bool:
    val = bound["value"]
    if bound.get("exclusive"):
        return converted <= val if is_min else converted >= val
    return converted < val if is_min else converted > val


def _describe(bound: dict[str, Any], is_min: bool) -> str:
    if is_min:
        op = ">" if bound.get("exclusive") else ">="
    else:
        op = "<" if bound.get("exclusive") else "<="
    return f"{op} {bound['value']:g}{bound['unit']}"


def evaluate_state(state: dict[str, Any], response: dict[str, Any]) -> list[dict[str, str]]:
    vol_state = state.get("volume") or {}
    bmin = vol_state.get("min")
    bmax = vol_state.get("max")
    products = (response or {}).get("products") or []
    if (not bmin and not bmax) or not products:
        return []
    bad = []
    for p in products:
        if not isinstance(p, dict):
            continue
        pv, pu = parse_volume(p)
        name = str(p.get("name") or "")
        if pv is None or pu is None:
            bad.append((name, "no-volume"))
            continue
        reasons = []
        for bound, is_min in ((bmin, True), (bmax, False)):
            if not bound:
                continue
            converted = convert_volume(pv, pu, bound["unit"])
            if converted is None:
                reasons.append(f"{pv:g}{pu} (unit)")
                break
            if _bound_fails(converted, bound, is_min):
                reasons.append(f"{pv:g}{pu}")
                break
        if reasons:
            bad.append((name, reasons[0]))
    if bad:
        parts = []
        if bmin:
            parts.append(_describe(bmin, True))
        if bmax:
            parts.append(_describe(bmax, False))
        return [flag("volume_fail", "P1", f"{' and '.join(parts)} fail={bad[:4]}")]
    return []
