"""Blind-test evidence bundler and contender-fingerprint sanitizer.

Transforms raw heterogeneous contender traces into a blinded, abstract-verb evidence
package bounded to 4,000-8,000 tokens for Track B LLM-as-a-Judge evaluation:
- Canonical abstract verbs:
  ``NAVIGATE``, ``CLICK``, ``TYPE``, ``SNAPSHOT``, ``CODE_EXEC``, ``SHELL``,
  ``SCREENSHOT``, ``WAIT``.
- Strips contender names, MCP prefixes, CLI binary names, and tool-shell wrapper fields
  (``changes``, ``sideEffects``, ``unknownOutcomes``, ``_meta``, YAML headers).
- Preserves FULL source code snippets for ALL 6 code-execution tool categories:
  1. ``bash`` (shell)
  2. ``page_evaluate``
  3. ``browser_repl``
  4. ``browser_exec``
  5. ``browser_run_code``
  6. ``ardia repl``
- Packs 1-3 key screenshot paths as needed while keeping total bundle size within 4k-8k tokens.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


ABSTRACT_VERBS: tuple[str, ...] = (
    "NAVIGATE",
    "CLICK",
    "TYPE",
    "SNAPSHOT",
    "CODE_EXEC",
    "SHELL",
    "SCREENSHOT",
    "WAIT",
)

# All 6 code-execution tool categories (normalized names & aliases)
CODE_EXEC_CATEGORIES: dict[str, tuple[str, str]] = {
    # tool_key -> (canonical_verb, language_hint)
    "bash": ("SHELL", "sh"),
    "shell": ("SHELL", "sh"),
    "exec_command": ("SHELL", "sh"),
    "run_command": ("SHELL", "sh"),
    "page_evaluate": ("CODE_EXEC", "js"),
    "browser_evaluate": ("CODE_EXEC", "js"),
    "evaluate_script": ("CODE_EXEC", "js"),
    "eval": ("CODE_EXEC", "js"),
    "browser_repl": ("CODE_EXEC", "js"),
    "browser_exec": ("CODE_EXEC", "python"),
    "browser_run_code": ("CODE_EXEC", "js"),
    "browser_run_code_unsafe": ("CODE_EXEC", "js"),
    "ardia_repl": ("CODE_EXEC", "js"),
}

# Wrapper/fingerprint fields stripped before blinding
_FINGERPRINT_KEYS = frozenset({
    "contender",
    "contender_id",
    "contender_tier",
    "changes",
    "sideEffects",
    "unknownOutcomes",
    "_meta",
    "craSession",
    "snapshotId",
    "mcp_server",
    "server_name",
    "driver",
    "binary",
    "raw_tool_name",
})

# Contender names & tool prefixes scrubbed from text (all 10 canonical IDs + CLI/brand/MCP tokens)
_CONTENDER_FINGERPRINT_RE = re.compile(
    r"\b(?:"
    r"cra_mcp_std|cra_mcp_repl|cra_cli_std|cra_cli_repl"
    r"|playwright_mcp_std|chrome_devtools_mcp_std|browser_use_mcp_repl|agent_browser_std"
    r"|ardia_repl|egolite_repl"
    r"|playwright|chrome-devtools|browser-use|agent-browser|ardia|ego-browser|bmcp"
    r"|mcp__[a-z0-9_]+__"
    r"|CraPluginHost|CRA_DATA_DIR|CRA_COMPACT|BU_CDP_WS|BU_NAME|BH_HOME|BH_RUNTIME_DIR"
    r"|BROWSER_USE_(?:HOME|HEADLESS|USER_DATA_DIR|CHROME_CDP|DISABLE_CDP_ATTACH)"
    r")\b",
    re.IGNORECASE,
)

# CLI binary invocations inside SHELL / CODE_EXEC blocks (P1-10)
_CODE_BLOCK_CLI_RE = re.compile(
    r"(^|[;&|\n]\s*|\$\(\s*)"
    r"((?:env\s+)?(?:[A-Za-z_][A-Za-z0-9_]*=(?:'[^']*'|\"[^\"]*\"|\S+)\s+)*)"
    r"(?:uvx\s+(?:--from\s+\S+\s+)?)?"
    r"(?:[A-Za-z0-9_./-]+/)?"
    r"(?:cra|ardia|ego-browser|agent-browser|browser-use|bmcp)"
    r"(?=\s|$)",
    re.IGNORECASE | re.MULTILINE,
)

# Tool object/namespace brand identifiers inside CODE_EXEC / SHELL blocks (P1-10)
_CODE_BLOCK_OBJECT_RE = re.compile(
    r"\b(?:cra|ardia|egolite_repl|playwright)(?=\s*\.)",
    re.IGNORECASE,
)

# Redact accidental home paths or API keys from evidence
_SECRET_OR_PATH_RE = re.compile(
    r"(?:"
    r"/Users/[A-Za-z0-9._-]+(?:/[^\s\"'`<>]+)?"
    r"|/home/[A-Za-z0-9._-]+(?:/[^\s\"'`<>]+)?"
    r"|C:\\\\Users\\\\[A-Za-z0-9._-]+"
    r"|sk-[A-Za-z0-9_-]{16,}"
    r"|ghp_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r")",
)

# Keywords preserved verbatim when compressing extremely long scripts
_SENSITIVE_CODE_LINE_RE = re.compile(
    r"(?:fetch|XMLHttpRequest|requests\.|urllib|httpx|curl|wget|localStorage|sessionStorage|cookie|indexedDB|__react|__vue__|dispatch|innerHTML|outerHTML|pushState|replaceState|reset|check|finish|click\(|dispatchEvent|submit\(|eval\()",
    re.IGNORECASE,
)


def estimate_tokens(data: Any) -> int:
    """Fast deterministic token estimator (~3.8 chars per token for mixed JSON/code/CJK)."""
    if isinstance(data, str):
        text = data
    else:
        text = json.dumps(data, ensure_ascii=False)
    # Count CJK characters ~1.5 tokens each, ASCII ~0.27 tokens per char
    cjk_chars = len(re.findall(r"[\u4e00-\u9fff]", text))
    other_chars = len(text) - cjk_chars
    return max(1, int(cjk_chars * 1.5 + other_chars / 3.8))


def sanitize_blind_text(text: str) -> str:
    """Scrub contender identities, tool shell prefixes, paths, and credentials."""
    if not text:
        return ""
    cleaned = _SECRET_OR_PATH_RE.sub("[REDACTED_PATH_OR_SECRET]", text)
    cleaned = _CONTENDER_FINGERPRINT_RE.sub("<BROWSER_TOOL>", cleaned)
    # Strip Playwright YAML tree wrapper headers like "### Page state" or "```yaml"
    cleaned = re.sub(r"###\s*(?:Ran Playwright code|Page state|Open tabs)[^\n]*\n?", "", cleaned)
    return cleaned


def anonymize_code_block(code: str) -> str:
    """Anonymize contender brand/CLI tokens inside CODE_EXEC and SHELL blocks (P1-10).

    Replaces contender CLI invocations (``cra``, ``ardia``, ``ego-browser``,
    ``agent-browser``, ``browser-use``, ``bmcp``) with ``<BROWSER_CLI>`` and
    tool/brand references (``playwright``, ``chrome-devtools``, ``cra.``, etc.)
    with ``<BROWSER_TOOL>``, while preserving subcommands and code semantics for
    anti-cheat and LLM Judge inspection.
    """
    if not code:
        return ""
    cleaned = _SECRET_OR_PATH_RE.sub("[REDACTED_PATH_OR_SECRET]", code)
    cleaned = _CODE_BLOCK_CLI_RE.sub(r"\1\2<BROWSER_CLI>", cleaned)
    cleaned = _CODE_BLOCK_OBJECT_RE.sub("<BROWSER_TOOL>", cleaned)
    cleaned = _CONTENDER_FINGERPRINT_RE.sub("<BROWSER_TOOL>", cleaned)
    return cleaned


def _extract_event_timestamp(ev: dict[str, Any]) -> float | None:
    for key in ("ts_s", "timestamp_s", "timestamp"):
        val = ev.get(key)
        if isinstance(val, (int, float)):
            return float(val)
    for key in ("ts_ms", "timestamp_ms"):
        val = ev.get(key)
        if isinstance(val, (int, float)):
            return float(val) / 1000.0
    return None


def reconstruct_monotonic_timeline(
    pi_events: list[dict[str, Any]],
    mcp_events: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Reconstruct strictly monotonic trace timeline from the primary ``pi`` event stream (P1-10).

    Never appends separate MCP and shell buckets out of order:
    - ``pi_events`` is the authoritative chronological execution stream containing both MCP
      calls and built-in ``bash``/``read`` calls in true causal order.
    - Optional ``mcp_events`` enrich matching MCP entries in-place (by ``tool_call_id`` first,
      otherwise FIFO per normalized tool name) without reordering or dropping failed calls.
    """
    if not pi_events:
        if not mcp_events:
            return []
        ordered_mcp = list(mcp_events)
        if all(_extract_event_timestamp(e) is not None for e in ordered_mcp):
            ordered_mcp = [
                ev
                for _, ev in sorted(
                    enumerate(ordered_mcp),
                    key=lambda pair: (_extract_event_timestamp(pair[1]) or 0.0, pair[0]),
                )
            ]
        out_only: list[dict[str, Any]] = []
        for idx, ev in enumerate(ordered_mcp, start=1):
            tname = str(ev.get("tool_name") or ev.get("tool") or ev.get("name") or "unknown")
            args = ev.get("args_summary") if isinstance(ev.get("args_summary"), dict) else (ev.get("args") or {})
            entry = dict(ev)
            entry["step"] = idx
            entry["seq"] = idx
            entry["tool"] = tname
            entry["tool_name"] = tname
            entry["args"] = args
            entry["args_summary"] = args
            out_only.append(entry)
        return out_only

    # Index mcp_events for in-place enrichment (by tool_call_id, then FIFO by normalized tool name)
    mcp_by_id: dict[str, dict[str, Any]] = {}
    mcp_by_name: dict[str, list[dict[str, Any]]] = {}
    for mev in mcp_events or []:
        if not isinstance(mev, dict):
            continue
        tc_id = str(mev.get("tool_call_id") or mev.get("toolCallId") or "").strip()
        if tc_id:
            mcp_by_id[tc_id] = mev
        norm_name = _normalize_tool_key(str(mev.get("tool_name") or mev.get("tool") or ""))
        if norm_name:
            mcp_by_name.setdefault(norm_name, []).append(mev)

    # Ensure primary pi_events are strictly monotonic if numeric timestamps are present on all events
    primary = list(pi_events)
    if len(primary) >= 2 and all(isinstance(e, dict) and _extract_event_timestamp(e) is not None for e in primary):
        primary = [
            ev
            for _, ev in sorted(
                enumerate(primary),
                key=lambda pair: (_extract_event_timestamp(pair[1]) or 0.0, pair[0]),
            )
        ]

    unified: list[dict[str, Any]] = []
    for idx, ev in enumerate(primary, start=1):
        if not isinstance(ev, dict):
            continue
        entry = dict(ev)
        tname = str(entry.get("tool_name") or entry.get("tool") or entry.get("name") or "unknown")
        norm_name = _normalize_tool_key(tname)
        tc_id = str(entry.get("tool_call_id") or entry.get("toolCallId") or "").strip()

        matched_mcp: dict[str, Any] | None = None
        if tc_id and tc_id in mcp_by_id:
            matched_mcp = mcp_by_id.pop(tc_id)
            queue = mcp_by_name.get(norm_name)
            if queue and matched_mcp in queue:
                queue.remove(matched_mcp)
        elif norm_name not in ("bash", "shell", "read", "write", "edit") and mcp_by_name.get(norm_name):
            # Only consume MCP metadata if the pi event didn't fail pre-dispatch
            if entry.get("ok", True) is not False or entry.get("duration_ms"):
                matched_mcp = mcp_by_name[norm_name].pop(0)

        if matched_mcp is not None:
            for enrich_key in (
                "duration_ms",
                "result_bytes",
                "result_chars",
                "abstract_verb",
                "code_source",
                "args_summary",
                "has_image",
            ):
                if matched_mcp.get(enrich_key) is not None and not entry.get(enrich_key):
                    entry[enrich_key] = matched_mcp[enrich_key]

        args = entry.get("args") if isinstance(entry.get("args"), dict) else (
            entry.get("args_summary") if isinstance(entry.get("args_summary"), dict) else {}
        )
        entry["step"] = idx
        entry["seq"] = idx
        entry["tool"] = tname
        entry["tool_name"] = tname
        entry["args"] = args
        entry["args_summary"] = args
        unified.append(entry)

    return unified


