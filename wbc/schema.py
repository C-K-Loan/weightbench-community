"""Tiny JSON Schema validator for the subset wbc and package B use.

Supported keywords: type (string or list), required, properties, additionalProperties (bool or schema),
enum, pattern (re.search), maxLength, items. Nothing else is read; a schema that uses another keyword
is a programming error and is not silently accepted (it raises SchemaError at load time).
Schemas live in the repo's schemas/ folder: <name>.schema.json.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schemas"
SUPPORTED = {"$schema", "$id", "$comment", "title", "description", "type", "required", "properties",
             "additionalProperties", "enum", "pattern", "maxLength", "items"}
_TYPES = {"string", "integer", "number", "boolean", "null", "object", "array"}


class SchemaError(Exception):
    pass


def _type_ok(obj, name: str) -> bool:
    if name == "string":
        return isinstance(obj, str)
    if name == "integer":
        return isinstance(obj, int) and not isinstance(obj, bool)
    if name == "number":
        return isinstance(obj, (int, float)) and not isinstance(obj, bool)
    if name == "boolean":
        return isinstance(obj, bool)
    if name == "null":
        return obj is None
    if name == "object":
        return isinstance(obj, dict)
    if name == "array":
        return isinstance(obj, list)
    raise SchemaError(f"unknown type {name!r}")


def _walk_schema(schema, where="schema") -> None:
    if not isinstance(schema, dict):
        return
    for key in schema:
        if key not in SUPPORTED:
            raise SchemaError(f"{where}: keyword {key!r} is not supported by wbc.schema")
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        for n in names:
            if n not in _TYPES:
                raise SchemaError(f"{where}: bad type {n!r}")
    for k, v in schema.get("properties", {}).items():
        _walk_schema(v, f"{where}.{k}")
    ap = schema.get("additionalProperties")
    if isinstance(ap, dict):
        _walk_schema(ap, f"{where}.*")
    if isinstance(schema.get("items"), dict):
        _walk_schema(schema["items"], f"{where}[]")


def validate(obj, schema: dict, path: str = "$") -> list[str]:
    """Return a list of human-readable errors; an empty list means valid."""
    _walk_schema(schema, path)
    errors: list[str] = []
    _validate(obj, schema, path, errors)
    return errors


def _validate(obj, schema: dict, path: str, errors: list[str]) -> None:
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(obj, n) for n in names):
            errors.append(f"{path}: expected {' or '.join(names)}, got {type(obj).__name__}")
            return
    if "enum" in schema and obj not in schema["enum"]:
        errors.append(f"{path}: {obj!r} is not one of {schema['enum']}")
    if isinstance(obj, str):
        if "pattern" in schema and not re.search(schema["pattern"], obj):
            errors.append(f"{path}: {obj!r} does not match {schema['pattern']}")
        if "maxLength" in schema and len(obj) > schema["maxLength"]:
            errors.append(f"{path}: longer than {schema['maxLength']} characters")
    if isinstance(obj, dict):
        for key in schema.get("required", []):
            if key not in obj:
                errors.append(f"{path}: missing required key {key!r}")
        props = schema.get("properties", {})
        ap = schema.get("additionalProperties", True)
        for key, value in obj.items():
            sub = f"{path}.{key}"
            if key in props:
                _validate(value, props[key], sub, errors)
            elif ap is False:
                errors.append(f"{sub}: key not allowed")
            elif isinstance(ap, dict):
                _validate(value, ap, sub, errors)
    if isinstance(obj, list) and isinstance(schema.get("items"), dict):
        for i, value in enumerate(obj):
            _validate(value, schema["items"], f"{path}[{i}]", errors)


def load_schema(name: str) -> dict:
    """Load schemas/<name>.schema.json from the repo."""
    path = SCHEMA_DIR / f"{name}.schema.json"
    data = json.loads(path.read_text())
    _walk_schema(data, name)
    return data


def check_file(obj, name: str) -> list[str]:
    return validate(obj, load_schema(name))
