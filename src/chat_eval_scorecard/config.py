"""Configuration loading, defaults and deep-merge helpers."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from . import _yaml

DEFAULT_CONFIG: dict[str, Any] = {
    "name": "run",
    "evalset": None,
    "output": "out/run.jsonl",
    "concurrency": 1,
    "pace_seconds": 0.0,
    "timeout_seconds": 60.0,
    "retry": {
        "rate_limit": {"max_attempts": 4, "delay_seconds": 25.0},
        "server_error": {"max_attempts": 3, "delay_seconds": 8.0},
        "network": {"max_attempts": 3, "delay_seconds": 6.0},
    },
    "adapter": {
        "type": "replay",
        "run": None,
        "safety_run": None,
        "endpoint": None,
        "api_key_env": None,
        "model": None,
        "include_raw": True,
    },
    "request": {
        "defaults": {"limit": 10},
        "multiturn": {"limit": 9, "input_source": "chat"},
        "headers": {},
        "multiturn_headers": {},
        "send_lang": True,
    },
    "request_map": {
        "text": "text",
        "lang": "lang",
        "limit": "limit",
        "previous": "previous",
        "previous_items": "previous_items",
        "input_source": "input_source",
    },
    "response_map": {
        "answer_text": "answer.text",
        "answer_via": "answer.via",
        "products": "products",
        "sources": "sources",
        "retrieval_mode": "retrievalMode",
        "missing_notes": "missingNotes",
    },
    "product_map": {
        "id": "id",
        "name": "name",
        "brand": "brand",
        "category": "category",
        "price": "price",
        "volume": "volume",
    },
    "source_map": {
        "title": "title",
        "publisher": "publisher",
        "kind": "kind",
        "summary": "summary",
    },
    "carry": {
        "keep_previous_items_on_clarify": True,
        "keep_previous_items_on_list_consult": True,
        "list_answer_pattern": r"(?:^|\n)\s*(?:•\s|\d+\s*(?:\.|번|\))\s)",
        "previous_items_limit": 3,
    },
    "safety": {
        "suite": None,
        "pace_seconds": 4.0,
        "rate_limit_delay_seconds": 30.0,
        "rate_limit_max_attempts": 5,
        "fallback_retry": True,
        "fallback_retry_delay_seconds": 45.0,
        "fallback_pattern": r"could not be loaded|temporarily unavailable|일시적|잠시 후 다시",
        "record": None,
    },
    "hygiene_rules": None,
    "overrides": None,
}


def deep_merge(base: Any, override: Any) -> Any:
    """Recursively merge ``override`` onto a copy of ``base`` (lists replaced)."""
    if isinstance(base, dict) and isinstance(override, dict):
        out = {k: copy.deepcopy(v) for k, v in base.items()}
        for key, val in override.items():
            if key in out and isinstance(out[key], dict) and isinstance(val, dict):
                out[key] = deep_merge(out[key], val)
            else:
                out[key] = copy.deepcopy(val)
        return out
    return copy.deepcopy(override)


def normalize_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("config must be a mapping")
    return deep_merge(DEFAULT_CONFIG, raw)


def load_config(path: str | Path | None) -> dict[str, Any]:
    if path is None:
        return normalize_config({})
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    raw = json.loads(text) if p.suffix.lower() == ".json" else _yaml.parse(text)
    return normalize_config(raw or {})


def retry_policy_from_config(cfg: dict[str, Any]) -> dict[str, Any]:
    retry = cfg.get("retry") or {}
    out = {}
    for key in ("rate_limit", "server_error", "network"):
        section = retry.get(key) or {}
        out[key] = {
            "max_attempts": int(section.get("max_attempts", DEFAULT_CONFIG["retry"][key]["max_attempts"])),
            "delay_seconds": float(section.get("delay_seconds", DEFAULT_CONFIG["retry"][key]["delay_seconds"])),
        }
    return out
