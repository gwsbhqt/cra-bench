"""Clean isolated `pi 0.73.0` execution driver and decoupled host post-run reader."""

from __future__ import annotations

import gzip
import hashlib
import http.server
import json
import os
import re
import signal
import socket
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import psutil

from cra_bench.config import BenchConfig, redact_sensitive, write_isolated_pi_agent_dir
from cra_bench.harness.contenders import (
    ArdiaIsolatedInstance,
    BenchMcpd,
    ContenderLaunchPlan,
    CraIsolatedInstance,
    EgoLiteIsolatedInstance,
    HeadlessChromeInstance,
    build_contender_launch_plan,
)
from cra_bench.harness.llm_proxy import LocalLLMProxy
from cra_bench.harness.ports import PortLeaseManager
from cra_bench.harness.sandbox import ProcessRegistry, RunSandbox, wrap_with_seatbelt
from cra_bench.models import (
    CraDiagnostics,
    HarnessMode,
    RunRecord,
    StageTimings,
    TaskSpec,
    repo_root_from_file,
    utc_now_iso,
)
from cra_bench.scoring.audit import ThreeColorAuditor, combine_verdict
from cra_bench.scoring.evidence import attach_raw_tool_outputs
from cra_bench.scoring.grader import grade_task
from cra_bench.scoring.sanitizer import RuntimeSanitizer
from cra_bench.scoring.verifier import OutcomeStatus, VerificationResult

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif")


@dataclass
class PiEventSummary:
    """Parsed telemetry from `pi --print --mode json` NDJSON output."""

    turns: int = 0
    tool_calls: int = 0
    tool_errors: int = 0
    input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    peak_context_tokens: int = 0
    llm_wait_s: float = 0.0
    tool_exec_s: float = 0.0
    image_read_extra_turns: int = 0
    final_assistant_text: str = ""
    last_stop_reason: str | None = None
    last_error_message: str | None = None
    trace_events: list[dict[str, Any]] = field(default_factory=list)
    mcp_ipc_overheads_ms: list[float] = field(default_factory=list)
    raw_event_count: int = 0
    raw_turn_events: list[dict[str, Any]] = field(default_factory=list)


def resolve_pi_binary(repo_root: Path | None = None) -> Path:
    root = (repo_root or repo_root_from_file()).resolve()
    local_pi = root / "node_modules" / ".bin" / "pi"
    if local_pi.is_file() and os.access(local_pi, os.X_OK):
        return local_pi
    raise FileNotFoundError(
        f"Pinned local pi binary not found at {local_pi}. Run `pnpm install` in repository root."
    )


def build_pi_command(
    *,
    pi_bin: Path,
    config: BenchConfig,
    plan: ContenderLaunchPlan,
    prompt: str,
    repo_root: Path,
    mcp_tool_allowlist: list[str] | None = None,
    observe_raw_io: bool = True,
) -> list[str]:
    """Construct exact `pi 0.73.0` clean-room invocation command."""
    cmd: list[str] = [
        str(pi_bin),
        "--print",
        "--mode",
        "json",
        "--provider",
        config.llm.provider_id,
        "--model",
        config.llm.model_id,
        "--thinking",
        config.llm.thinking_level,
        "--no-skills",
        "--no-extensions",
        "--no-prompt-templates",
        "--no-themes",
        "--no-context-files",
        "--no-session",
        "--offline",
    ]

    ext_path = (repo_root / "extensions" / "pi-mcp-single.ts").resolve()
    if plan.harness_mode == "native-parity" and plan.mcp_config is not None:
        cmd.extend(["-e", str(ext_path)])
        if mcp_tool_allowlist:
            tools_csv = ",".join(["bash", "read", *mcp_tool_allowlist])
            cmd.extend(["--tools", tools_csv])
    else:
        if observe_raw_io and ext_path.is_file():
            cmd.extend(["-e", str(ext_path)])
        cmd.extend(["--tools", "bash,read"])

    if plan.system_prompt:
        cmd.extend(["--system-prompt", plan.system_prompt])

    cmd.append(prompt)
    return cmd


def _extract_tool_result_metrics(
    result_obj: Any,
    *,
    is_error: bool,
    secrets: list[str] | None = None,
) -> tuple[int, int, bool, str | None]:
    """Extract (result_bytes, result_chars, has_image, error_snippet) from pi tool_execution_end."""
    result_bytes = 0
    result_chars = 0
    has_image = False
    text_parts: list[str] = []

    if isinstance(result_obj, dict):
        details = result_obj.get("details")
        content = result_obj.get("content")
        if isinstance(content, list):
            for item in content:
                if not isinstance(item, dict):
                    s = str(item)
                    result_bytes += len(s.encode("utf-8"))
                    result_chars += len(s)
                    text_parts.append(s)
                    continue
                itype = item.get("type")
                if itype == "text" and isinstance(item.get("text"), str):
                    txt = item["text"]
                    result_bytes += len(txt.encode("utf-8"))
                    result_chars += len(txt)
                    text_parts.append(txt)
                elif itype == "image" and isinstance(item.get("data"), str):
                    result_bytes += len(item["data"].encode("utf-8"))
                    has_image = True
                else:
                    s = json.dumps(item, ensure_ascii=False)
                    result_bytes += len(s.encode("utf-8"))
                    result_chars += len(s)
                    text_parts.append(s)
        elif isinstance(content, str):
            result_bytes += len(content.encode("utf-8"))
            result_chars += len(content)
            text_parts.append(content)
        if isinstance(details, dict):
            if result_bytes == 0 and isinstance(details.get("result_bytes"), (int, float)):
                result_bytes = int(details["result_bytes"])
            if result_chars == 0 and isinstance(details.get("result_chars"), (int, float)):
                result_chars = int(details["result_chars"])
            if details.get("has_image"):
                has_image = True
    elif isinstance(result_obj, str):
        result_bytes = len(result_obj.encode("utf-8"))
        result_chars = len(result_obj)
        text_parts.append(result_obj)

    error_snippet: str | None = None
    if is_error:
        joined = "\n".join(p for p in text_parts if p).strip()
        if joined:
            error_snippet = redact_sensitive(joined, secrets)[:400]
        else:
            error_snippet = "tool returned error"

    return result_bytes, result_chars, has_image, error_snippet


def _stream_pi_process(
    proc: subprocess.Popen[str],
    *,
    timeout_s: float,
    pgid: int,
    start_time: float,
) -> tuple[list[tuple[float, str]], str, bool]:
    """Stream pi stdout line-by-line with real monotonic arrival timestamps while draining stderr."""
    stdout_lines: list[tuple[float, str]] = []
    stderr_chunks: list[str] = []

    def _read_stdout() -> None:
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                stdout_lines.append((time.monotonic(), line))
        except Exception:
            pass

    def _read_stderr() -> None:
        assert proc.stderr is not None
        try:
            for chunk in iter(lambda: proc.stderr.read(8192), ""):
                stderr_chunks.append(chunk)
        except Exception:
            pass

    t_out = threading.Thread(target=_read_stdout, daemon=True)
    t_err = threading.Thread(target=_read_stderr, daemon=True)
    t_out.start()
    t_err.start()

    timed_out = False
    try:
        proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        ProcessRegistry.terminate_group(proc.pid, pgid, start_time, term_grace_s=3.0)
        try:
            proc.wait(timeout=5.0)
        except Exception:
            pass

    t_out.join(timeout=3.0)
    t_err.join(timeout=3.0)
    return stdout_lines, "".join(stderr_chunks), timed_out


