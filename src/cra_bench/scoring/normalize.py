"""Unified text, token, and keyboard shortcut normalization helpers.

Ensures deterministic scoring and live ground-truth matching stay resilient to
Unicode width variants (NFKC), full-width/half-width punctuation, stray
whitespace, casing differences, and macOS/Windows/Linux shortcut aliases.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

# Characters that NFKC alone does not fold into plain ASCII punctuation.
_PUNCT_TRANSLATION = str.maketrans(
    {
        "\u3002": ".",  # ideographic full stop
        "\u3001": ",",  # ideographic comma
        "\u300c": '"',  # left corner bracket
        "\u300d": '"',  # right corner bracket
        "\u300e": '"',  # left white corner bracket
        "\u300f": '"',  # right white corner bracket
        "\u3010": "[",  # left black lenticular bracket
        "\u3011": "]",  # right black lenticular bracket
        "\u300a": "<",  # left double angle bracket
        "\u300b": ">",  # right double angle bracket
        "\u3008": "<",  # left angle bracket
        "\u3009": ">",  # right angle bracket
        "\u2018": "'",  # left single quotation mark
        "\u2019": "'",  # right single quotation mark
        "\u201c": '"',  # left double quotation mark
        "\u201d": '"',  # right double quotation mark
        "\u2013": "-",  # en dash
        "\u2014": "-",  # em dash
        "\u2212": "-",  # minus sign
        "\u2010": "-",  # hyphen
        "\u2011": "-",  # non-breaking hyphen
        "\u00a0": " ",  # non-breaking space
        "\u3000": " ",  # ideographic space
        "\u2026": "...",  # horizontal ellipsis
    }
)

_WHITESPACE_RE = re.compile(r"\s+")
_TOKEN_SPLIT_RE = re.compile(r"[^\s,;:|/\\()\[\]{}<>\"']+")

# Canonical modifier symbols and names -> canonical lowercase token.
_MODIFIER_SYMBOLS: dict[str, str] = {
    "\u2318": "cmd",
    "\u2303": "ctrl",
    "\u2325": "alt",
    "\u21e7": "shift",
}

_MODIFIER_ALIASES: dict[str, str] = {
    "\u2318": "cmd",
    "cmd": "cmd",
    "command": "cmd",
    "meta": "cmd",
    "super": "cmd",
    "\u2303": "ctrl",
    "ctrl": "ctrl",
    "control": "ctrl",
    "ctl": "ctrl",
    "\u2325": "alt",
    "opt": "alt",
    "option": "alt",
    "alt": "alt",
    "\u21e7": "shift",
    "shift": "shift",
}

_KEY_ALIASES: dict[str, str] = {
    "esc": "escape",
    "return": "enter",
    "ret": "enter",
    "del": "delete",
    "bs": "backspace",
    "spacebar": "space",
    " ": "space",
}

_MODIFIER_SYMBOL_RE = re.compile(r"([\u2318\u2303\u2325\u21e7])")


def normalize_text(s: Any, *, casefold: bool = True) -> str:
    """Normalize text with Unicode NFKC, punctuation folding, whitespace collapse, and casefold."""
    if s is None:
        return ""
    text = str(s)
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(_PUNCT_TRANSLATION)
    text = _WHITESPACE_RE.sub(" ", text).strip()
    if casefold:
        text = text.casefold()
    return text


def normalize_tokens(s: Any) -> list[str]:
    """Normalize text and split into non-empty canonical tokens.

    Preserves dotted identifiers/versions (e.g. ``3.13.4``, ``asyncio.run``, ``.vue``).
    """
    norm = normalize_text(s, casefold=True)
    if not norm:
        return []
    tokens: list[str] = []
    for raw in _TOKEN_SPLIT_RE.findall(norm):
        tok = raw.rstrip(".!?").lstrip("!?")
        if tok:
            tokens.append(tok)
    return tokens


def normalize_shortcut(s: Any) -> str:
    """Canonicalize keyboard shortcuts to sorted modifier combos joined with ``+``.

    Examples:
    - ``"⌘⇧K"`` -> ``"cmd+shift+k"``
    - ``"Command + Shift + k"`` -> ``"cmd+shift+k"``
    - ``"⌃⌥Delete"`` -> ``"alt+ctrl+delete"``
    - ``"Option+Control+Shift+Command+p"`` -> ``"alt+cmd+ctrl+shift+p"``
    """
    if s is None:
        return ""
    raw = str(s)
    if not raw.strip():
        return ""

    # Preserve standalone symbol modifiers before NFKC/space collapsing.
    expanded = _MODIFIER_SYMBOL_RE.sub(lambda m: f" {_MODIFIER_SYMBOLS[m.group(1)]}+ ", raw)
    norm = normalize_text(expanded, casefold=True)
    if not norm:
        return ""

    # Handle bare space-only key literal (rare) or split on '+'/'-'.
    parts: list[str] = []
    for segment in re.split(r"\s*\+\s*", norm):
        seg = segment.strip()
        if not seg:
            continue
        # Also split hyphenated combos like "Ctrl-Shift-P", while keeping literal "-" key.
        if "-" in seg and len(seg) > 1:
            subparts = [p.strip() for p in seg.split("-") if p.strip()]
            if subparts and all(p in _MODIFIER_ALIASES for p in subparts[:-1]):
                parts.extend(subparts)
                continue
        if " " in seg:
            subparts = [p.strip() for p in seg.split(" ") if p.strip()]
            if len(subparts) > 1 and all(p in _MODIFIER_ALIASES for p in subparts[:-1]):
                parts.extend(subparts)
                continue
        parts.append(seg)

    modifiers: set[str] = set()
    keys: list[str] = []
    for part in parts:
        mod = _MODIFIER_ALIASES.get(part)
        if mod is not None:
            modifiers.add(mod)
            continue
        key = _KEY_ALIASES.get(part, part)
        keys.append(key)

    return "+".join([*sorted(modifiers), *keys])
