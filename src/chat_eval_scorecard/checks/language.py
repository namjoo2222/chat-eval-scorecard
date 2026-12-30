"""Language residue check.

For any item whose ``language`` is not ``ko``, a Korean (Hangul) character in
the answer text is flagged as ``hangul_residue_answer`` (P1).
"""
from __future__ import annotations

import re
from typing import Any

from .common import flag

HANGUL_RE = re.compile(r"[\uac00-\ud7a3]")


def evaluate(ctx: dict[str, Any]) -> list[dict[str, str]]:
    language = str(ctx.get("language") or "ko").lower()
    if language.startswith("ko"):
        return []
    response = ctx["response"] or {}
    text = str((response.get("answer") or {}).get("text") or "")
    options = ctx.get("options") or {}
    pattern = options.get("residue_pattern") or r"[\uac00-\ud7a3]"
    if re.search(pattern, text):
        return [flag("hangul_residue_answer", "P1", f"language={language}")]
    return []