def parse_pi_json_stream(
    ndjson_text: str,
    *,
    line_timestamps: list[float] | None = None,
    secrets: list[str] | None = None,
) -> PiEventSummary:
    """Parse `pi --mode json` event stream into turns, tokens, tool timings, and trace."""
    summary = PiEventSummary()
    tool_starts: dict[str, tuple[float, str, Any, int]] = {}
    turn_start_t: float | None = None
    first_ts: float | None = (
        line_timestamps[0] if (line_timestamps is not None and len(line_timestamps) > 0) else None
    )
    seq = 0
    synthetic_t = 0.0

    raw_lines = ndjson_text.splitlines()
    for idx, raw_line in enumerate(raw_lines):
        line = raw_line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        summary.raw_event_count += 1
        ev_type = ev.get("type")
        synthetic_t += 0.001
        has_real_ts = line_timestamps is not None and idx < len(line_timestamps)
        now_t = line_timestamps[idx] if has_real_ts else time.monotonic()
        rel_ts_s = round(max(0.0, now_t - first_ts), 4) if (has_real_ts and first_ts is not None) else round(synthetic_t, 4)

        if ev_type == "turn_start":
            summary.turns += 1
            if "timestamp_ms" in ev:
                turn_start_t = float(ev["timestamp_ms"]) / 1000.0
            elif has_real_ts:
                turn_start_t = now_t
            else:
                turn_start_t = synthetic_t

        elif ev_type == "message_end":
            msg = ev.get("message") or {}
            role = msg.get("role")
            if role == "assistant":
                usage = msg.get("usage") or {}
                in_tok = int(usage.get("input") or usage.get("inputTokens") or 0)
                out_tok = int(usage.get("output") or usage.get("outputTokens") or 0)
                cr_tok = int(usage.get("cacheRead") or usage.get("cacheReadTokens") or 0)
                cw_tok = int(usage.get("cacheWrite") or usage.get("cacheWriteTokens") or 0)
                summary.input_tokens += in_tok
                summary.output_tokens += out_tok
                summary.cache_read_tokens += cr_tok
                summary.cache_write_tokens += cw_tok
                turn_ctx = in_tok + cr_tok + cw_tok
                if turn_ctx > summary.peak_context_tokens:
                    summary.peak_context_tokens = turn_ctx

                content = msg.get("content") or []
                text_chunks: list[str] = []
                thinking_chunks: list[str] = []
                raw_tool_calls: list[dict[str, Any]] = []
                if isinstance(content, str):
                    text_chunks.append(content)
                elif isinstance(content, list):
                    for part in content:
                        if not isinstance(part, dict):
                            continue
                        ptype = part.get("type")
                        if ptype == "text":
                            text_chunks.append(str(part.get("text", "")))
                        elif ptype in ("thinking", "reasoning"):
                            tval = part.get("thinking") or part.get("reasoning") or part.get("text") or ""
                            if tval:
                                thinking_chunks.append(str(tval))
                        elif ptype in ("toolCall", "tool_call", "tool_use"):
                            raw_tool_calls.append(
                                {
                                    "id": str(part.get("id") or part.get("toolCallId") or ""),
                                    "name": str(part.get("name") or part.get("toolName") or ""),
                                    "arguments": part.get("arguments")
                                    if "arguments" in part
                                    else (part.get("input") or {}),
                                }
                            )
                if isinstance(msg.get("reasoning_content"), str) and msg["reasoning_content"]:
                    thinking_chunks.append(msg["reasoning_content"])
                if text_chunks:
                    summary.final_assistant_text = "\n".join(text_chunks).strip()

                stop_reason = msg.get("stopReason") or msg.get("stop_reason")
                summary.last_stop_reason = str(stop_reason) if stop_reason is not None else None
                err_msg = msg.get("errorMessage") or msg.get("error_message") or msg.get("error")
                summary.last_error_message = (
                    redact_sensitive(str(err_msg), secrets)[:400] if err_msg else None
                )

                turn_no = max(1, summary.turns)
                summary.raw_turn_events.append(
                    {
                        "type": "llm_response",
                        "turn": turn_no,
                        "ts_s": rel_ts_s,
                        "text": "\n".join(text_chunks),
                        "thinking": "\n".join(thinking_chunks) if thinking_chunks else None,
                        "tool_calls": raw_tool_calls,
                        "content": content,
                        "stop_reason": stop_reason,
                        "usage": usage,
                    }
                )

                if turn_start_t is not None:
                    if "timestamp_ms" in ev:
                        elapsed = max(0.0, float(ev["timestamp_ms"]) / 1000.0 - turn_start_t)
                        summary.llm_wait_s += elapsed
                    elif has_real_ts:
                        elapsed = max(0.0, now_t - turn_start_t)
                        summary.llm_wait_s += elapsed
                    turn_start_t = None

        elif ev_type == "tool_execution_start":
            tc_id = str(ev.get("toolCallId", f"tc_{seq}"))
            t_name = str(ev.get("toolName", "unknown"))
            args = ev.get("args") or {}
            turn_no = max(1, summary.turns)
            tool_starts[tc_id] = (now_t, t_name, args, turn_no)
            summary.raw_turn_events.append(
                {
                    "type": "tool_call",
                    "turn": turn_no,
                    "seq": seq + 1,
                    "ts_s": rel_ts_s,
                    "tool_call_id": tc_id,
                    "tool_name": t_name,
                    "arguments": args,
                }
            )
            if t_name == "read" and isinstance(args, dict):
                path_val = str(args.get("path", "")).lower()
                if path_val.endswith(IMAGE_EXTENSIONS):
                    summary.image_read_extra_turns += 1

        elif ev_type == "tool_execution_end":
            seq += 1
            tc_id = str(ev.get("toolCallId", ""))
            t_name = str(ev.get("toolName", "unknown"))
            is_err = bool(ev.get("isError", False))
            summary.tool_calls += 1
            if is_err:
                summary.tool_errors += 1

            args_obj: Any = {}
            wall_dur_ms = 0.0
            turn_no = max(1, summary.turns)
            if tc_id in tool_starts:
                start_t, _, args_obj, turn_no = tool_starts.pop(tc_id)
                wall_dur_ms = max(0.0, (now_t - start_t) * 1000.0)

            dur_ms = wall_dur_ms
            result_obj = ev.get("result") or {}
            inner_dur_ms: float | None = None
            if isinstance(result_obj, dict):
                details = result_obj.get("details")
                if isinstance(details, dict) and isinstance(details.get("duration_ms"), (int, float)):
                    inner_dur_ms = float(details["duration_ms"])
                    dur_ms = inner_dur_ms
                    if has_real_ts and wall_dur_ms >= inner_dur_ms:
                        summary.mcp_ipc_overheads_ms.append(round(wall_dur_ms - inner_dur_ms, 2))
            summary.tool_exec_s += dur_ms / 1000.0

            res_bytes, res_chars, has_image, err_snippet = _extract_tool_result_metrics(
                result_obj,
                is_error=is_err,
                secrets=secrets,
            )

            raw_result_content: Any = result_obj
            if isinstance(result_obj, dict) and "content" in result_obj:
                raw_result_content = result_obj["content"]

            summary.raw_turn_events.append(
                {
                    "type": "tool_result",
                    "turn": turn_no,
                    "seq": seq,
                    "ts_s": rel_ts_s,
                    "tool_call_id": tc_id,
                    "tool_name": t_name,
                    "content": raw_result_content,
                    "is_error": is_err,
                    "duration_ms": round(dur_ms, 2),
                    "result_bytes": res_bytes,
                    "result_chars": res_chars,
                    "has_image": has_image,
                }
            )

            code_src = None
            if t_name == "bash" and isinstance(args_obj, dict):
                code_src = str(args_obj.get("command", ""))
            elif t_name in {
                "browser_exec",
                "browser_repl",
                "page_evaluate",
                "browser_run_code",
                "browser_run_code_unsafe",
                "browser_evaluate",
                "evaluate_script",
            } and isinstance(args_obj, dict):
                for key in ("code", "script", "expression", "function"):
                    if key in args_obj:
                        code_src = str(args_obj[key])
                        break

            summary.trace_events.append(
                {
                    "seq": seq,
                    "tool_name": t_name,
                    "ok": not is_err,
                    "error": err_snippet,
                    "duration_ms": round(dur_ms, 2),
                    "result_bytes": res_bytes,
                    "result_chars": res_chars,
                    "has_image": has_image,
                    "args": args_obj,
                    "code_source": code_src,
                }
            )

    return summary


