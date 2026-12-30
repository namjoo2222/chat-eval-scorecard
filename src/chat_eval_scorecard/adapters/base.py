"""Adapter base class, request mapping and response normalization helpers."""
from __future__ import annotations

import re
from typing import Any

__all__ = [
    "Adapter",
    "AdapterNetworkError",
    "get_path",
    "map_request",
    "normalize_response",
    "to_number",
]


class AdapterNetworkError(Exception):
    """Raised by adapters for transport-level failures (retried by the runner)."""


class Adapter:
    """Base adapter. Subclasses implement :meth:`send`.

    ``send`` returns a mapping with keys:

    * ``status`` (int) - HTTP-like status (0 when there is no status)
    * ``headers`` (dict) - response headers
    * ``response`` (dict | None) - normalized response (see
      ``schema/response.schema.json``)
    * ``ms`` (int, optional) - an override for the measured latency
      (used by the replay adapter so replayed runs keep their recorded
      latency statistics)
    """

    name = "base"

    def send(
        self,
        request: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
        item_id: str | None = None,
        step: int = 1,
    ) -> dict[str, Any]:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self) -> None:
        return None


_INDEX_RE = re.compile(r"^([^\[\]]+)(?:\[(\d+)\])?$")


def get_path(obj: Any, path: str | None, default: Any = None) -> Any:
    """Read a dotted path such as ``answer.text`` or ``data[0].name``."""
    if path is None or path == "":
        return default
    if path in ("@", "$"):
        return obj
    cur = obj
    for part in path.split("."):
        m = _INDEX_RE.match(part)
        if not m:
            return default
        key, idx = m.group(1), m.group(2)
        if not isinstance(cur, dict) or key not in cur:
            return default
        cur = cur[key]
        if idx is not None:
            if not isinstance(cur, list) or int(idx) >= len(cur):
                return default
            cur = cur[int(idx)]
    return default if cur is None and default is not None else cur


def to_number(value: Any) -> float | int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        cleaned = value.replace(",", "").strip()
        if re.fullmatch(r"-?\d+", cleaned):
            return int(cleaned)
        if re.fullmatch(r"-?\d+\.\d+", cleaned):
            return float(cleaned)
    return None


def map_request(request: dict[str, Any], request_map: dict[str, str]) -> dict[str, Any]:
    """Rename canonical request keys to the wire names given by ``request_map``."""
    out: dict[str, Any] = {}
    for key, value in request.items():
        wire = request_map.get(key)
        if wire is None or wire == "":
            continue
        out[wire] = value
    return out


def normalize_response(
    raw: Any,
    response_map: dict[str, str],
    product_map: dict[str, str],
    source_map: dict[str, str],
    include_raw: bool = True,
) -> dict[str, Any]:
    """Map an arbitrary JSON response into the normalized response shape."""
    if not isinstance(raw, dict):
        raw = {}
    answer_text = get_path(raw, response_map.get("answer_text"), "")
    answer_via = get_path(raw, response_map.get("answer_via"))
    raw_products = get_path(raw, response_map.get("products"), []) or []
    raw_sources = get_path(raw, response_map.get("sources"), []) or []
    mode = get_path(raw, response_map.get("retrieval_mode"))
    missing = get_path(raw, response_map.get("missing_notes"), []) or []

    products: list[dict[str, Any]] = []
    if isinstance(raw_products, list):
        for p in raw_products:
            if not isinstance(p, dict):
                continue
            item = {}
            for canon, wire_path in product_map.items():
                val = get_path(p, wire_path)
                if canon == "price":
                    val = to_number(val)
                item[canon] = val
            products.append(item)

    sources: list[dict[str, Any]] = []
    if isinstance(raw_sources, list):
        for s in raw_sources:
            if not isinstance(s, dict):
                continue
            item = {}
            for canon, wire_path in source_map.items():
                val = get_path(s, wire_path)
                if canon == "summary" and val is None:
                    val = get_path(s, "summary", "")
                item[canon] = None if val is None else val
            sources.append(item)

    if not isinstance(missing, list):
        missing = [str(missing)] if missing else []
    out: dict[str, Any] = {
        "answer": {"text": "" if answer_text is None else str(answer_text), "via": answer_via},
        "products": products,
        "sources": sources,
        "retrievalMode": mode,
        "missingNotes": [str(m) for m in missing],
    }
    if include_raw:
        out["raw"] = raw
    return out
