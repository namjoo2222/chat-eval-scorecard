"""Tiny JSON Schema (draft 2020-12 subset) validator, stdlib only.

Supports the keywords used by the four schemas shipped in ``schema/``:
``$ref`` (local ``#/$defs/...``), ``type`` (string or list), ``enum``,
``const``, ``required``, ``properties``, ``additionalProperties``,
``items``, ``minItems``, ``maxItems``, ``minimum``, ``maximum``,
``minLength``, ``pattern``, ``anyOf`` and ``oneOf``.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

__all__ = ["validate", "validate_file", "SchemaError"]


class SchemaError(Exception):
    pass


_TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "boolean": bool,
    "null": type(None),
}


def _is_type(value: Any, name: str) -> bool:
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return (isinstance(value, (int, float)) and not isinstance(value, bool))
    py = _TYPES.get(name)
    if py is None:
        return True
    if py is not bool and isinstance(value, bool) and name != "boolean":
        return False
    return isinstance(value, py)


def _resolve(root: dict, ref: str, base_dir: Path | None = None) -> tuple[dict, dict, Path | None]:
    if not ref.startswith("#"):
        if base_dir is None:
            raise SchemaError(f"external $ref needs a base directory: {ref}")
        file_part, _, fragment = ref.partition("#")
        target_path = (base_dir / file_part).resolve()
        target = json.loads(target_path.read_text(encoding="utf-8"))
        if fragment:
            node: Any = target
            for part in fragment.lstrip("/").split("/"):
                part = part.replace("~1", "/").replace("~0", "~")
                if not isinstance(node, dict) or part not in node:
                    raise SchemaError(f"unresolvable $ref: {ref}")
                node = node[part]
            if not isinstance(node, dict):
                raise SchemaError(f"$ref does not point to a schema: {ref}")
            return node, target, target_path.parent
        return target, target, target_path.parent
    if not ref.startswith("#/"):
        return root, root, base_dir
    node = root
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or part not in node:
            raise SchemaError(f"unresolvable $ref: {ref}")
        node = node[part]
    if not isinstance(node, dict):
        raise SchemaError(f"$ref does not point to a schema: {ref}")
    return node, root, base_dir


def _validate(
    value: Any,
    schema: dict,
    root: dict,
    path: str,
    errors: list[str],
    base_dir: Path | None = None,
) -> None:
    if "$ref" in schema:
        resolved, new_root, new_base = _resolve(root, schema["$ref"], base_dir)
        _validate(value, resolved, new_root, path, errors, new_base)
        return
    if "type" in schema:
        types = schema["type"]
        if isinstance(types, str):
            types = [types]
        if not any(_is_type(value, t) for t in types):
            errors.append(f"{path}: expected type {types}, got {type(value).__name__}")
            return
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: expected const {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in enum {schema['enum']!r}")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: shorter than minLength {schema['minLength']}")
        if "pattern" in schema and re.search(schema["pattern"], value) is None:
            errors.append(f"{path}: does not match pattern {schema['pattern']!r}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: {value} < minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: {value} > maximum {schema['maximum']}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: fewer than minItems {schema['minItems']}")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: more than maxItems {schema['maxItems']}")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(value):
                _validate(item, item_schema, root, f"{path}[{idx}]", errors, base_dir)
    if isinstance(value, dict):
        for req in schema.get("required", []):
            if req not in value:
                errors.append(f"{path}: missing required property {req!r}")
        props = schema.get("properties", {})
        for key, sub in props.items():
            if key in value:
                _validate(value[key], sub, root, f"{path}.{key}", errors, base_dir)
        extra = schema.get("additionalProperties", True)
        if extra is not True:
            for key in value:
                if key in props:
                    continue
                if extra is False:
                    errors.append(f"{path}: unexpected property {key!r}")
                elif isinstance(extra, dict):
                    _validate(value[key], extra, root, f"{path}.{key}", errors, base_dir)
    if "anyOf" in schema:
        if not any(not _collect(value, sub, root, path, base_dir) for sub in schema["anyOf"]):
            errors.append(f"{path}: does not match anyOf")
    if "oneOf" in schema:
        matches = sum(1 for sub in schema["oneOf"] if not _collect(value, sub, root, path, base_dir))
        if matches != 1:
            errors.append(f"{path}: matched {matches} of oneOf (expected 1)")


def _collect(value: Any, schema: dict, root: dict, path: str, base_dir: Path | None = None) -> list[str]:
    errs: list[str] = []
    _validate(value, schema, root, path, errs, base_dir)
    return errs


def validate(instance: Any, schema: dict, base_dir: str | Path | None = None) -> list[str]:
    """Return a list of validation error strings (empty list = valid)."""
    errors: list[str] = []
    bd = Path(base_dir) if base_dir is not None else None
    _validate(instance, schema, schema, "$", errors, bd)
    return errors


def validate_file(instance: Any, schema_path: str | Path) -> list[str]:
    p = Path(schema_path)
    schema = json.loads(p.read_text(encoding="utf-8"))
    return validate(instance, schema, base_dir=p.parent)