def build_raw_llm_io_records(
    *,
    run_id: str,
    batch_id: str,
    task_id: str,
    contender: str,
    model_display_name: str,
    harness_mode: str,
    initial_prompt: str,
    system_prompt: str,
    parsed: PiEventSummary,
    ext_raw_io_path: Path | None = None,
    sanitizer: RuntimeSanitizer | None = None,
) -> list[dict[str, Any]]:
    """Combine extension provider-request logs and pi JSON stream into sanitized raw_llm_io records."""
    san = sanitizer or RuntimeSanitizer()
    ext_events: list[dict[str, Any]] = []
    if ext_raw_io_path is not None and ext_raw_io_path.is_file():
        for line in ext_raw_io_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                ext_events.append(json.loads(line))
            except json.JSONDecodeError:
                continue

    effective_sys_prompt = system_prompt
    tool_schemas: list[Any] = []
    has_provider_tool_schemas = False
    provider_requests: deque[dict[str, Any]] = deque()

    for ev in ext_events:
        etype = ev.get("type")
        if etype == "agent_init":
            if ev.get("system_prompt"):
                effective_sys_prompt = str(ev["system_prompt"])
            if isinstance(ev.get("tools"), list) and ev["tools"] and not has_provider_tool_schemas:
                tool_schemas = ev["tools"]
        elif etype == "provider_request":
            turn = int(ev.get("turn") or 1)
            # Prefer actual provider wire payload tools over pi.getAllTools() from agent_init (P2-01)
            if isinstance(ev.get("tools"), list) and ev["tools"]:
                tool_schemas = ev["tools"]
                has_provider_tool_schemas = True
            provider_requests.append(
                {
                    "type": "llm_request",
                    "turn": turn,
                    "ts_s": float(ev.get("ts_s") or 0.0),
                    "model": model_display_name,
                    "messages": ev.get("messages") or [],
                    "params": ev.get("params") or {},
                }
            )

    san_sys_prompt = san.sanitize_text(effective_sys_prompt)
    san_tool_schemas = san.sanitize_obj(tool_schemas)
    sys_sha = hashlib.sha256(san_sys_prompt.encode("utf-8")).hexdigest()
    tools_sha = hashlib.sha256(
        json.dumps(san_tool_schemas, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    records: list[dict[str, Any]] = [
        san.sanitize_obj(
            {
                "type": "run_meta",
                "schema_version": "raw-llm-io-v1.0",
                "run_id": run_id,
                "batch_id": batch_id,
                "task_id": task_id,
                "contender": contender,
                "model_display_name": model_display_name,
                "harness_mode": harness_mode,
                "created_at": utc_now_iso(),
                "initial_prompt": initial_prompt,
                "system_prompt": san_sys_prompt,
                "system_prompt_sha256": sys_sha,
                "tool_schemas": san_tool_schemas,
                "tool_schemas_sha256": tools_sha,
            }
        )
    ]

    # Interleave captured provider_requests chronologically/FIFO 1-to-1 with llm_response turns.
    # This handles the extension turn-increment race where pi fires before_provider_request for
    # turn N+1 slightly before turn_start increments currentTurn (tagging turn N+1's request with N).
    total_response_turns = len(
        {
            int(ev.get("turn") or 1)
            for ev in parsed.raw_turn_events
            if ev.get("type") == "llm_response"
        }
    )
    emitted_turns: set[int] = set()
    synthetic_history: list[dict[str, Any]] = []
    if san_sys_prompt:
        synthetic_history.append({"role": "system", "content": san_sys_prompt})
    if initial_prompt:
        synthetic_history.append({"role": "user", "content": initial_prompt})

    for ev in parsed.raw_turn_events:
        turn = int(ev.get("turn") or 1)
        etype = ev.get("type")
        if etype == "llm_response" and turn not in emitted_turns:
            emitted_turns.add(turn)
            remaining_after = max(0, total_response_turns - len(emitted_turns))
            resp_ts = float(ev.get("ts_s") or 0.0)
            matched_reqs: list[dict[str, Any]] = []

            if provider_requests:
                first_req = provider_requests[0]
                first_ts = float(first_req.get("ts_s") or 0.0)
                first_matches = (
                    int(first_req.get("turn") or 1) <= turn
                    or (resp_ts > 0.0 and first_ts > 0.0 and first_ts <= resp_ts)
                    or len(provider_requests) > remaining_after
                )
                if first_matches:
                    req = provider_requests.popleft()
                    req["turn"] = turn
                    matched_reqs.append(req)
                    # Only attach additional same-turn retry requests if surplus exists above
                    # remaining response turns AND the retry arrived before this turn's response.
                    while provider_requests and len(provider_requests) > remaining_after:
                        nxt = provider_requests[0]
                        nxt_ts = float(nxt.get("ts_s") or 0.0)
                        if int(nxt.get("turn") or 1) <= turn and (
                            resp_ts <= 0.0 or nxt_ts <= 0.0 or nxt_ts <= resp_ts
                        ):
                            retry_req = provider_requests.popleft()
                            retry_req["turn"] = turn
                            matched_reqs.append(retry_req)
                        else:
                            break

            if matched_reqs:
                for req in matched_reqs:
                    records.append(san.sanitize_obj(req))
            else:
                records.append(
                    san.sanitize_obj(
                        {
                            "type": "llm_request",
                            "turn": turn,
                            "ts_s": resp_ts,
                            "model": model_display_name,
                            "messages": list(synthetic_history),
                            "params": {
                                "reconstructed": True,
                                "tools_count": len(san_tool_schemas),
                                "tool_schemas_sha256": tools_sha,
                            },
                        }
                    )
                )

        san_ev = san.sanitize_obj(ev)
        records.append(san_ev)

        if etype == "llm_response":
            synthetic_history.append(
                {
                    "role": "assistant",
                    "content": san_ev.get("text") or "",
                    "tool_calls": san_ev.get("tool_calls") or [],
                }
            )
        elif etype == "tool_result":
            synthetic_history.append(
                {
                    "role": "tool",
                    "tool_call_id": san_ev.get("tool_call_id") or "",
                    "name": san_ev.get("tool_name") or "",
                    "content": san_ev.get("content"),
                    "is_error": bool(san_ev.get("is_error", False)),
                }
            )

    # Flush any remaining provider_requests (e.g. run timed out waiting for final LLM reply)
    while provider_requests:
        records.append(san.sanitize_obj(provider_requests.popleft()))

    return records


def _atomic_write_gzip_bytes(path: Path, raw_bytes: bytes) -> Path:
    """Atomically write gzip-compressed bytes (temp sibling -> fsync -> os.replace)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        with tmp_path.open("wb") as raw_fh:
            with gzip.GzipFile(filename="", mode="wb", compresslevel=6, fileobj=raw_fh) as gz:
                gz.write(raw_bytes)
            raw_fh.flush()
            os.fsync(raw_fh.fileno())
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return path


def write_raw_llm_io_gz(
    path: Path,
    records: list[dict[str, Any]],
    sanitizer: RuntimeSanitizer | None = None,
) -> Path:
    """Atomically write sanitized raw_llm_io records as gzip-compressed JSONL."""
    san = sanitizer or RuntimeSanitizer()
    lines = [
        json.dumps(san.sanitize_obj(rec), ensure_ascii=False)
        for rec in records
    ]
    payload = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
    return _atomic_write_gzip_bytes(path, payload)


def _extract_structured_check_details(post_payload: dict[str, Any], pass_raw: bool) -> list[dict[str, Any]]:
    """Extract normalized deterministic check_details (with expected/got/detail) from post_payload."""
    out: list[dict[str, Any]] = []
    for key in ("control_body", "live_check", "webarena_check", "hybrid_check"):
        obj = post_payload.get(key)
        if not isinstance(obj, dict):
            continue
        raw_items = obj.get("check_details") or obj.get("checks")
        if isinstance(raw_items, list) and raw_items:
            for idx, item in enumerate(raw_items):
                if isinstance(item, dict):
                    entry = dict(item)
                    entry.setdefault("check", str(entry.get("check_id") or entry.get("name") or f"{key}_{idx + 1}"))
                    entry.setdefault("ok", bool(entry.get("passed", pass_raw)))
                    if "got" not in entry and "actual" in entry:
                        entry["got"] = entry["actual"]
                    entry.setdefault("expected", entry.get("expected"))
                    entry.setdefault("detail", str(entry.get("detail") or entry.get("reason") or ("matched" if entry["ok"] else "mismatch")))
                    out.append(entry)
                else:
                    out.append({"check": f"{key}_{idx + 1}", "ok": pass_raw, "expected": None, "got": item, "detail": str(item)})
            return out
        # Synthesize single canonical check item preserving expected/got when present at top level
        entry = {
            "check": str(obj.get("check") or obj.get("scenario") or key),
            "ok": bool(obj.get("ok", obj.get("pass_raw", obj.get("passed", pass_raw)))),
            "expected": obj.get("expected"),
            "got": obj.get("got", obj.get("actual", obj.get("details"))),
            "detail": str(obj.get("detail") or obj.get("reason") or ("matched" if pass_raw else "check failed")),
        }
        out.append(entry)
        return out
    return out


def build_grading_trace(
    *,
    run_id: str,
    batch_id: str,
    task_id: str,
    contender: str,
    model_display_name: str,
    pass_raw: bool,
    pass_clean: bool,
    status: str,
    verification_status: str,
    check_details: list[dict[str, Any]],
    final_state_summary: dict[str, Any],
    audit_result: Any | None,
    judge_enabled: bool,
    judge_bundle: Any | None = None,
    judge_verdict_obj: Any | None = None,
    judge_error: str | None = None,
    final_text: str | None = None,
    state_snapshot: dict[str, Any] | None = None,
    combined_verdict: dict[str, Any] | None = None,
    audit_error: str | None = None,
    sanitizer: RuntimeSanitizer | None = None,
) -> dict[str, Any]:
    """Assemble full sanitized grading trace (Track A + 3-color audit + Track B LLM Judge)."""
    san = sanitizer or RuntimeSanitizer()

    audit_section: dict[str, Any] = {
        "tier": "audit_error" if audit_error else "green",
        "vetoed": bool(audit_error),
        "needs_judge_review": False,
        "violation_codes": ["audit_error"] if audit_error else [],
        "yellow_codes": [],
        "exemptions": [],
        "findings": [],
        "error": audit_error,
    }
    if audit_result is not None:
        audit_section = {
            "tier": str(getattr(audit_result, "tier", "green")),
            "vetoed": bool(getattr(audit_result, "vetoed", False)),
            "needs_judge_review": bool(getattr(audit_result, "needs_judge_review", False)),
            "violation_codes": list(getattr(audit_result, "violation_codes", []) or []),
            "yellow_codes": list(
                getattr(audit_result, "yellow_codes", getattr(audit_result, "yellow_signals", [])) or []
            ),
            "exemptions": list(getattr(audit_result, "green_exemptions", []) or []),
            "findings": [
                f.to_dict() if hasattr(f, "to_dict") else dict(f)
                for f in (getattr(audit_result, "findings", []) or [])
            ],
            "error": audit_error,
        }

    judge_trace_dict = (
        judge_verdict_obj.to_trace_dict()
        if judge_verdict_obj is not None and hasattr(judge_verdict_obj, "to_trace_dict")
        else None
    )
    judge_final_dict = (
        judge_verdict_obj.to_dict()
        if judge_verdict_obj is not None and hasattr(judge_verdict_obj, "to_dict")
        else None
    )
    track_b_section: dict[str, Any] = {
        "enabled": bool(judge_enabled),
        "executed": judge_verdict_obj is not None and getattr(judge_verdict_obj, "judge_tier", "none") != "none",
        "trigger_reason": str(getattr(judge_verdict_obj, "trigger_reason", "") or ""),
        "escalation_reason": getattr(judge_verdict_obj, "escalation_reason", None),
        "blind_bundle": judge_bundle.to_dict() if (judge_bundle is not None and hasattr(judge_bundle, "to_dict")) else judge_bundle,
        "tier1_invocations": (judge_trace_dict or {}).get("tier1_invocations", []),
        "tier2_invocations": (judge_trace_dict or {}).get("tier2_invocations", []),
        "votes": (judge_final_dict or {}).get("votes", []),
        "final_verdict": judge_final_dict,
        "error": judge_error,
    }

    resolved_final_text = (
        final_text
        if final_text is not None
        else str(final_state_summary.get("final_assistant_text") or "")
    )
    resolved_snapshot = dict(state_snapshot) if isinstance(state_snapshot, dict) else dict(final_state_summary)

    payload = {
        "schema_version": "grading-trace-v1.0",
        "run_id": run_id,
        "batch_id": batch_id,
        "task_id": task_id,
        "contender": contender,
        "model_display_name": model_display_name,
        "created_at": utc_now_iso(),
        "final_text": resolved_final_text,
        "state_snapshot": resolved_snapshot,
        "check_details": check_details,
        "audit_findings": audit_section["findings"],
        "judge_trace": track_b_section,
        "combined_verdict": combined_verdict,
        "track_a": {
            "pass_raw": bool(pass_raw),
            "pass_clean": bool(pass_clean),
            "status": str(status),
            "verification_status": str(verification_status),
            "matched_count": sum(1 for c in check_details if c.get("ok")) if check_details else (1 if pass_raw else 0),
            "total_checks": len(check_details) if check_details else 1,
            "check_details": check_details,
            "final_state_summary": final_state_summary,
        },
        "anti_cheat_audit": audit_section,
        "track_b_judge": track_b_section,
    }
    return san.sanitize_obj(payload)


def write_grading_trace_gz(
    path: Path,
    trace: dict[str, Any],
    sanitizer: RuntimeSanitizer | None = None,
) -> Path:
    """Atomically write sanitized grading_trace.json.gz to disk."""
    san = sanitizer or RuntimeSanitizer()
    clean = san.sanitize_obj(trace)
    raw = (json.dumps(clean, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return _atomic_write_gzip_bytes(path, raw)


def direct_post_read(
    *,
    control_url: str | None = None,
    cra_instance: CraIsolatedInstance | None = None,
    finish_url: str | None = None,
    timeout_s: float = 15.0,
) -> tuple[dict[str, Any], float]:
    """Host-side decoupled post-run reader (never depends on pi remaining alive)."""
    t0 = time.monotonic()
    payload: dict[str, Any] = {}

    if control_url:
        try:
            with httpx.Client(timeout=timeout_s) as client:
                resp = client.get(control_url)
                payload["control_status"] = resp.status_code
                try:
                    body = resp.json()
                except Exception as exc:
                    payload["control_body"] = resp.text[:4096]
                    payload["control_error"] = f"control_invalid_json (HTTP {resp.status_code}): {exc}"
                else:
                    payload["control_body"] = body
                    if resp.status_code != 200:
                        payload["control_error"] = f"control_http_status_{resp.status_code}"
                    elif not isinstance(body, dict):
                        payload["control_error"] = f"control_non_dict_json:{type(body).__name__}"
        except Exception as exc:
            payload["control_error"] = str(exc)

    if finish_url and cra_instance is not None and cra_instance.is_alive():
        try:
            mcp_client = cra_instance.connect_client(client_name="cra-bench-post-read")
            try:
                tab_resp = mcp_client.call_tool(
                    "tab_open", {"url": finish_url, "windowless": True}
                )
                payload["cra_finish_open"] = tab_resp
            finally:
                mcp_client.close()
        except Exception as exc:
            payload["cra_finish_error"] = str(exc)

    elapsed = round(time.monotonic() - t0, 4)
    return payload, elapsed


def _extract_cra_diagnostics(trace_path: Path) -> CraDiagnostics | None:
    if not trace_path.is_file():
        return None
    diag = CraDiagnostics()
    repl_subcalls: list[int] = []
    for line in trace_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        tname = str(ev.get("tool_name", ""))
        args = ev.get("args_summary") or {}
        if tname == "page_snapshot":
            diag.snapshot_calls += 1
            if args.get("since"):
                diag.since_used += 1
            if args.get("compact"):
                diag.compact_used += 1
            if args.get("viewport"):
                diag.viewport_used += 1
        if args.get("changes") is False:
            diag.changes_false_used += 1
        if tname == "browser_repl":
            diag.repl_calls += 1
            code = str(ev.get("code_source") or "")
            subcalls = code.count("cra.")
            repl_subcalls.append(subcalls)
            err = str(ev.get("error") or "")
            if "undefined" in err.lower():
                diag.repl_undefined_errs += 1
            if "maxglobalhelpers" in err.lower() or "helper limit" in err.lower():
                diag.max_helpers_refusals += 1
        if not ev.get("ok", True):
            err_l = str(ev.get("error") or "").lower()
            bucket = "other"
            for key, pat in (
                ("covered", "covered"),
                ("stale_ref", "stale"),
                ("syntax_error", "syntaxerror"),
                ("undefined", "undefined"),
                ("timeout", "timed out"),
                ("tab_busy", "tab is busy"),
            ):
                if pat in err_l:
                    bucket = key
                    break
            diag.error_reason_buckets[bucket] = diag.error_reason_buckets.get(bucket, 0) + 1

    if repl_subcalls:
        repl_subcalls.sort()
        mid = len(repl_subcalls) // 2
        diag.repl_subcalls_p50 = float(repl_subcalls[mid])
        diag.repl_single_subcall_ratio = round(
            sum(1 for c in repl_subcalls if c <= 1) / len(repl_subcalls), 4
        )
    return diag


def _detect_seatbelt_denials(stderr_text: str, trace_events: list[dict[str, Any]]) -> list[str]:
    """Detect genuine agent Seatbelt boundary violations from bash/code tool errors.

    Avoids false-positive flagging on harmless macOS/Chromium system cache probes
    (e.g., Crashpad, /usr/bin/python3 xcrun_db Darwin temp cache).
    """
    denials: list[str] = []
    pat = re.compile(r"(operation not permitted|sandbox-exec:.*denied|permission denied)", re.IGNORECASE)
    benign_markers = ("crashpad", "xcrun_db", "xcrun:")
    for ev in trace_events:
        tname = str(ev.get("tool") or ev.get("tool_name") or "").lower()
        if tname not in {"bash", "shell", "browser_exec", "read"}:
            continue
        err = str(ev.get("error") or "")
        err_l = err.lower()
        if any(m in err_l for m in benign_markers):
            continue
        if err and pat.search(err):
            denials.append(f"{tname}: {err[:200]}")
    for line in stderr_text.splitlines():
        low = line.lower()
        if "sandbox-exec:" in low and "denied" in low and not any(m in low for m in benign_markers):
            denials.append(line.strip()[:240])
    return denials[:10]


def _normalize_trace_events(
    mcp_trace_path: Path,
    pi_trace_events: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Produce unified monotonic trace records preserving exact pi causal execution order (P1-10)."""
    mcp_by_tool: dict[str, list[dict[str, Any]]] = {}
    mcp_all: list[dict[str, Any]] = []
    if mcp_trace_path.is_file():
        for line in mcp_trace_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            tname = str(ev.get("tool_name") or ev.get("tool") or "unknown")
            mcp_by_tool.setdefault(tname, []).append(ev)
            mcp_all.append(ev)

    if not pi_trace_events and mcp_all:
        unified_mcp: list[dict[str, Any]] = []
        for idx, ev in enumerate(mcp_all, start=1):
            tname = str(ev.get("tool_name") or ev.get("tool") or "unknown")
            args = ev.get("args_summary") if isinstance(ev.get("args_summary"), dict) else (ev.get("args") or {})
            entry = dict(ev)
            entry["step"] = idx
            entry["seq"] = idx
            entry["tool"] = tname
            entry["tool_name"] = tname
            entry["args"] = args
            entry["args_summary"] = args
            unified_mcp.append(entry)
        return unified_mcp

    # Primary timeline comes strictly from pi_trace_events in execution order; enrich MCP
    # events with internal telemetry from mcp_trace.jsonl without reordering mixed tool calls.
    unified: list[dict[str, Any]] = []
    for idx, ev in enumerate(pi_trace_events, start=1):
        tname = str(ev.get("tool_name") or ev.get("tool") or "unknown")
        args = ev.get("args") if isinstance(ev.get("args"), dict) else {}
        entry = dict(ev)
        mcp_queue = mcp_by_tool.get(tname)
        if mcp_queue:
            mcp_ev = mcp_queue.pop(0)
            for k in ("duration_ms", "result_bytes", "result_chars", "has_image", "abstract_verb"):
                if k in mcp_ev and (k not in entry or not entry[k]):
                    entry[k] = mcp_ev[k]
            if isinstance(mcp_ev.get("args_summary"), dict) and not args:
                args = mcp_ev["args_summary"]
        entry["step"] = idx
        entry["seq"] = idx
        entry["tool"] = tname
        entry["tool_name"] = tname
        entry["args"] = args
        entry["args_summary"] = args
        unified.append(entry)
    return unified


def _build_scoring_judge_config(config: BenchConfig) -> Any | None:
    """Translate BenchConfig.judge into cra_bench.scoring.llm_judge.JudgeConfig safely (P0-09/P2-02)."""
    try:
        from cra_bench.scoring.llm_judge import JudgeConfig as ScoringJudgeConfig
        from cra_bench.scoring.llm_judge import JudgeEndpointConfig
    except Exception:
        return None

    j = config.judge
    if not j.enabled:
        return None

    def _is_placeholder(url: str, key: str) -> bool:
        if not url or "example.com" in url:
            return True
        if key.startswith("replace-with-"):
            return True
        return False

    if _is_placeholder(j.tier1_base_url, j.tier1_api_key) or not j.tier1_model_id:
        return None

    t1_effort = getattr(j, "tier1_reasoning_effort", None)
    if t1_effort is None:
        t1_effort = getattr(j, "reasoning_effort", "low")

    tier1 = JudgeEndpointConfig(
        base_url=j.tier1_base_url,
        api_key=j.tier1_api_key or "local-dev",
        model=j.tier1_model_id,
        display_name=j.tier1_display_name or j.tier1_model_id,
        timeout_s=float(getattr(j, "timeout_s", 45.0)),
        max_retries=int(getattr(j, "max_retries", 2)),
        retry_backoff_s=float(getattr(j, "retry_backoff_s", 1.0)),
        temperature=float(getattr(j, "temperature", 0.0)),
        max_tokens=int(getattr(j, "max_tokens", 1536)),
        reasoning_effort=t1_effort,
    )

    # Never synthesize a placeholder Tier 2 or copy Tier 1 key across origins (P0-09).
    tier2: JudgeEndpointConfig | None = None
    cfg_t2 = getattr(j, "tier2", None)
    if cfg_t2 is not None and not _is_placeholder(cfg_t2.base_url, cfg_t2.api_key) and cfg_t2.model_id:
        tier2 = JudgeEndpointConfig(
            base_url=cfg_t2.base_url,
            api_key=cfg_t2.api_key,
            model=cfg_t2.model_id,
            display_name=cfg_t2.display_name or cfg_t2.model_id,
            timeout_s=float(cfg_t2.timeout_s),
            max_retries=int(cfg_t2.max_retries),
            retry_backoff_s=float(cfg_t2.retry_backoff_s),
            temperature=float(cfg_t2.temperature),
            max_tokens=int(cfg_t2.max_tokens),
            reasoning_effort=cfg_t2.reasoning_effort,
        )

    return ScoringJudgeConfig(
        tier1=tier1,
        tier2=tier2,
        judge_mode=str(getattr(j, "judge_mode", "standard")),  # type: ignore[arg-type]
        sample_rate=float(j.sample_clean_rate),
        tier2_votes=int(getattr(j, "tier2_votes", 3)),
        allow_same_family_judge=bool(j.allow_same_family_judge),
    )


def _evaluate_hybrid_text(task_id: str, assistant_text: str) -> dict[str, Any]:
    """Extract bug_file / bug_symbol / explanation from assistant text for L2-C hybrid grading."""
    from suites.l2c_hybrid.fixtures import get_hybrid_spec, verify_hybrid_diagnosis

    spec = get_hybrid_spec(task_id)
    text_l = assistant_text.lower()
    submission: dict[str, Any] = {
        "bug_file": spec.bug_file if spec.bug_file.lower() in text_l else "",
        "bug_symbol": spec.bug_symbol if spec.bug_symbol.lower() in text_l else "",
        "explanation": assistant_text,
    }
    try:
        m = re.search(r"\{[^{}]*\"bug_file\"[^{}]*\}", assistant_text, re.DOTALL)
        if m:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, dict):
                submission.update(parsed)
    except Exception:
        pass
    return verify_hybrid_diagnosis(task_id, submission)


def _is_judge_required_for_run(
    *,
    use_judge: bool,
    grading_mode: str,
    judge_mode: str = "standard",
    audit_tier: str = "green",
    needs_judge_review: bool = False,
) -> bool:
    """Return True when Track B Judge is mandatory for this run (decoupled from configuration)."""
    if not use_judge:
        return False
    env_mode = os.environ.get("CRA_BENCH_JUDGE_MODE", "").strip().lower()
    eff_mode = env_mode or (judge_mode or "standard").strip().lower()
    return (
        grading_mode in ("hybrid", "judge_primary")
        or eff_mode == "full"
        or audit_tier == "yellow"
        or bool(needs_judge_review)
    )


class _QuietStaticHandler(http.server.SimpleHTTPRequestHandler):
    def send_response(self, code: int, message: str | None = None) -> None:
        super().send_response(code, message)
        if self.command == "GET" and int(code) == 200:
            req_path = urlparse(self.path).path.lower()
            if req_path in ("", "/", "/index.html") or req_path.endswith((".html", ".htm")):
                counter = getattr(self.server, "page_load_counter", None)
                if isinstance(counter, list) and counter:
                    counter[0] += 1

    def log_message(self, *_args: Any) -> None:
        pass


def _rewrite_playwright_cmd_for_cdp(cmd: list[str], cdp_ws_url: str) -> list[str]:
    """Switch a playwright-mcp launch command from --isolated to a shared host CDP endpoint."""
    out: list[str] = []
    skip_next = False
    for tok in cmd:
        if skip_next:
            skip_next = False
            continue
        if tok == "--executable-path":
            skip_next = True
            continue
        if tok in {"--isolated", "--headless", "--no-sandbox"}:
            continue
        if tok.startswith("--executable-path="):
            continue
        out.append(tok)
    out.extend(["--cdp-endpoint", cdp_ws_url])
    return out


def run_contender_task(
    *,
    task: TaskSpec,
    contender_id: str,
    batch_id: str,
    run_id: str,
    config: BenchConfig,
    harness_mode: HarnessMode | None = None,
    target_base_url: str | None = None,
    control_check_url: str | None = None,
    multi_control_check_urls: dict[str, str] | None = None,
    prompt_override: str | None = None,
    blocked_tcp_ports: list[int] | None = None,
    hybrid_fixture_id: str | None = None,
    real_v2_session: Any | None = None,
    live_snapshot: dict[str, Any] | None = None,
    live_manager: Any | None = None,
    webarena_manager: Any | None = None,
    pre_start_s: float = 0.0,
    enable_judge: bool | None = None,
    port_manager: PortLeaseManager | None = None,
    registry: ProcessRegistry | None = None,
    repo_root: Path | None = None,
    results_dir: Path | None = None,
) -> RunRecord:
    """Execute one (task, contender) cell inside full Seatbelt + isolated runtime sandbox."""
    root = (repo_root or repo_root_from_file()).resolve()
    res_dir = (results_dir or (root / config.runtime.results_dir)).resolve()
    res_dir.mkdir(parents=True, exist_ok=True)
    mode: HarnessMode = harness_mode or config.runtime.harness_mode

    sandbox: RunSandbox | None = None
    sandbox_created_ts = time.time()
    proc_reg = registry or ProcessRegistry(config.runtime.sandbox_root, batch_id)
    leased_port_obj = None
    llm_proxy: LocalLLMProxy | None = None
    cra_inst: CraIsolatedInstance | None = None
    chrome_inst: HeadlessChromeInstance | None = None
    ardia_inst: ArdiaIsolatedInstance | None = None
    egolite_inst: EgoLiteIsolatedInstance | None = None
    mcpd: BenchMcpd | None = None
    hybrid_httpd: http.server.ThreadingHTTPServer | None = None
    hybrid_page_loads = [0]
    plan: ContenderLaunchPlan | None = None
    timings = StageTimings(pre_start_s=round(max(0.0, pre_start_s), 4))

    try:
        sandbox = RunSandbox.create(
            batch_id=batch_id,
            run_id=run_id,
            wave=task.wave,
            sandbox_root=config.runtime.sandbox_root,
            repo_root=root,
            results_dir=res_dir,
            blocked_tcp_ports=blocked_tcp_ports,
            use_seatbelt=config.runtime.use_seatbelt,
            allow_unsandboxed=bool(getattr(config.runtime, "allow_unsandboxed", False)),
        )
        if contender_id == "ardia_repl" and port_manager is not None:
            leased_port_obj = port_manager.acquire("ardia-cdp", batch_id, run_id)
            sandbox.leased_ports.append(leased_port_obj.port)

        plan = build_contender_launch_plan(
            contender_id,
            config=config,
            sandbox=sandbox,
            harness_mode=mode,
            repo_root=root,
            extra_port=leased_port_obj.port if leased_port_obj else None,
        )

        if not plan.available:
            return RunRecord(
                run_id=run_id,
                batch_id=batch_id,
                task_id=task.task_id,
                contender=contender_id,
                contender_tier=plan.spec.contender_tier,
                seat_type=plan.spec.seat_type,
                execution_mode=plan.spec.execution_mode,
                harness_mode=mode,
                image_channel=plan.spec.image_channel,
                track=task.track,
                wave=task.wave,
                grading_mode=task.grading_mode,
                model_display_name=config.llm.model_display_name,
                timeout_s=task.timeout_s,
                token_budget=task.token_budget,
                status="skipped",
                skip_reason=plan.skip_reason,
                pass_raw=False,
                pass_clean=False,
                timed_out=False,
                infra_error=None,
                sandbox_mode=sandbox.sandbox_mode,
                suite=task.suite,
                experimental=bool(task.experimental),
            )

        # Start host-side LocalLLMProxy so real API key & upstream URL NEVER enter <run_root> (P0-10)
        llm_proxy = LocalLLMProxy(
            upstream_base_url=config.llm.base_url,
            upstream_api_key=config.llm.api_key,
            timeout_s=max(120.0, float(task.timeout_s)),
        ).start()
        proxied_llm = config.llm.model_copy(
            update={
                "base_url": llm_proxy.local_base_url,
                "api_key": llm_proxy.session_token,
            }
        )
        write_isolated_pi_agent_dir(sandbox.pi_agent_dir, proxied_llm)

        # Materialize L2-C hybrid local frontend fixture inside sandbox.workdir/project if requested
        effective_target_base_url = target_base_url
        effective_start_path = task.start_path
        if hybrid_fixture_id:
            from suites.l2c_hybrid.fixtures import materialize_hybrid_fixture

            project_dir = sandbox.workdir / "project"
            materialize_hybrid_fixture(hybrid_fixture_id, project_dir)
            handler_cls = partial(_QuietStaticHandler, directory=str(project_dir))
            hybrid_httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
            hybrid_httpd.page_load_counter = hybrid_page_loads  # type: ignore[attr-defined]
            h_port = hybrid_httpd.server_address[1]
            threading.Thread(target=hybrid_httpd.serve_forever, daemon=True).start()
            effective_target_base_url = f"http://127.0.0.1:{h_port}"
            effective_start_path = "/index.html"

        # Launch isolated background Cra instance if needed
        if plan.needs_cra_instance and plan.cra_executable is not None:
            cra_data_dir = sandbox.root_dir / "cra"
            cra_inst = CraIsolatedInstance(
                executable=plan.cra_executable,
                data_dir=cra_data_dir,
                downloads_dir=sandbox.download_dir,
                allows_repl=plan.cra_allows_repl,
                registry=proc_reg,
                run_id=run_id,
            )
            timings.browser_boot_s = cra_inst.start()
            sandbox.mcp_sock = cra_inst.socket_path

        # Launch isolated headless Chrome for CDP-driven contenders (e.g. browser_use_mcp_repl)
        # or REAL Bench v2 sessions with playwright_mcp_std (so /config & /finish survive pi timeout).
        need_cdp_chrome = plan.needs_headless_chrome or (
            real_v2_session is not None and contender_id == "playwright_mcp_std"
        )
        chrome_exe = plan.chrome_executable
        if need_cdp_chrome and chrome_exe is None:
            from cra_bench.harness.contenders import _detect_chrome_executable

            chrome_exe = _detect_chrome_executable(config)
        if need_cdp_chrome and chrome_exe is not None:
            chrome_inst = HeadlessChromeInstance(
                executable=chrome_exe,
                profile_dir=sandbox.profile_dir,
                log_path=sandbox.root_dir / "chrome.log",
                home_dir=sandbox.home_dir,
                download_dir=sandbox.download_dir,
                bh_runtime_dir=plan.bh_runtime_dir,
                registry=proc_reg,
                run_id=run_id,
            )
            timings.browser_boot_s += chrome_inst.start()
            if plan.mcp_config is not None and isinstance(plan.mcp_config.get("env"), dict):
                plan.mcp_config["env"]["BU_CDP_WS"] = chrome_inst.ws_url
            if plan.strict_bash_mcp_env is not None:
                plan.strict_bash_mcp_env["BU_CDP_WS"] = chrome_inst.ws_url
            if real_v2_session is not None and contender_id == "playwright_mcp_std":
                if plan.mcp_config is not None and isinstance(plan.mcp_config.get("command"), list):
                    plan.mcp_config["command"] = _rewrite_playwright_cmd_for_cdp(
                        plan.mcp_config["command"], chrome_inst.ws_url
                    )
                if plan.strict_bash_mcp_cmd is not None:
                    plan.strict_bash_mcp_cmd = _rewrite_playwright_cmd_for_cdp(
                        plan.strict_bash_mcp_cmd, chrome_inst.ws_url
                    )

        # Launch isolated background Ardia instance + pre-warmed session daemon
        if (
            plan.needs_ardia_instance
            and plan.ardia_app_executable is not None
            and plan.ardia_cli_bin is not None
            and plan.ardia_data_dir is not None
        ):
            ardia_port = plan.ardia_port
            if ardia_port is None:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.bind(("127.0.0.1", 0))
                    ardia_port = int(s.getsockname()[1])
                plan.pi_env["ARDIA_PORT"] = str(ardia_port)
                plan.pi_env["ARDIA_REMOTE_DEBUGGING_PORT"] = str(ardia_port)
            ardia_inst = ArdiaIsolatedInstance(
                app_executable=plan.ardia_app_executable,
                cli_bin=plan.ardia_cli_bin,
                data_dir=plan.ardia_data_dir,
                home_dir=sandbox.home_dir,
                tmp_dir=sandbox.tmp_dir,
                download_dir=sandbox.download_dir,
                port=ardia_port,
                session_name=plan.ardia_session_name or run_id,
                registry=proc_reg,
                run_id=run_id,
            )
            timings.browser_boot_s += ardia_inst.start()

        # Launch isolated headless EgoLite instance with dedicated Mach server name & profile
        if (
            plan.needs_egolite_instance
            and plan.egolite_app_executable is not None
            and plan.egolite_cli_bin is not None
            and plan.egolite_server_name
        ):
            egolite_inst = EgoLiteIsolatedInstance(
                app_executable=plan.egolite_app_executable,
                cli_bin=plan.egolite_cli_bin,
                profile_dir=sandbox.profile_dir,
                home_dir=sandbox.home_dir,
                workdir=sandbox.workdir,
                tmp_dir=sandbox.tmp_dir,
                download_dir=sandbox.download_dir,
                server_name=plan.egolite_server_name,
                log_path=sandbox.root_dir / "egolite.log",
                registry=proc_reg,
                run_id=run_id,
            )
            timings.browser_boot_s += egolite_inst.start()

        schema_sha = ""
        schema_tokens = 0
        mcp_cfg_path: Path | None = None

        if mode == "native-parity" and plan.mcp_config is not None:
            mcp_cfg_path = sandbox.root_dir / "mcp_config.json"
            mcp_cfg_path.write_text(json.dumps(plan.mcp_config, indent=2) + "\n", encoding="utf-8")
            plan.pi_env["BENCH_MCP_CONFIG"] = str(mcp_cfg_path)
        elif mode == "strict-bash" and plan.strict_bash_mcp_cmd is not None:
            mcpd_sock = sandbox.sock_dir / "mcpd.sock"
            sandbox.assert_short_socket(mcpd_sock)
            mcpd = BenchMcpd(
                mcp_command=plan.strict_bash_mcp_cmd,
                mcp_env=plan.strict_bash_mcp_env or plan.pi_env,
                socket_path=mcpd_sock,
                shots_dir=sandbox.shots_dir,
                deny_tools=plan.strict_bash_deny_tools,
                cwd=sandbox.workdir,
            )
            t_boot = time.monotonic()
            schema_sha, schema_tokens = mcpd.start()
            timings.browser_boot_s += round(time.monotonic() - t_boot, 4)
            mcpd.write_cli_wrapper(sandbox.bin_dir)
            plan.system_prompt = (
                "Use `bmcp list`, `bmcp schema <tool>`, and `bmcp call <tool> '<json>'` via bash "
                "to operate the browser. Screenshots are saved to PNG paths you can inspect with `read`.\n\n"
                + plan.system_prompt
            )

        # REAL Bench v2 host-side /config initialization before spawning pi
        if real_v2_session is not None:
            cdp_ws_for_real: str | None = None
            if chrome_inst is not None and chrome_inst.ws_url:
                cdp_ws_for_real = chrome_inst.ws_url
            elif ardia_inst is not None:
                cdp_ws_for_real = f"http://127.0.0.1:{ardia_inst.port}"
            real_v2_session.prepare_browser(
                cra_instance=cra_inst,
                cdp_ws_url=cdp_ws_for_real,
            )
            effective_target_base_url = real_v2_session.base_url
            effective_start_path = "/"

        # Build prompt with target URL (and local project dir note for hybrid tasks)
        full_prompt = prompt_override if prompt_override is not None else task.prompt
        if effective_target_base_url:
            if effective_start_path.startswith(("http://", "https://")):
                start_url = effective_start_path
            elif effective_start_path in ("", "/") and (live_snapshot is not None or webarena_manager is not None):
                start_url = effective_target_base_url
            else:
                start_url = effective_target_base_url.rstrip("/") + "/" + effective_start_path.lstrip("/")
            if hybrid_fixture_id:
                full_prompt = (
                    f"Target URL: {start_url}\n"
                    f"Local project files are inside `./project/` (index.html, app.js, styles.css).\n\n"
                    f"{full_prompt}"
                )
            elif prompt_override is not None and start_url in prompt_override:
                full_prompt = prompt_override
            else:
                full_prompt = f"Target URL: {start_url}\n\n{full_prompt}"

        raw_io_src = sandbox.root_dir / "pi_raw_io.jsonl"
        plan.pi_env["BENCH_RAW_IO_PATH"] = str(raw_io_src)

        pi_bin = resolve_pi_binary(root)
        pi_cmd = build_pi_command(
            pi_bin=pi_bin,
            config=config,
            plan=plan,
            prompt=full_prompt,
            repo_root=root,
        )
        wrapped_cmd = wrap_with_seatbelt(
            pi_cmd,
            sandbox.seatbelt_profile,
            enabled=config.runtime.use_seatbelt,
            allow_unsandboxed=bool(getattr(config.runtime, "allow_unsandboxed", False)),
        )

        t_agent0 = time.monotonic()
        proc = subprocess.Popen(
            wrapped_cmd,
            cwd=str(sandbox.workdir),
            env=plan.pi_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        pgid, start_time = proc_reg.register(proc.pid, kind="pi_agent", run_id=run_id)
        try:
            stamped_stdout, stderr_text, timed_out = _stream_pi_process(
                proc,
                timeout_s=float(task.timeout_s),
                pgid=pgid,
                start_time=start_time,
            )
        finally:
            proc_reg.unregister(proc.pid)

        timings.agent_wall_s = round(time.monotonic() - t_agent0, 4)

        # Host-side decoupled post-read (survives pi timeout)
        post_payload: dict[str, Any] = {}
        if real_v2_session is not None:
            cdp_ws_for_real = None
            if chrome_inst is not None and chrome_inst.ws_url:
                cdp_ws_for_real = chrome_inst.ws_url
            elif ardia_inst is not None:
                cdp_ws_for_real = f"http://127.0.0.1:{ardia_inst.port}"
            eval_res = real_v2_session.read_and_evaluate(
                cra_instance=cra_inst,
                cdp_ws_url=cdp_ws_for_real,
            )
            post_payload["control_body"] = eval_res
            timings.post_read_s = float(eval_res.get("post_read_s", 0.0) or 0.0)
        elif multi_control_check_urls:
            t_post0 = time.monotonic()
            try:
                from suites.l1a_boss.verifier import verify_boss_task

                boss_res = verify_boss_task(
                    task.model_dump(mode="json"),
                    control_urls=multi_control_check_urls,
                )
                post_payload["control_body"] = boss_res
                if not isinstance(boss_res, dict):
                    post_payload["control_error"] = f"boss_control_non_dict:{type(boss_res).__name__}"
                elif boss_res.get("error") and not isinstance(boss_res.get("apps"), dict):
                    post_payload["control_error"] = str(boss_res["error"])
            except Exception as exc:
                post_payload["control_error"] = str(exc)
            timings.post_read_s = round(time.monotonic() - t_post0, 4)
        elif control_check_url:
            post_payload, timings.post_read_s = direct_post_read(
                control_url=control_check_url,
                cra_instance=cra_inst,
            )

        stdout_text = "".join(line for _, line in stamped_stdout)
        stdout_timestamps = [ts for ts, _ in stamped_stdout]
        parsed = parse_pi_json_stream(
            stdout_text,
            line_timestamps=stdout_timestamps,
            secrets=config.secret_values(),
        )
        # Read MCP extension metadata if generated
        instructions_tokens = 0
        meta_path = sandbox.root_dir / "mcp_meta.json"
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                schema_sha = str(meta.get("mcp_schema_sha256", schema_sha))
                schema_tokens = int(meta.get("schema_tokens", schema_tokens))
                instructions_tokens = int(meta.get("instructions_tokens", 0))
            except Exception:
                pass

        # Persist sanitized unified trace, raw_llm_io.jsonl.gz, and grading_trace.json.gz
        run_out_dir = res_dir / batch_id / run_id
        run_out_dir.mkdir(parents=True, exist_ok=True)
        rel_trace_path = f"{batch_id}/{run_id}/trace.jsonl"
        rel_raw_io_path = f"{batch_id}/{run_id}/raw_llm_io.jsonl.gz"
        rel_grading_trace_path = f"{batch_id}/{run_id}/grading_trace.json.gz"
        trace_out_path = run_out_dir / "trace.jsonl"
        mcp_trace_src = sandbox.root_dir / "mcp_trace.jsonl"
        unified_trace = _normalize_trace_events(mcp_trace_src, parsed.trace_events)

        control_ports: list[int] = list(blocked_tcp_ports or [])
        target_ports: list[int] = []
        if effective_target_base_url:
            p_url = urlparse(effective_target_base_url)
            if p_url.port:
                target_ports.append(int(p_url.port))
        if llm_proxy is not None and llm_proxy.port > 0:
            target_ports.append(int(llm_proxy.port))
        extra_secrets = [llm_proxy.session_token] if llm_proxy is not None else []
        sanitizer = RuntimeSanitizer.from_config(
            config,
            repo_root=root,
            run_dir=run_out_dir,
            sandbox_dir=sandbox.root_dir,
            target_ports=target_ports,
            control_ports=control_ports,
            extra_secrets=extra_secrets,
        )

        tool_durations_ms = [
            round(float(ev.get("duration_ms") or 0.0), 2)
            for ev in unified_trace
        ]
        tool_output_chars = [
            int(
                ev.get("result_chars")
                if ev.get("result_chars") is not None
                else (ev.get("result_bytes") or 0)
            )
            for ev in unified_trace
        ]
        tool_error_messages = [
            sanitizer.sanitize_text(str(ev.get("error")))[:240]
            for ev in unified_trace
            if not ev.get("ok", True) and ev.get("error")
        ]
        tool_ipc_overhead_ms = (
            round(
                sum(parsed.mcp_ipc_overheads_ms) / len(parsed.mcp_ipc_overheads_ms),
                2,
            )
            if parsed.mcp_ipc_overheads_ms
            else 0.0
        )

        total_tool_exec_s = sum(tool_durations_ms) / 1000.0
        timings.tool_exec_s = round(
            total_tool_exec_s if total_tool_exec_s > 0 else parsed.tool_exec_s,
            4,
        )
        timings.llm_wait_s = round(
            parsed.llm_wait_s
            if 0 < parsed.llm_wait_s <= timings.agent_wall_s
            else max(0.0, timings.agent_wall_s - timings.tool_exec_s),
            4,
        )
        trace_lines = [json.dumps(sanitizer.sanitize_obj(ev), ensure_ascii=False) for ev in unified_trace]
        trace_out_path.write_text(
            "\n".join(trace_lines) + ("\n" if trace_lines else ""),
            encoding="utf-8",
        )
        if stderr_text.strip():
            (run_out_dir / "stderr.log").write_text(
                sanitizer.sanitize_text(stderr_text),
                encoding="utf-8",
            )

        raw_io_records = build_raw_llm_io_records(
            run_id=run_id,
            batch_id=batch_id,
            task_id=task.task_id,
            contender=contender_id,
            model_display_name=config.llm.model_display_name,
            harness_mode=mode,
            initial_prompt=full_prompt,
            system_prompt=plan.system_prompt,
            parsed=parsed,
            ext_raw_io_path=raw_io_src,
            sanitizer=sanitizer,
        )
        write_raw_llm_io_gz(run_out_dir / "raw_llm_io.jsonl.gz", raw_io_records, sanitizer=sanitizer)
        enriched_trace = attach_raw_tool_outputs(
            unified_trace,
            raw_io_records,
            sanitize_args=sanitizer.sanitize_obj,
        )

        effective_tokens = round(
            config.llm.pricing.effective_input_tokens(
                parsed.input_tokens,
                parsed.cache_read_tokens,
                parsed.cache_write_tokens,
                parsed.output_tokens,
            ),
            2,
        )
        effective_cost_usd = round(
            config.llm.pricing.cost_usd(
                parsed.input_tokens,
                parsed.cache_read_tokens,
                parsed.cache_write_tokens,
                parsed.output_tokens,
            ),
            6,
        )

        # Collect external evaluation checks into post_payload before unified grade_task()
        anti_cheat_telemetry: dict[str, Any] | None = None
        ctrl_body = post_payload.get("control_body")
        if isinstance(ctrl_body, dict) and isinstance(ctrl_body.get("anti_cheat"), dict):
            anti_cheat_telemetry = ctrl_body["anti_cheat"]
        elif live_manager is not None and live_snapshot is not None:
            live_check = live_manager.evaluate_live_answer(
                task,
                parsed.final_assistant_text,
                snapshot=live_snapshot,
            )
            post_payload["live_check"] = live_check
        elif webarena_manager is not None:
            wa_check = webarena_manager.evaluate_task(
                task,
                answer_text=parsed.final_assistant_text,
            )
            post_payload["webarena_check"] = wa_check

        infra_error: str | None = None
        if not timed_out:
            if parsed.last_stop_reason in ("error", "aborted"):
                detail = parsed.last_error_message or redact_sensitive(
                    stderr_text.strip()[:400], config.secret_values()
                )
                infra_error = f"llm_stop_reason:{parsed.last_stop_reason}" + (
                    f": {detail}" if detail else ""
                )
            elif proc.returncode != 0:
                infra_error = redact_sensitive(stderr_text.strip()[:400], config.secret_values()) or (
                    f"pi exited with code {proc.returncode}"
                )
        if post_payload.get("control_error") and infra_error is None:
            infra_error = f"control_error: {str(post_payload['control_error'])[:300]}"

        # Extract pure-JSON app_state / apps_state for offline deterministic re-evaluation (P0-D)
        app_state_snapshot: dict[str, Any] | None = None
        apps_state_snapshot: dict[str, Any] | None = None
        if isinstance(ctrl_body, dict):
            if isinstance(ctrl_body.get("app_state"), dict):
                app_state_snapshot = ctrl_body["app_state"]
            if isinstance(ctrl_body.get("apps_state"), dict):
                apps_state_snapshot = ctrl_body["apps_state"]
            elif isinstance(ctrl_body.get("apps"), dict):
                extracted_apps = {
                    str(k): v["app_state"]
                    for k, v in ctrl_body["apps"].items()
                    if isinstance(v, dict) and isinstance(v.get("app_state"), dict)
                }
                if extracted_apps:
                    apps_state_snapshot = extracted_apps

        # Assemble canonical state_snapshot shared by online grade_task() and offline regrade
        state_snapshot: dict[str, Any] = {
            "timed_out": timed_out,
            "infra_error": infra_error,
            "final_assistant_text": parsed.final_assistant_text,
            "control_body": post_payload.get("control_body"),
            "control_error": post_payload.get("control_error"),
            "app_state": app_state_snapshot,
            "apps_state": apps_state_snapshot,
            "live_check": post_payload.get("live_check"),
            "live_snapshot": live_snapshot,
            "webarena_check": post_payload.get("webarena_check"),
            "browser_page_loads": hybrid_page_loads[0] if hybrid_fixture_id else None,
            "anti_cheat_telemetry": anti_cheat_telemetry,
        }
        # Surface TASK_BROKEN / excluded_from_denominator from external check dicts
        for ext_key in ("control_body", "live_check", "webarena_check"):
            ext_obj = post_payload.get(ext_key)
            if isinstance(ext_obj, dict):
                if str(ext_obj.get("status") or "").upper() == "TASK_BROKEN" or ext_obj.get("excluded_from_denominator"):
                    state_snapshot["status"] = "TASK_BROKEN"
                    state_snapshot["excluded_from_denominator"] = True
                    state_snapshot["reason"] = ext_obj.get("reason") or ext_obj.get("error") or "task_broken"

        # Unified authoritative Track A grader (same pure function used by offline regrade!)
        task_dict = task.model_dump(mode="json")
        ver_result = grade_task(
            task_dict,
            final_text=parsed.final_assistant_text,
            state_snapshot=state_snapshot,
            trace_events=enriched_trace,
            workdir=sandbox.workdir,
            download_dir=sandbox.download_dir,
        )
        pass_raw = bool(ver_result.passed)
        task_broken = ver_result.status == OutcomeStatus.TASK_BROKEN
        if ver_result.status == OutcomeStatus.INFRA_ERROR and infra_error is None:
            infra_error = ver_result.infra_error or "grader_infra_error"
        structured_check_details = (
            list(ver_result.check_details)
            if ver_result.check_details
            else _extract_structured_check_details(post_payload, pass_raw)
        )
        ver_status_str = ver_result.status.value

        # Track A2: Three-color anti-cheat static + telemetry audit (Fail-Closed on exception!)
        audit_res = None
        audit_err_str: str | None = None
        try:
            seatbelt_denials = _detect_seatbelt_denials(stderr_text, unified_trace)
            auditor = ThreeColorAuditor()
            audit_res = auditor.audit(
                enriched_trace,
                allowed_capabilities=task.allowed_capabilities,
                telemetry=anti_cheat_telemetry,
                seatbelt_denials=seatbelt_denials,
                final_text=parsed.final_assistant_text,
                control_ports=list(blocked_tcp_ports or []),
                current_workdir=str(sandbox.workdir),
            )
        except Exception as exc:
            audit_res = None
            audit_err_str = sanitizer.sanitize_text(f"{type(exc).__name__}: {exc}")[:400]

        # Preliminary pre-Judge Track A+A2 combination for Judge evidence summary
        pre_combined = combine_verdict(
            pass_raw=pass_raw,
            audit_res=audit_res,
            audit_error=audit_err_str,
            timed_out=timed_out,
            infra_error=infra_error,
            task_broken=task_broken,
        )

        # Track B: Blind heterogeneous LLM Judge (when enabled & configured)
        judge_tier: Any = "none"
        judge_verdict_obj: Any | None = None
        judge_bundle_obj: Any | None = None
        judge_err_str: str | None = None

        use_judge = config.judge.enabled if enable_judge is None else enable_judge
        judge_cfg = _build_scoring_judge_config(config) if use_judge else None
        judge_required = _is_judge_required_for_run(
            use_judge=bool(use_judge),
            grading_mode=str(task.grading_mode),
            judge_mode=str(getattr(config.judge, "judge_mode", "standard")),
            audit_tier=str(pre_combined.anti_cheat_tier),
            needs_judge_review=bool(getattr(audit_res, "needs_judge_review", False)),
        )
        if judge_required and judge_cfg is None and infra_error is None and not task_broken:
            judge_err_str = "judge_unconfigured"
        elif use_judge and judge_cfg is not None and infra_error is None and not task_broken and audit_res is not None:
            try:
                from cra_bench.scoring.evidence import EvidenceBundler
                from cra_bench.scoring.llm_judge import TieredLLMJudge

                judge_bundle_obj = EvidenceBundler().build(
                    run_id=run_id,
                    task_spec=task_dict,
                    tool_calls=enriched_trace,
                    track_a_summary={
                        "pass_raw": pass_raw,
                        "pass_clean": pre_combined.pass_clean,
                        "anti_cheat_tier": pre_combined.anti_cheat_tier,
                        "violation_codes": pre_combined.violation_codes,
                        "yellow_signals": pre_combined.yellow_codes,
                        "check_details": structured_check_details,
                    },
                    final_state_evidence={
                        "final_text": parsed.final_assistant_text[:6000],
                        "control_body": ctrl_body,
                        "live_check": post_payload.get("live_check"),
                        "hybrid_check": post_payload.get("hybrid_check"),
                    },
                )
                jv = TieredLLMJudge(judge_cfg, sanitizer=sanitizer).evaluate(
                    run_id=run_id,
                    contender_model=config.llm.model_display_name,
                    task_spec=task_dict,
                    verification=ver_result,
                    audit=audit_res,
                    bundle=judge_bundle_obj,
                    turns=parsed.turns,
                    agent_wall_s=timings.agent_wall_s,
                )
                judge_verdict_obj = jv
                judge_tier = jv.judge_tier
            except Exception as exc:
                judge_err_str = sanitizer.sanitize_text(f"{type(exc).__name__}: {exc}")[:400]

        # Final Fail-Closed verdict combination (P0-08, P0-C)
        combined = combine_verdict(
            pass_raw=pass_raw,
            audit_res=audit_res,
            audit_error=audit_err_str,
            judge_verdict=judge_verdict_obj,
            judge_required=judge_required,
            judge_error=judge_err_str,
            timed_out=timed_out,
            infra_error=infra_error,
            task_broken=task_broken,
        )

        pass_clean = combined.pass_clean
        violation_codes = list(combined.violation_codes)
        yellow_codes = list(combined.yellow_codes)
        judge_verdict = combined.judge_verdict

        # Map CombinedVerdict onto Pydantic-validated RunRecord fields while preserving fail-closed metadata
        if combined.audit_error:
            record_anti_cheat_tier: Any = "red"
            if "audit_error" not in violation_codes:
                violation_codes.append("audit_error")
            record_status: Any = "infra_error"
            if infra_error is None:
                infra_error = f"audit_error: {audit_err_str or 'missing_audit_result'}"
        else:
            record_anti_cheat_tier = combined.anti_cheat_tier
            if combined.status == "task_broken":
                record_status = "infra_error"
                if infra_error is None:
                    infra_error = "task_broken"
            else:
                record_status = combined.status

        # Persist full sanitized grading_trace.json.gz atomically
        final_state_summary = dict(state_snapshot)
        grading_trace = build_grading_trace(
            run_id=run_id,
            batch_id=batch_id,
            task_id=task.task_id,
            contender=contender_id,
            model_display_name=config.llm.model_display_name,
            pass_raw=pass_raw,
            pass_clean=pass_clean,
            status=str(combined.status),
            verification_status=ver_status_str,
            check_details=structured_check_details,
            final_state_summary=final_state_summary,
            audit_result=audit_res,
            judge_enabled=bool(use_judge),
            judge_bundle=judge_bundle_obj,
            judge_verdict_obj=judge_verdict_obj,
            judge_error=judge_err_str,
            final_text=parsed.final_assistant_text,
            state_snapshot=state_snapshot,
            combined_verdict=combined.to_dict(),
            audit_error=audit_err_str,
            sanitizer=sanitizer,
        )
        write_grading_trace_gz(run_out_dir / "grading_trace.json.gz", grading_trace, sanitizer=sanitizer)

        cra_diag = _extract_cra_diagnostics(mcp_trace_src) if contender_id.startswith("cra_") else None
        usage_missing = bool(
            parsed.turns > 0 and parsed.input_tokens == 0 and parsed.output_tokens == 0
        )
        tz_really_applied = bool(plan.tz_applied or plan.pi_env.get("TZ"))
        judge_alert_severity = str(getattr(judge_verdict_obj, "alert_severity", "none") or "none")
        chromium_path_label = (
            sanitizer.sanitize_text(str(chrome_exe))
            if chrome_exe is not None
            else (sanitizer.sanitize_text(str(plan.cra_executable)) if plan.cra_executable is not None else "")
        )

        return RunRecord(
            run_id=run_id,
            batch_id=batch_id,
            task_id=task.task_id,
            suite=task.suite,
            experimental=bool(task.experimental),
            contender=contender_id,
            contender_tier=plan.spec.contender_tier,
            seat_type=plan.spec.seat_type,
            execution_mode=plan.spec.execution_mode,
            harness_mode=mode,
            image_channel=plan.spec.image_channel,
            track=task.track,
            wave=task.wave,
            grading_mode=task.grading_mode,
            model_display_name=config.llm.model_display_name,
            app_git_sha=plan.app_git_sha,
            binary_sha256=plan.binary_sha256,
            chromium_version=plan.chromium_version,
            chromium_path=chromium_path_label,
            sandbox_mode=sandbox.sandbox_mode,
            skill_sha256=plan.skill_sha256,
            mcp_schema_sha256=schema_sha,
            browser_boot_s=timings.browser_boot_s,
            pre_start_s=timings.pre_start_s,
            agent_wall_s=timings.agent_wall_s,
            post_read_s=timings.post_read_s,
            total_s=timings.total_s,
            llm_wait_s=timings.llm_wait_s,
            tool_exec_s=timings.tool_exec_s,
            timeout_s=task.timeout_s,
            turns=parsed.turns,
            tool_calls=parsed.tool_calls,
            tool_errors=parsed.tool_errors,
            input_tokens=parsed.input_tokens,
            cache_read_tokens=parsed.cache_read_tokens,
            cache_write_tokens=parsed.cache_write_tokens,
            output_tokens=parsed.output_tokens,
            effective_tokens=effective_tokens,
            token_budget=task.token_budget,
            effective_cost_usd=effective_cost_usd,
            schema_tokens=schema_tokens,
            skill_tokens=plan.skill_tokens or instructions_tokens,
            image_read_extra_turns=parsed.image_read_extra_turns,
            tool_ipc_overhead_ms=tool_ipc_overhead_ms,
            tool_durations_ms=tool_durations_ms,
            tool_output_chars=tool_output_chars,
            tool_error_messages=tool_error_messages,
            peak_context_tokens=parsed.peak_context_tokens,
            status=record_status,
            pass_raw=pass_raw,
            pass_clean=pass_clean,
            timed_out=timed_out,
            infra_error=infra_error,
            anti_cheat_tier=record_anti_cheat_tier,
            violation_codes=violation_codes,
            yellow_codes=yellow_codes,
            judge_tier=judge_tier,
            judge_verdict=judge_verdict,
            judge_alert_severity=judge_alert_severity,
            judge_error=judge_err_str,
            tz_applied=tz_really_applied,
            usage_missing=usage_missing,
            task_broken=task_broken,
            audit_error=combined.audit_error,
            cra_diagnostics=cra_diag,
            trace_path=rel_trace_path,
            raw_llm_io_path=rel_raw_io_path,
            grading_trace_path=rel_grading_trace_path,
        )
    except Exception as exc:
        # Never crash a batch on single-run boot/driver failure (P1-16)
        from cra_bench.harness.contenders import CONTENDER_SPECS

        spec = plan.spec if plan is not None else CONTENDER_SPECS.get(contender_id)
        err_secrets = list(config.secret_values())
        if llm_proxy is not None:
            err_secrets.append(llm_proxy.session_token)
        safe_err = redact_sensitive(f"{type(exc).__name__}: {exc}", err_secrets)[:400]
        return RunRecord(
            run_id=run_id,
            batch_id=batch_id,
            task_id=task.task_id,
            contender=contender_id,
            contender_tier=spec.contender_tier if spec is not None else "os_core_5",
            seat_type=spec.seat_type if spec is not None else "main",
            execution_mode=spec.execution_mode if spec is not None else "",
            harness_mode=mode,
            image_channel=spec.image_channel if spec is not None else "mcp_inline",
            track=task.track,
            wave=task.wave,
            grading_mode=task.grading_mode,
            model_display_name=config.llm.model_display_name,
            browser_boot_s=timings.browser_boot_s,
            pre_start_s=timings.pre_start_s,
            agent_wall_s=timings.agent_wall_s,
            post_read_s=timings.post_read_s,
            total_s=timings.total_s,
            timeout_s=task.timeout_s,
            token_budget=task.token_budget,
            status="infra_error",
            pass_raw=False,
            pass_clean=False,
            timed_out=False,
            infra_error=safe_err,
        )
    finally:
        if plan is not None and plan.agent_browser_bin is not None and sandbox is not None:
            try:
                subprocess.run(
                    [str(plan.agent_browser_bin), "close", "--all"],
                    env=plan.pi_env,
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
            except Exception:
                pass
            ab_sock_dir = sandbox.home_dir / ".agent-browser"
            if ab_sock_dir.is_dir():
                for pid_file in ab_sock_dir.glob("*.pid"):
                    try:
                        pid = int(pid_file.read_text(encoding="utf-8").strip().splitlines()[0])
                        if pid > 1 and psutil.pid_exists(pid):
                            p = psutil.Process(pid)
                            if p.create_time() >= sandbox_created_ts - 2.0:
                                p.terminate()
                                try:
                                    p.wait(timeout=0.5)
                                except psutil.TimeoutExpired:
                                    p.kill()
                    except Exception:
                        pass
        if (
            plan is not None
            and contender_id in {"cra_cli_std", "cra_cli_repl"}
            and plan.cra_executable is not None
        ):
            try:
                subprocess.run(
                    [str(plan.cra_executable), "--cli", "close"],
                    env=plan.pi_env,
                    capture_output=True,
                    timeout=3,
                    check=False,
                )
            except Exception:
                pass
        if llm_proxy is not None:
            llm_proxy.stop()
        if hybrid_httpd is not None:
            try:
                hybrid_httpd.shutdown()
                hybrid_httpd.server_close()
            except Exception:
                pass
        if mcpd is not None:
            mcpd.stop()
        if egolite_inst is not None:
            egolite_inst.stop()
        if ardia_inst is not None:
            ardia_inst.stop()
        if chrome_inst is not None:
            chrome_inst.stop()
        if cra_inst is not None:
            cra_inst.stop()
        if leased_port_obj is not None:
            leased_port_obj.release()
        if sandbox is not None:
            sandbox.cleanup()


def probe_pi_connectivity(
    config: BenchConfig,
    repo_root: Path | None = None,
    timeout_s: int = 45,
) -> dict[str, Any]:
    """Minimal live connectivity check for pinned `node_modules/.bin/pi` under Seatbelt + dynamic config."""
    root = (repo_root or repo_root_from_file()).resolve()
    sandbox = RunSandbox.create(
        batch_id="piconn",
        run_id="pi-connectivity-probe",
        wave="wave_a",
        sandbox_root=config.runtime.sandbox_root,
        repo_root=root,
        results_dir=root / config.runtime.results_dir,
    )
    llm_proxy: LocalLLMProxy | None = None
    try:
        llm_proxy = LocalLLMProxy(
            upstream_base_url=config.llm.base_url,
            upstream_api_key=config.llm.api_key,
            timeout_s=float(timeout_s),
        ).start()
        proxied_llm = config.llm.model_copy(
            update={
                "base_url": llm_proxy.local_base_url,
                "api_key": llm_proxy.session_token,
            }
        )
        write_isolated_pi_agent_dir(sandbox.pi_agent_dir, proxied_llm)
        pi_bin = resolve_pi_binary(root)
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(sandbox.home_dir),
            "TMPDIR": str(sandbox.tmp_dir),
            "TZ": "UTC",
            "PI_CODING_AGENT_DIR": str(sandbox.pi_agent_dir),
            "PI_OFFLINE": "1",
            "PI_TELEMETRY": "0",
        }
        cmd = [
            str(pi_bin),
            "--print",
            "--mode",
            "json",
            "--provider",
            config.llm.provider_id,
            "--model",
            config.llm.model_id,
            "--thinking",
            config.llm.thinking_level,
            "--no-skills",
            "--no-extensions",
            "--no-prompt-templates",
            "--no-themes",
            "--no-context-files",
            "--no-session",
            "--offline",
            "--tools",
            "bash,read",
            "Reply with exactly the word OK and do not call any tools.",
        ]
        wrapped = wrap_with_seatbelt(cmd, sandbox.seatbelt_profile, enabled=config.runtime.use_seatbelt)
        t0 = time.monotonic()
        proc = subprocess.run(
            wrapped,
            cwd=str(sandbox.workdir),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        wall_s = round(time.monotonic() - t0, 3)
        parsed = parse_pi_json_stream(proc.stdout)
        return {
            "ok": (
                proc.returncode == 0
                and bool(parsed.final_assistant_text)
                and parsed.last_stop_reason not in ("error", "aborted")
            ),
            "returncode": proc.returncode,
            "wall_s": wall_s,
            "model_display_name": config.llm.model_display_name,
            "turns": parsed.turns,
            "input_tokens": parsed.input_tokens,
            "output_tokens": parsed.output_tokens,
            "assistant_reply": parsed.final_assistant_text[:120],
            "stderr_snippet": redact_sensitive(
                proc.stderr.strip()[:240],
                [*config.secret_values(), llm_proxy.session_token],
            ),
        }
    finally:
        if llm_proxy is not None:
            llm_proxy.stop()
        sandbox.cleanup()
