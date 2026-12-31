"""Deterministic, zero-dependency TOML serializer for Harbor task.toml files."""

from __future__ import annotations

import json
import math
import re
from typing import Any

_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _fmt_key(key: str) -> str:
    if _BARE_KEY_RE.match(key):
        return key
    return json.dumps(str(key), ensure_ascii=False)


def _fmt_str(val: str) -> str:
    return json.dumps(val, ensure_ascii=False)


def _is_inline_table_value(val: Any) -> bool:
    return isinstance(val, dict)


def _fmt_value(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            raise ValueError(f"Non-finite float not allowed in TOML: {val!r}")
        return repr(val)
    if isinstance(val, str):
        return _fmt_str(val)
    if isinstance(val, (list, tuple)):
        items = [_fmt_value(item) for item in val if item is not None]
        return "[" + ", ".join(items) + "]"
    if isinstance(val, dict):
        pairs = [f"{_fmt_key(str(k))} = {_fmt_value(v)}" for k, v in val.items() if v is not None]
        return "{ " + ", ".join(pairs) + " }"
    raise TypeError(f"Unsupported TOML value type: {type(val).__name__}")


def _emit_table(
    lines: list[str],
    header: str | None,
    mapping: dict[str, Any],
    *,
    array_of_tables_keys: bool = True,
) -> None:
    scalars: list[tuple[str, Any]] = []
    subtables: list[tuple[str, dict[str, Any]]] = []
    table_arrays: list[tuple[str, list[dict[str, Any]]]] = []

    for key, val in mapping.items():
        if val is None:
            continue
        k = str(key)
        if isinstance(val, dict):
            if header is None and lines and any(ln.startswith("[[") for ln in reversed(lines) if ln.startswith("[")):
                scalars.append((k, val))
            elif val == {"__harbor_null__": True}:
                scalars.append((k, val))
            else:
                subtables.append((k, val))
        elif (
            array_of_tables_keys
            and isinstance(val, list)
            and val
            and all(isinstance(item, dict) for item in val)
        ):
            table_arrays.append((k, val))
        else:
            scalars.append((k, val))

    if header is not None:
        if lines and lines[-1] != "":
            lines.append("")
        lines.append(f"[{header}]")

    for k, v in scalars:
        lines.append(f"{_fmt_key(k)} = {_fmt_value(v)}")

    for k, sub in subtables:
        sub_header = f"{header}.{_fmt_key(k)}" if header else _fmt_key(k)
        _emit_table(lines, sub_header, sub, array_of_tables_keys=array_of_tables_keys)

    for k, items in table_arrays:
        arr_header = f"{header}.{_fmt_key(k)}" if header else _fmt_key(k)
        for item in items:
            if lines and lines[-1] != "":
                lines.append("")
            lines.append(f"[[{arr_header}]]")
            _emit_table(lines, None, item, array_of_tables_keys=False)


def dumps_toml(data: dict[str, Any]) -> str:
    """Serialize a mapping into canonical UTF-8 TOML text."""
    lines: list[str] = []
    _emit_table(lines, None, data)
    return "\n".join(lines) + "\n"
