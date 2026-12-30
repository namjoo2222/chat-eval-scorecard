"""Replay adapter: serves recorded responses from one or more run JSONL files.

Used for offline analysis, tests and CI (no network at all).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .base import Adapter


def _load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return []
    out: list[dict[str, Any]] = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


class ReplayAdapter(Adapter):
    name = "replay"

    def __init__(self, run_paths: Iterable[str | Path]) -> None:
        self.records: dict[tuple[str, int], dict[str, Any]] = {}
        paths = [Path(p) for p in run_paths if p]
        if not paths:
            raise ValueError("replay adapter requires at least one run file")
        for path in paths:
            for rec in _load_jsonl(path):
                item_id = rec.get("itemId")
                if item_id is None:
                    continue
                step = int(rec.get("step", 1) or 1)
                if rec.get("status") == 200 and isinstance(rec.get("response"), dict):
                    self.records[(str(item_id), step)] = rec
                elif (str(item_id), step) not in self.records:
                    self.records[(str(item_id), step)] = rec

    def send(self, request, headers, timeout, item_id=None, step=1) -> dict[str, Any]:
        rec = self.records.get((str(item_id), int(step)))
        if rec is None:
            return {
                "status": 404,
                "headers": {},
                "response": {
                    "answer": {"text": "no recorded response", "via": "fallback"},
                    "products": [],
                    "sources": [],
                    "retrievalMode": None,
                    "missingNotes": ["no recorded response"],
                },
                "ms": 0,
            }
        return {
            "status": int(rec.get("status", 200)),
            "headers": dict(rec.get("responseHeaders") or {}),
            "response": rec.get("response"),
            "ms": rec.get("ms"),
        }