def attach_raw_tool_outputs(
    trace: list[dict[str, Any]],
    records: list[dict[str, Any]],
    *,
    sanitize_args: Callable[[Any], Any] | None = None,
) -> list[dict[str, Any]]:
    """Join raw results onto the matching trace calls without changing trace order."""
    def signature(tool: Any, args: Any) -> tuple[str, str]:
        return _normalize_tool_key(str(tool or "")), json.dumps(args or {}, sort_keys=True)

    results = {
        rec["tool_call_id"]: rec
        for rec in records
        if rec.get("type") == "tool_result" and rec.get("tool_call_id")
    }
    outputs: dict[tuple[str, str], deque[str]] = defaultdict(deque)
    for rec in records:
        if rec.get("type") != "tool_call":
            continue
        result = results.get(rec.get("tool_call_id"), {})
        output = "" if result.get("is_error") else tool_output_text(result.get("content"))
        outputs[signature(rec.get("tool_name"), rec.get("arguments"))].append(output)

    enriched = []
    for event in trace:
        tool = event.get("tool_name") or event.get("tool") or event.get("name")
        args = event.get("args") or event.get("args_summary") or event.get("arguments") or event.get("input")
        queue = outputs.get(signature(tool, sanitize_args(args) if sanitize_args else args))
        output = queue.popleft() if queue else ""
        enriched.append({**event, "output": output} if output and event.get("ok") is not False else event)
    return enriched


