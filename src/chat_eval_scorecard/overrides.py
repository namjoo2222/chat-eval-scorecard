"""Human review overrides.

An overrides file records a manual verdict (and a one-line rationale) for
items whose automatic verdict was reviewed by a person. Two shapes are
accepted::

    {"overrides": {"S05": {"verdict": "pass", "note": "..."}}}
    {"S05": {"verdict": "pass", "note": "..."}}

Only ``pass`` / ``partial`` / ``fail`` are valid verdicts.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import _yaml

VALID_VERDICTS = ("pass", "partial", "fail")

__all__ = ["load_overrides", "normalize_overrides", "VALID_VERDICTS"]


def normalize_overrides(raw: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, dict):
        raise ValueError("overrides must be a mapping of item id -> {verdict, note}")
    body = raw.get("overrides") if isinstance(raw.get("overrides"), dict) else raw
    out: dict[str, dict[str, Any]] = {}
    for item_id, val in body.items():
        if not isinstance(val, dict):
            continue
        verdict = val.get("verdict")
        if verdict not in VALID_VERDICTS:
            raise ValueError(f"override for {item_id}: invalid verdict {verdict!r}")
        out[str(item_id)] = {
            "verdict": verdict,
            "note": val.get("note") or "",
        }
    return out


def load_overrides(path: str | Path) -> dict[str, dict[str, Any]]:
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    raw = json.loads(text) if p.suffix.lower() == ".json" else _yaml.parse(text)
    return normalize_overrides(raw)
