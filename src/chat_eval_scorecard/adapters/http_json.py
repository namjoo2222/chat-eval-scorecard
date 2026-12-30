"""Generic JSON-over-HTTP adapter with configurable request/response field maps."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from .base import Adapter, AdapterNetworkError, map_request, normalize_response


class HttpJsonAdapter(Adapter):
    name = "http_json"

    def __init__(
        self,
        endpoint: str,
        request_map: dict[str, str],
        response_map: dict[str, str],
        product_map: dict[str, str],
        source_map: dict[str, str],
        include_raw: bool = True,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        if not endpoint:
            raise ValueError("http_json adapter requires an endpoint")
        self.endpoint = endpoint
        self.request_map = request_map
        self.response_map = response_map
        self.product_map = product_map
        self.source_map = source_map
        self.include_raw = include_raw
        self.extra_headers = extra_headers or {}

    def send(self, request, headers, timeout, item_id=None, step=1) -> dict[str, Any]:
        payload = map_request(request, self.request_map)
        wire_headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            **self.extra_headers,
            **(headers or {}),
        }
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.endpoint, data=data, method="POST", headers=wire_headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:
                status = int(getattr(res, "status", 200))
                resp_headers = {k: v for k, v in res.headers.items()}
                body = res.read().decode("utf-8", "replace")
                raw = _decode_json(body)
                return {
                    "status": status,
                    "headers": resp_headers,
                    "response": normalize_response(
                        raw, self.response_map, self.product_map, self.source_map, self.include_raw
                    ),
                }
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            resp_headers = {k: v for k, v in (exc.headers or {}).items()}
            try:
                body = exc.read().decode("utf-8", "replace")
            except Exception:
                body = ""
            raw = _decode_json(body)
            response = None
            if isinstance(raw, dict):
                response = normalize_response(
                    raw, self.response_map, self.product_map, self.source_map, self.include_raw
                )
            return {"status": status, "headers": resp_headers, "response": response}
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise AdapterNetworkError(f"{type(exc).__name__}: {exc}") from exc


def _decode_json(body: str) -> Any:
    if not body:
        return None
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return {"__raw": body[:1000]}
