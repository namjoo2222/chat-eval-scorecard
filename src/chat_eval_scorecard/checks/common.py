"""Shared helpers for check modules (kept separate to avoid import cycles)."""
from __future__ import annotations

import re
from typing import Any


def flag(code: str, sev: str, detail: str = "") -> dict[str, str]:
    return {"code": code, "sev": sev, "detail": detail}


def slug(text: str) -> str:
    s = re.sub(r"[^0-9A-Za-z가-힣]+", "_", str(text).strip().lower()).strip("_")
    return s or "constraint"


def parse_price(product: dict[str, Any]) -> float | None:
    v = product.get("price")
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        cleaned = v.replace(",", "").strip()
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def product_strings(product: dict[str, Any], field: str | None = None) -> list[str]:
    if field and field != "any":
        v = product.get(field)
        if v is None:
            return []
        if isinstance(v, (list, tuple)):
            return [str(x) for x in v]
        if isinstance(v, dict):
            return [str(x) for x in v.values()]
        return [str(v)]
    out: list[str] = []
    for key, val in product.items():
        if key == "id" or val is None:
            continue
        if isinstance(val, (list, tuple)):
            out.extend(str(x) for x in val)
        elif isinstance(val, dict):
            out.extend(str(x) for x in val.values())
        else:
            out.append(str(val))
    return out
