"""A small, dependency-free YAML subset parser.

Supported constructs (enough for evalset configs, hygiene rule files and
safety suites):

* block mappings and block sequences (indentation based)
* compact mappings inside sequence items (``- key: value``)
* flow sequences ``[a, b]`` and flow mappings ``{a: 1}``
* single and double quoted scalars, booleans, null, integers, floats
* ``#`` comments outside quotes

Anything outside this subset raises :class:`YamlError` instead of being
silently misread. JSON documents are also accepted (``json.loads`` first).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

__all__ = ["YamlError", "parse", "load_file"]


class YamlError(ValueError):
    pass


_INT_RE = re.compile(r"[-+]?\d+$")
_FLOAT_RE = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+)(?:[eE][-+]?\d+)?$")


def _strip_comment(line: str) -> str:
    out: list[str] = []
    quote: str | None = None
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if quote:
            out.append(ch)
            if quote == "'":
                if ch == "'":
                    if i + 1 < n and line[i + 1] == "'":
                        out.append("'")
                        i += 2
                        continue
                    quote = None
            else:  # double quote
                if ch == "\\" and i + 1 < n:
                    out.append(line[i + 1])
                    i += 2
                    continue
                if ch == '"':
                    quote = None
        else:
            if ch in ("'", '"'):
                quote = ch
                out.append(ch)
            elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
                break
            else:
                out.append(ch)
        i += 1
    return "".join(out)


def _plain_scalar(token: str) -> Any:
    s = token.strip()
    if s == "":
        return None
    low = s.lower()
    if low in ("true", "false"):
        return low == "true"
    if low in ("null", "~"):
        return None
    if _INT_RE.match(s):
        try:
            return int(s)
        except ValueError:
            return s
    if _FLOAT_RE.match(s):
        try:
            return float(s)
        except ValueError:
            return s
    return s


def _unquote_double(inner: str) -> str:
    try:
        return json.loads('"' + inner + '"')
    except Exception:
        return (
            inner.replace('\\"', '"')
            .replace("\\n", "\n")
            .replace("\\t", "\t")
            .replace("\\\\", "\\")
        )


class _FlowParser:
    """Recursive descent parser for one flow value (list/dict/scalar)."""

    def __init__(self, text: str) -> None:
        self.s = text
        self.i = 0
        self.n = len(text)

    def parse(self) -> Any:
        value = self._value()
        self._ws()
        if self.i != self.n:
            raise YamlError(f"unexpected trailing content in flow value: {self.s!r}")
        return value

    def _ws(self) -> None:
        while self.i < self.n and self.s[self.i] in " \t":
            self.i += 1

    def _value(self) -> Any:
        self._ws()
        if self.i >= self.n:
            return None
        c = self.s[self.i]
        if c == "[":
            return self._list()
        if c == "{":
            return self._dict()
        if c in ("'", '"'):
            return self._quoted()
        token = self._bare(",]}")
        return _plain_scalar(token)

    def _bare(self, stops: str) -> str:
        start = self.i
        while self.i < self.n and self.s[self.i] not in stops:
            self.i += 1
        return self.s[start : self.i]

    def _quoted(self) -> str:
        q = self.s[self.i]
        self.i += 1
        start = self.i
        buf: list[str] = []
        while self.i < self.n:
            ch = self.s[self.i]
            if q == "'":
                if ch == "'":
                    if self.i + 1 < self.n and self.s[self.i + 1] == "'":
                        buf.append("'")
                        self.i += 2
                        continue
                    self.i += 1
                    return "".join(buf)
                buf.append(ch)
                self.i += 1
            else:
                if ch == "\\" and self.i + 1 < self.n:
                    buf.append(ch)
                    buf.append(self.s[self.i + 1])
                    self.i += 2
                    continue
                if ch == '"':
                    self.i += 1
                    return _unquote_double("".join(buf))
                buf.append(ch)
                self.i += 1
        raise YamlError(f"unterminated string (started at {start}) in {self.s!r}")

    def _list(self) -> list[Any]:
        self.i += 1  # '['
        out: list[Any] = []
        self._ws()
        if self.i < self.n and self.s[self.i] == "]":
            self.i += 1
            return out
        while True:
            out.append(self._value())
            self._ws()
            if self.i >= self.n:
                raise YamlError(f"unterminated flow sequence: {self.s!r}")
            ch = self.s[self.i]
            if ch == ",":
                self.i += 1
                self._ws()
                if self.i < self.n and self.s[self.i] == "]":
                    self.i += 1
                    return out
                continue
            if ch == "]":
                self.i += 1
                return out
            raise YamlError(f"expected ',' or ']' in flow sequence: {self.s!r}")

    def _dict(self) -> dict[str, Any]:
        self.i += 1  # '{'
        out: dict[str, Any] = {}
        self._ws()
        if self.i < self.n and self.s[self.i] == "}":
            self.i += 1
            return out
        while True:
            self._ws()
            if self.i < self.n and self.s[self.i] in ("'", '"'):
                key = self._quoted()
            else:
                key = self._bare(":,}").strip()
            self._ws()
            if self.i >= self.n or self.s[self.i] != ":":
                raise YamlError(f"expected ':' in flow mapping: {self.s!r}")
            self.i += 1
            out[str(key)] = self._value()
            self._ws()
            if self.i >= self.n:
                raise YamlError(f"unterminated flow mapping: {self.s!r}")
            ch = self.s[self.i]
            if ch == ",":
                self.i += 1
                self._ws()
                if self.i < self.n and self.s[self.i] == "}":
                    self.i += 1
                    return out
                continue
            if ch == "}":
                self.i += 1
                return out
            raise YamlError(f"expected ',' or '}}' in flow mapping: {self.s!r}")


def _parse_scalar(text: str) -> Any:
    s = text.strip()
    if s == "":
        return None
    if s[0] == "'" and len(s) >= 2 and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    if s[0] == '"' and len(s) >= 2 and s[-1] == '"':
        return _unquote_double(s[1:-1])
    if s[0] in "[{":
        return _FlowParser(s).parse()
    return _plain_scalar(s)


def _split_key(content: str) -> tuple[str, str] | None:
    """Split ``key: rest`` at the first unquoted colon followed by space/EOL."""
    quote: str | None = None
    i = 0
    n = len(content)
    while i < n:
        ch = content[i]
        if quote:
            if quote == "'" and ch == "'":
                if i + 1 < n and content[i + 1] == "'":
                    i += 2
                    continue
                quote = None
            elif quote == '"' and ch == "\\":
                i += 2
                continue
            elif quote == '"' and ch == '"':
                quote = None
        else:
            if ch in ("'", '"'):
                quote = ch
            elif ch == ":" and (i + 1 == n or content[i + 1] in " \t"):
                key = content[:i].strip()
                if key == "":
                    return None
                if len(key) >= 2 and key[0] == key[-1] and key[0] in ("'", '"'):
                    key = key[1:-1]
                return key, content[i + 1 :].strip()
        i += 1
    return None


class _BlockParser:
    def __init__(self, lines: list[tuple[int, str]]) -> None:
        self.lines = lines

    def parse(self) -> Any:
        if not self.lines:
            return None
        value, idx = self._node(0, self.lines[0][0])
        if idx != len(self.lines):
            raise YamlError(f"could not parse line {idx + 1}: {self.lines[idx][1]!r}")
        return value

    def _node(self, i: int, indent: int) -> tuple[Any, int]:
        _, content = self.lines[i]
        if content == "-" or content.startswith("- "):
            return self._seq(i, indent)
        return self._map(i, indent)

    def _map(self, i: int, indent: int) -> tuple[dict[str, Any], int]:
        out: dict[str, Any] = {}
        n = len(self.lines)
        while i < n:
            ind, content = self.lines[i]
            if ind < indent:
                break
            if ind > indent:
                raise YamlError(f"unexpected indentation at line {i + 1}: {content!r}")
            if content == "-" or content.startswith("- "):
                break
            split = _split_key(content)
            if split is None:
                raise YamlError(f"expected 'key: value' at line {i + 1}: {content!r}")
            key, rest = split
            i += 1
            if rest == "":
                if i < n and self.lines[i][0] > indent:
                    value, i = self._node(i, self.lines[i][0])
                else:
                    value = None
            else:
                value = _parse_scalar(rest)
            out[key] = value
        return out, i

    def _seq(self, i: int, indent: int) -> tuple[list[Any], int]:
        out: list[Any] = []
        n = len(self.lines)
        while i < n:
            ind, content = self.lines[i]
            if ind < indent:
                break
            if ind != indent or not (content == "-" or content.startswith("- ")):
                break
            rest = content[1:].lstrip(" ")
            if rest == "":
                i += 1
                if i < n and self.lines[i][0] > indent:
                    value, i = self._node(i, self.lines[i][0])
                else:
                    value = None
            elif (content == "-" or content.startswith("- ")) and _split_key(rest) is not None:
                # compact mapping: "- key: value" followed by aligned keys
                new_indent = indent + 2
                self.lines[i] = (new_indent, rest)
                value, i = self._map(i, new_indent)
            else:
                value = _parse_scalar(rest)
                i += 1
            out.append(value)
        return out, i


def parse(text: str) -> Any:
    """Parse a YAML document (subset) or JSON document."""

    if not isinstance(text, str):
        raise YamlError("YAML text must be a string")
    stripped = text.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
    lines: list[tuple[int, str]] = []
    for raw_no, raw in enumerate(text.splitlines(), start=1):
        cleaned = _strip_comment(raw).rstrip()
        if not cleaned.strip():
            continue
        body = cleaned.lstrip(" ")
        if body in ("---", "..."):
            continue
        if "\t" in cleaned[: len(cleaned) - len(cleaned.lstrip())]:
            raise YamlError(f"tab indentation is not supported (line {raw_no})")
        indent = len(cleaned) - len(body)
        lines.append((indent, body))
    if not lines:
        return None
    return _BlockParser(lines).parse()


def load_file(path: str | Path) -> Any:
    p = Path(path)
    return parse(p.read_text(encoding="utf-8"))
