"""Reference adapter for a standard Chat Completions style JSON endpoint.

The adapter is provider-agnostic: point ``endpoint`` at any
``/v1/chat/completions`` compatible server and set ``model``. The API key is
read from an environment variable named by ``api_key_env`` - never store
keys in configuration files or run records.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

from .base import Adapter, AdapterNetworkError, get_path


class OpenAIChatAdapter(Adapter):
    name = "openai_chat"

    def __init__(
        self,
        endpoint: str,
        model: str,
        system_prompt: str | None = None,
        api_key_env: str | None = None,
        include_raw: bool = False,
    ) -> None:
        if not endpoint or not model:
            raise ValueError("openai_chat adapter requires endpoint and model")
        self.endpoint = endpoint
        self.model = model
        self.system_prompt = system_prompt
        self.api_key_env = api_key_env
        self.include_raw = include_raw

    def send(self, request, headers, timeout, item_id=None, step=1) -> dict[str, Any]:
        user_text = str(request.get("text") or "")
        previous = request.get("previous")
        if previous:
            user_text = f"{previous}\n{user_text}"
        messages = []
        if self.system_prompt:
            messages.append({"role": "system", "content": self.system_prompt})
        messages.append({"role": "user", "content": user_text})
        payload = {"model": self.model, "messages": messages}
        wire_headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key_env:
            token = os.environ.get(self.api_key_env)
            if token:
                wire_headers["Authorization"] = f"Bearer {token}"
        wire_headers.update(headers or {})
        req = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers=wire_headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:
                status = int(getattr(res, "status", 200))
                resp_headers = {k: v for k, v in res.headers.items()}
                raw = json.loads(res.read().decode("utf-8", "replace") or "{}")
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            resp_headers = {k: v for k, v in (exc.headers or {}).items()}
            body = exc.read().decode("utf-8", "replace") if exc.fp else ""
            try:
                raw = json.loads(body) if body else {}
            except json.JSONDecodeError:
                raw = {"__raw": body[:1000]}
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise AdapterNetworkError(f"{type(exc).__name__}: {exc}") from exc
        text = get_path(raw, "choices[0].message.content", "") or ""
        response: dict[str, Any] = {
            "answer": {"text": str(text), "via": "llm"},
            "products": [],
            "sources": [],
            "retrievalMode": None,
            "missingNotes": [],
        }
        if self.include_raw:
            response["raw"] = raw
        return {"status": status, "headers": resp_headers, "response": response}