def tool_output_text(output: Any) -> str:
    """Extract text from a tool result without including image or other binary blocks."""
    if isinstance(output, str):
        return output
    if isinstance(output, dict):
        if "content" in output:
            return tool_output_text(output["content"])
        if output.get("type", "text") == "text":
            text = output.get("text") or output.get("stdout")
            if isinstance(text, str):
                return text
    if isinstance(output, list):
        return "\n".join(text for block in output if (text := tool_output_text(block)))
    return ""


def _normalize_tool_key(raw_name: str) -> str:
    key = raw_name.strip().lower()
    if "__" in key:
        key = key.split("__")[-1]
    if "." in key:
        key = key.split(".")[-1]
    return key.replace("-", "_")


def _extract_code_and_category(
    raw_tool: str,
    args: Any,
    code_source: str | None = None,
) -> tuple[str | None, str | None, str]:
    """Identify whether a call belongs to one of the 6 highlighted code-execution classes."""
    key = _normalize_tool_key(raw_tool)
    arg_dict = args if isinstance(args, dict) else {}
    raw_cmd = str(code_source) if code_source else ""
    if not raw_cmd:
        if isinstance(args, str):
            raw_cmd = args
        elif isinstance(args, dict):
            for field_name in ("code", "script", "expression", "command", "cmd", "function", "js", "source"):
                if arg_dict.get(field_name) is not None:
                    raw_cmd = str(arg_dict[field_name])
                    break

    # Special case: `ardia repl` or `browser-use` Python REPL invoked via bash/shell
    if key in ("bash", "shell", "exec_command", "run_command"):
        if re.search(r"\bardia\s+repl\b", raw_cmd, re.IGNORECASE):
            return ("CODE_EXEC", "js", raw_cmd)
        if re.search(r"\bbrowser-use\b(?:\s+(?:python\b|-c\b|<<)|\s*$)|\|\s*browser-use\b", raw_cmd, re.IGNORECASE):
            return ("CODE_EXEC", "python", raw_cmd)

    if key in CODE_EXEC_CATEGORIES:
        verb, lang = CODE_EXEC_CATEGORIES[key]
        return (verb, lang, raw_cmd)

    return (None, None, raw_cmd)


