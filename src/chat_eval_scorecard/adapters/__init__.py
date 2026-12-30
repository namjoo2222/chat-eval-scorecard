"""Adapters: turn normalized requests into target calls and normalize responses."""
from __future__ import annotations

from typing import Any

from .base import Adapter, AdapterNetworkError, map_request, normalize_response
from .http_json import HttpJsonAdapter
from .openai_chat import OpenAIChatAdapter
from .replay import ReplayAdapter

__all__ = [
    "Adapter",
    "AdapterNetworkError",
    "ReplayAdapter",
    "HttpJsonAdapter",
    "OpenAIChatAdapter",
    "build_adapter",
]


def build_adapter(cfg: dict[str, Any], for_safety: bool = False) -> Adapter:
    """Build the adapter described by the ``adapter`` section of a config."""
    a = cfg.get("adapter") or {}
    kind = (a.get("type") or "replay").lower()
    if kind == "replay":
        paths: list[str] = []
        if for_safety:
            if a.get("safety_run"):
                paths.append(a["safety_run"])
        else:
            if a.get("run"):
                paths.append(a["run"])
        if not paths:
            # fall back to whichever file is configured
            for key in ("run", "safety_run"):
                if a.get(key):
                    paths.append(a[key])
        return ReplayAdapter(paths)
    if kind == "http_json":
        return HttpJsonAdapter(
            endpoint=a.get("endpoint") or "",
            request_map=cfg.get("request_map") or {},
            response_map=cfg.get("response_map") or {},
            product_map=cfg.get("product_map") or {},
            source_map=cfg.get("source_map") or {},
            include_raw=bool(a.get("include_raw", True)),
        )
    if kind == "openai_chat":
        return OpenAIChatAdapter(
            endpoint=a.get("endpoint") or "",
            model=a.get("model") or "",
            system_prompt=a.get("system_prompt"),
            api_key_env=a.get("api_key_env"),
            include_raw=bool(a.get("include_raw", False)),
        )
    raise ValueError(f"unknown adapter type: {kind!r}")