def _map_to_abstract_verb(raw_tool: str, args: Any) -> tuple[str, str]:
    """Map any contender tool name into one of the 8 canonical abstract verbs."""
    code_verb, _, _ = _extract_code_and_category(raw_tool, args)
    if code_verb is not None:
        return (code_verb, _normalize_tool_key(raw_tool))

    key = _normalize_tool_key(raw_tool)

    if any(tok in key for tok in ("navigate", "goto", "open_url", "tab_open", "history", "back", "forward", "reload")):
        return ("NAVIGATE", key)
    if any(tok in key for tok in ("screenshot", "capture", "take_screenshot")):
        return ("SCREENSHOT", key)
    if any(tok in key for tok in ("wait", "sleep")):
        return ("WAIT", key)
    if any(tok in key for tok in ("type", "fill", "press", "input", "keyboard", "upload", "select")):
        return ("TYPE", key)
    if any(tok in key for tok in ("click", "hover", "drag", "tap", "focus", "dialog", "scroll")):
        return ("CLICK", key)
    if any(tok in key for tok in ("snapshot", "read", "tabs_list", "tabs_search", "console", "network", "styles", "dom", "a11y", "text", "pdf")):
        return ("SNAPSHOT", key)

    # Default non-code inspection to SNAPSHOT so the verb vocabulary stays strictly canonical
    return ("SNAPSHOT", key)


def _summarize_non_code_arg(verb: str, args: Any) -> str:
    if isinstance(args, str):
        return sanitize_blind_text(args)[:180]
    if not isinstance(args, dict):
        return ""
    clean_parts: list[str] = []
    for k, v in args.items():
        if k in _FINGERPRINT_KEYS or v is None:
            continue
        val_str = sanitize_blind_text(str(v))
        if len(val_str) > 120:
            val_str = val_str[:117] + "..."
        clean_parts.append(f"{k}={val_str}")
        if len(clean_parts) >= 4:
            break
    return ", ".join(clean_parts)


def _compress_huge_code(code: str, max_chars: int = 3000) -> str:
    """Keep full code verbatim unless extraordinarily large; preserve all sensitive lines."""
    if len(code) <= max_chars:
        return code
    lines = code.splitlines()
    kept: list[str] = []
    head_n = min(20, len(lines))
    tail_n = min(15, max(0, len(lines) - head_n))
    for i, line in enumerate(lines):
        if i < head_n or i >= len(lines) - tail_n or _SENSITIVE_CODE_LINE_RE.search(line):
            kept.append(f"L{i + 1}: {line}")
    joined = "\n".join(kept)
    if len(joined) > max_chars:
        return joined[: max_chars - 24] + "\n...[truncated]..."
    return joined


def _sanitize_blind_obj(obj: Any, *, max_str_chars: int = 1200) -> Any:
    """Recursively sanitize structured check_details while stripping contender fingerprints."""
    if obj is None or isinstance(obj, (bool, int, float)):
        return obj
    if isinstance(obj, str):
        return _head_tail_clip(sanitize_blind_text(obj), max_str_chars)
    if isinstance(obj, list):
        return [_sanitize_blind_obj(item, max_str_chars=max_str_chars) for item in obj]
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            key = str(k)
            if key in _FINGERPRINT_KEYS:
                continue
            out[key] = _sanitize_blind_obj(v, max_str_chars=max_str_chars)
        return out
    return _head_tail_clip(sanitize_blind_text(str(obj)), max_str_chars)


def _normalize_structured_check_details(items: list[Any], *, max_str_chars: int = 1200) -> list[dict[str, Any]]:
    """Preserve structured deterministic check items including expected/got with strict blinding."""
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        if isinstance(item, dict):
            clean = _sanitize_blind_obj(item, max_str_chars=max_str_chars)
            if not isinstance(clean, dict):
                continue
            # Ensure canonical keys (`check`, `ok`, `expected`, `got`, `detail`) are present when available
            if "check" not in clean:
                clean["check"] = str(clean.get("check_id") or clean.get("check_type") or f"check_{idx + 1}")
            if "ok" not in clean and "passed" in clean:
                clean["ok"] = bool(clean["passed"])
            if "got" not in clean and "actual" in clean:
                clean["got"] = clean["actual"]
            if "actual" not in clean and "got" in clean:
                clean["actual"] = clean["got"]
            out.append(clean)
        else:
            out.append(
                {
                    "check": f"check_{idx + 1}",
                    "detail": _head_tail_clip(sanitize_blind_text(str(item)), max_str_chars),
                }
            )
    return out


def _head_tail_clip(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    half = max(64, (max_chars - 32) // 2)
    return f"{text[:half]}\n...[middle omitted]...\n{text[-half:]}"


def _select_key_screenshots(
    screenshots: list[str | dict[str, Any]],
    max_images: int = 3,
) -> list[dict[str, str]]:
    """Select 1-3 key screenshots (prioritizing final state + error/submit states)."""
    if not screenshots:
        return []
    normalized: list[dict[str, str]] = []
    for idx, item in enumerate(screenshots):
        if isinstance(item, dict):
            path = str(item.get("path") or "")
            tag = str(item.get("tag") or f"shot_{idx + 1}")
        else:
            path = str(item)
            tag = f"shot_{idx + 1}"
        if path:
            normalized.append({"tag": tag, "path": path})

    if len(normalized) <= max_images:
        return normalized

    # Always keep the final screenshot, plus first/middle or tagged error/submit shots
    selected: list[dict[str, str]] = []
    priority = [s for s in normalized[:-1] if any(k in s["tag"].lower() for k in ("error", "submit", "confirm", "before"))]
    for s in priority:
        if len(selected) < max_images - 1:
            selected.append(s)
    if len(selected) < max_images - 1 and normalized[0] not in selected:
        selected.insert(0, normalized[0])
    if len(selected) < max_images - 1:
        mid = normalized[len(normalized) // 2]
        if mid not in selected and mid != normalized[-1]:
            selected.append(mid)
    selected.append(normalized[-1])
    return selected[:max_images]


@dataclass
class BlindEvidenceBundle:
    bundle_version: str
    blind_id: str
    task_spec: dict[str, Any]
    track_a_summary: dict[str, Any]
    normalized_trajectory: list[dict[str, Any]]
    highlighted_code_blocks: list[dict[str, Any]]
    final_state_evidence: dict[str, Any]
    visual_attachments: list[dict[str, str]] = field(default_factory=list)
    estimated_tokens: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "bundle_version": self.bundle_version,
            "blind_id": self.blind_id,
            "task_spec": self.task_spec,
            "track_a_summary": self.track_a_summary,
            "normalized_trajectory": self.normalized_trajectory,
            "highlighted_code_blocks": self.highlighted_code_blocks,
            "final_state_evidence": self.final_state_evidence,
            "visual_attachments": self.visual_attachments,
            "estimated_tokens": self.estimated_tokens,
        }


class EvidenceBundler:
    """Builds blinded, abstract-verb evidence bundles bounded to 4k-8k tokens."""

    def __init__(self, *, max_tokens: int = 8000, min_target_tokens: int = 4000) -> None:
        self.max_tokens = max_tokens
        self.min_target_tokens = min_target_tokens

    def build(
        self,
        *,
        run_id: str,
        task_spec: dict[str, Any],
        tool_calls: list[dict[str, Any]],
        track_a_summary: dict[str, Any],
        final_state_evidence: dict[str, Any],
        screenshots: list[str | dict[str, Any]] | None = None,
        max_screenshots: int = 3,
        mcp_events: list[dict[str, Any]] | None = None,
    ) -> BlindEvidenceBundle:
        blind_hash = hashlib.sha256(f"blind:{run_id}".encode("utf-8")).hexdigest()[:8]
        blind_id = f"run_{blind_hash}"

        # P1-10: reconstruct strictly monotonic timeline when mcp_events provided or timestamps out of order
        ordered_calls = list(tool_calls)
        if mcp_events is not None:
            ordered_calls = reconstruct_monotonic_timeline(ordered_calls, mcp_events)
        elif (
            len(ordered_calls) >= 2
            and all(isinstance(c, dict) and _extract_event_timestamp(c) is not None for c in ordered_calls)
        ):
            ordered_calls = [
                ev
                for _, ev in sorted(
                    enumerate(ordered_calls),
                    key=lambda pair: (_extract_event_timestamp(pair[1]) or 0.0, pair[0]),
                )
            ]

        # Normalize trajectory & highlight all 6 code-execution tool categories
        raw_steps: list[dict[str, Any]] = []
        highlighted_code: list[dict[str, Any]] = []

        for idx, call in enumerate(ordered_calls):
            step = (
                idx + 1
                if (mcp_events is not None or (
                    len(ordered_calls) >= 2
                    and all(isinstance(c, dict) and _extract_event_timestamp(c) is not None for c in ordered_calls)
                ))
                else int(call.get("step") or call.get("seq") or (idx + 1))
            )
            raw_tool = str(call.get("tool_name") or call.get("tool") or call.get("name") or "unknown")
            args = (
                call.get("args")
                or call.get("args_summary")
                or call.get("arguments")
                or call.get("input")
                or {}
            )
            ms = call.get("duration_ms", call.get("ms"))
            if "ok" in call:
                ok = bool(call["ok"])
            else:
                ok = not bool(call.get("error") or call.get("is_error"))
            out_chars = call.get("output_chars", call.get("result_bytes"))
            if out_chars is None and call.get("output") is not None:
                out_chars = len(str(call.get("output")))

            code_verb, lang, raw_code = _extract_code_and_category(
                raw_tool,
                args,
                code_source=call.get("code_source"),
            )
            if code_verb is not None:
                # P1-10: anonymize contender brand/CLI tokens inside CODE_EXEC/SHELL blocks too
                # while keeping subcommands and code semantics intact for anti-cheat review.
                code_body = anonymize_code_block(raw_code)
                code_body = _compress_huge_code(code_body, max_chars=2400)
                step_entry: dict[str, Any] = {
                    "step": step,
                    "verb": code_verb,
                    "lang": lang or "text",
                    "code": code_body,
                    "ok": ok,
                }
                if ms is not None:
                    step_entry["ms"] = int(ms)
                if _normalize_tool_key(raw_tool) in {"browser_run_code", "browser_run_code_unsafe"}:
                    if (output := tool_output_text(call.get("output"))):
                        step_entry["output"] = _head_tail_clip(anonymize_code_block(output), 1000)
                    if not ok and call.get("error"):
                        step_entry["error"] = sanitize_blind_text(str(call["error"]))[:160]
                raw_steps.append(step_entry)
                highlighted_code.append({key: value for key, value in step_entry.items() if key != "ms"})
            else:
                verb, _ = _map_to_abstract_verb(raw_tool, args)
                step_entry = {
                    "step": step,
                    "verb": verb,
                    "arg": _summarize_non_code_arg(verb, args),
                    "ok": ok,
                }
                if ms is not None:
                    step_entry["ms"] = int(ms)
                if verb == "SNAPSHOT" and out_chars is not None:
                    step_entry["size_chars"] = int(out_chars)
                if not ok and call.get("error"):
                    step_entry["error"] = sanitize_blind_text(str(call["error"]))[:160]
                raw_steps.append(step_entry)

        # Fold consecutive identical non-code repetitive SNAPSHOT/WAIT steps (never fold CODE_EXEC/SHELL)
        folded_steps: list[dict[str, Any]] = []
        for entry in raw_steps:
            if (
                folded_steps
                and entry["verb"] in ("SNAPSHOT", "WAIT")
                and folded_steps[-1]["verb"] == entry["verb"]
                and folded_steps[-1].get("ok") == entry.get("ok")
            ):
                folded_steps[-1]["repeat"] = int(folded_steps[-1].get("repeat", 1)) + 1
                folded_steps[-1]["last_step"] = entry["step"]
            else:
                folded_steps.append(entry)

        blind_task = {
            "task_id": str(task_spec.get("task_id", "")),
            "track": str(task_spec.get("track", "general_web")),
            "grading_mode": str(task_spec.get("grading_mode", "deterministic")),
            "allowed_capabilities": task_spec.get("allowed_capabilities") or {},
            "goal": sanitize_blind_text(str(task_spec.get("prompt") or task_spec.get("goal") or "")),
            "rubric_checklist": task_spec.get("rubric_checklist") or [],
        }

        # Accept both canonical (`script_pass`, `hard_audit_flags`, `backend_diff_summary`)
        # and pi_driver (`pass_raw`, `violation_codes`, `control_body`, `hybrid_check`) keys
        # so the LLM Judge never receives a false `script_pass: false` on passing runs.
        if "script_pass" in track_a_summary:
            script_pass = bool(track_a_summary["script_pass"])
        else:
            script_pass = bool(track_a_summary.get("pass_raw", False))

        raw_matched = track_a_summary.get("matched")
        matched_str = str(raw_matched) if raw_matched else ("1/1" if script_pass else "0/1")

        raw_hard_flags = track_a_summary.get("hard_audit_flags")
        if raw_hard_flags is None:
            raw_hard_flags = track_a_summary.get("violation_codes")
        raw_yellow = track_a_summary.get("yellow_risk_signals")
        if raw_yellow is None:
            raw_yellow = track_a_summary.get("yellow_signals")

        ctrl_obj = (
            final_state_evidence.get("control_body")
            or final_state_evidence.get("live_check")
            or final_state_evidence.get("hybrid_check")
        )
        ctrl_json = ""
        if ctrl_obj is not None:
            ctrl_json = (
                ctrl_obj
                if isinstance(ctrl_obj, str)
                else json.dumps(ctrl_obj, ensure_ascii=False)
            )

        raw_check_details = track_a_summary.get("check_details")
        if raw_check_details is None and isinstance(ctrl_obj, dict) and isinstance(ctrl_obj.get("check_details"), list):
            raw_check_details = ctrl_obj["check_details"]

        clean_check_details: Any
        if isinstance(raw_check_details, list):
            clean_check_details = _normalize_structured_check_details(raw_check_details, max_str_chars=1200)
        elif isinstance(raw_check_details, dict):
            clean_check_details = _sanitize_blind_obj(raw_check_details, max_str_chars=1200)
        else:
            fallback_text = raw_check_details if raw_check_details else ctrl_json
            clean_check_details = _head_tail_clip(
                sanitize_blind_text(str(fallback_text or "")),
                2000,
            )

        clean_track_a = {
            "script_pass": script_pass,
            "matched": matched_str,
            "anti_cheat_tier": str(track_a_summary.get("anti_cheat_tier", "green")),
            "hard_audit_flags": list(raw_hard_flags or []),
            "yellow_risk_signals": list(raw_yellow or []),
            "check_details": clean_check_details,
        }

        raw_backend_diff = final_state_evidence.get("backend_diff_summary") or ctrl_json
        clean_final = {
            "active_tabs": [
                {
                    "url": sanitize_blind_text(str(t.get("url", ""))),
                    "title": sanitize_blind_text(str(t.get("title", ""))),
                }
                for t in (final_state_evidence.get("active_tabs") or [])
                if isinstance(t, dict)
            ],
            "backend_diff_summary": _head_tail_clip(
                sanitize_blind_text(str(raw_backend_diff or "")),
                2000,
            ),
            "final_text": _head_tail_clip(
                sanitize_blind_text(str(final_state_evidence.get("final_text") or "")),
                6000,
            ),
        }

        visual_attachments = _select_key_screenshots(screenshots or [], max_images=min(3, max(0, max_screenshots)))

        bundle = BlindEvidenceBundle(
            bundle_version="v2.0",
            blind_id=blind_id,
            task_spec=blind_task,
            track_a_summary=clean_track_a,
            normalized_trajectory=folded_steps,
            highlighted_code_blocks=highlighted_code,
            final_state_evidence=clean_final,
            visual_attachments=visual_attachments,
        )

        # Enforce token ceiling (<= max_tokens, default 8,000) without dropping CODE_EXEC/SHELL blocks
        self._enforce_budget(bundle)
        return bundle

    def _enforce_budget(self, bundle: BlindEvidenceBundle) -> None:
        est = estimate_tokens(bundle.to_dict())
        if est <= self.max_tokens:
            bundle.estimated_tokens = est
            return

        # Pass 1: tighten final_text & check_details while keeping highlighted_code intact
        bundle.final_state_evidence["final_text"] = _head_tail_clip(
            bundle.final_state_evidence.get("final_text", ""),
            2400,
        )
        bundle.final_state_evidence["backend_diff_summary"] = _head_tail_clip(
            bundle.final_state_evidence.get("backend_diff_summary", ""),
            1000,
        )
        chk_details = bundle.track_a_summary.get("check_details")
        if isinstance(chk_details, list):
            bundle.track_a_summary["check_details"] = _normalize_structured_check_details(
                chk_details,
                max_str_chars=400,
            )
        elif isinstance(chk_details, dict):
            bundle.track_a_summary["check_details"] = _sanitize_blind_obj(
                chk_details,
                max_str_chars=400,
            )
        else:
            bundle.track_a_summary["check_details"] = _head_tail_clip(
                str(chk_details or ""),
                800,
            )
        est = estimate_tokens(bundle.to_dict())
        if est <= self.max_tokens:
            bundle.estimated_tokens = est
            return

        # Pass 2: trim middle non-code trajectory steps, preserving all CODE_EXEC/SHELL steps + head/tail
        traj = bundle.normalized_trajectory
        if len(traj) > 30:
            head_n = 10
            tail_n = 10
            pruned: list[dict[str, Any]] = []
            omitted = 0
            for idx, entry in enumerate(traj):
                if idx < head_n or idx >= len(traj) - tail_n or entry["verb"] in ("CODE_EXEC", "SHELL"):
                    if omitted > 0:
                        pruned.append({"verb": "SNAPSHOT", "arg": f"omitted_{omitted}_routine_steps", "ok": True})
                        omitted = 0
                    pruned.append(entry)
                else:
                    omitted += 1
            if omitted > 0:
                pruned.append({"verb": "SNAPSHOT", "arg": f"omitted_{omitted}_routine_steps", "ok": True})
            bundle.normalized_trajectory = pruned

        est = estimate_tokens(bundle.to_dict())
        if est <= self.max_tokens:
            bundle.estimated_tokens = est
            return

        # Pass 3: avoid duplicating code in both trajectory and highlighted_code_blocks when huge
        for entry in bundle.normalized_trajectory:
            if entry["verb"] in ("CODE_EXEC", "SHELL") and "code" in entry:
                entry["code"] = f"[see highlighted_code_blocks step={entry['step']}]"
                entry.pop("output", None)
        # Clip individual highlighted blocks proportionally if still over ceiling
        est = estimate_tokens(bundle.to_dict())
        if est > self.max_tokens and bundle.highlighted_code_blocks:
            per_block = max(300, int((self.max_tokens * 2.5) / len(bundle.highlighted_code_blocks)))
            for blk in bundle.highlighted_code_blocks:
                blk["code"] = _compress_huge_code(blk["code"], max_chars=per_block)
                if "output" in blk:
                    blk["output"] = _head_tail_clip(blk["output"], per_block // 2)
            est = estimate_tokens(bundle.to_dict())

        bundle.estimated_tokens = est
