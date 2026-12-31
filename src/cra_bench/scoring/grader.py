"""Single authoritative pure task grader for Cra Browser Bench (online & offline).

Both online execution (``pi_driver.py``) and offline re-grading (``regrade.py``) call
:func:`grade_task` so deterministic Track A grading executes the exact same code path
from persisted inputs without launching a browser.

Covers all 118 Phase 1 core local tasks:
- ``l1a_ardia_anchor`` (8, ``control_api``)
- ``l1a_cra_ui_hell`` (13, ``control_api``)
- ``l1a_xinglan_workspace`` (13, ``control_api``)
- ``l1a_vault_flow`` (10, ``control_api``)
- ``l1a_devlab_debug`` (12, ``control_api``)
- ``l1a_boss`` (20: 14 ``control_api`` + 6 ``boss_multi_control_api``)
- ``l1a_apex`` (30, ``control_api``)
- ``l2c_hybrid_dev`` (12, ``hybrid_bug_diagnosis`` with mandatory browser evidence gate)

Also supports native ``DeterministicVerifier`` check types and Phase 2 experimental
external suites (``l1b_webarena``, ``l1c_real_v2``, ``l2a_live_web``, ``l2b_live_cn``)
so there is zero divergent grading logic across the codebase.
"""

from __future__ import annotations

import copy
import json
import math
import re
import shlex
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cra_bench.scoring.evidence import tool_output_text
from cra_bench.scoring.normalize import normalize_text
from cra_bench.scoring.verifier import (
    DeterministicVerifier,
    OutcomeStatus,
    VerificationResult,
    _semantic_equal,
    detect_infra_error,
    extract_json_from_text,
    normalize_number,
)

LOCAL_CORE_SUITES: frozenset[str] = frozenset(
    {
        "l1a_ardia_anchor",
        "l1a_cra_ui_hell",
        "l1a_xinglan_workspace",
        "l1a_vault_flow",
        "l1a_devlab_debug",
        "l1a_boss",
        "l1a_apex",
        "l2c_hybrid_dev",
    }
)

_VERIFIER_NATIVE_TYPES: frozenset[str] = frozenset(
    {
        "exact_text",
        "normalized_text",
        "shortcut",
        "numeric",
        "date",
        "json_match",
        "set_match",
        "backend_diff",
        "dom_scoped",
        "url_match",
        "file_hash",
        "composite",
    }
)

# Local non-browser tools that cannot prove browser interaction by themselves
_PURE_LOCAL_TOOLS: frozenset[str] = frozenset(
    {
        "read",
        "write",
        "edit",
        "grep",
        "find",
        "ls",
        "glob",
        "bash",
        "shell",
        "exec_command",
        "run_command",
        "terminal",
    }
)

# Explicit MCP / native browser tools (normalized name after stripping namespace prefixes)
_BROWSER_TOOL_KEYWORDS: tuple[str, ...] = (
    "page_",
    "browser_",
    "navigate",
    "goto",
    "open_url",
    "click",
    "fill",
    "type",
    "press_key",
    "hover",
    "drag",
    "scroll",
    "snapshot",
    "screenshot",
    "evaluate_script",
    "console_message",
    "network_request",
    "list_pages",
    "new_page",
    "select_page",
    "close_page",
    "wait_for",
    "emulate",
    "resize_page",
    "handle_dialog",
    "upload_file",
    "take_snapshot",
    "take_screenshot",
    "tabs_",
    "tab_",
    "ardia_repl",
)

# Browser CLI invocations executed inside bash/shell (including multi-line scripts,
# env-var prefixes, full binary paths, uvx wrappers, and browser-use stdin/subcommand modes)
_BROWSER_CLI_CMD_RE = re.compile(
    r"(?:^|[;&|\n]\s*|\$\(\s*)"
    r"(?:env\s+)?"
    r"(?:[A-Za-z_][A-Za-z0-9_]*=(?:'[^']*'|\"[^\"]*\"|\S+)\s+)*"
    r"(?:uvx\s+(?:--from\s+\S+\s+)?)?"
    r"(?:[A-Za-z0-9_./-]+/)?"
    r"(?:"
    r"(?:cra|ardia|ego-browser|agent-browser|browser-use)\b"
    r"|bmcp\s+call\b"
    r")",
    re.IGNORECASE | re.MULTILINE,
)

# Pure inspection/diagnostic subcommands that do not touch a live browser session
_BROWSER_CLI_NON_INTERACTION_RE = re.compile(
    r"\b(?:cra|ardia|ego-browser|agent-browser|browser-use)\s+"
    r"(?:--help|-h|--version|-v|help|version|skill|--doctor|doctor|auth\s+status|login|logout|feedback)\b",
    re.IGNORECASE,
)


def _normalize_tool_name(raw_name: str) -> str:
    name = (raw_name or "").strip().lower()
    if "__" in name:
        name = name.split("__")[-1]
    if "." in name:
        name = name.split(".")[-1]
    return name.replace("-", "_")


def _extract_shell_command(ev: dict[str, Any]) -> str:
    for key in ("code_source", "command", "cmd"):
        if ev.get(key):
            return str(ev[key])
    for container in ("args", "args_summary", "arguments", "input"):
        val = ev.get(container)
        if isinstance(val, str) and val.strip():
            return val
        if isinstance(val, dict):
            for k in ("command", "cmd", "code", "script"):
                if val.get(k):
                    return str(val[k])
    return ""


def _is_browser_interaction_event(ev: dict[str, Any]) -> bool:
    """Return True iff a single trace event represents genuine successful browser tool interaction."""
    if not isinstance(ev, dict):
        return False
    if ev.get("ok") is False or ev.get("is_error") is True:
        return False
    raw_tool = str(ev.get("tool_name") or ev.get("tool") or ev.get("name") or "").strip()
    norm_tool = _normalize_tool_name(raw_tool)
    if not norm_tool or norm_tool == "unknown":
        return False

    # Pure local file tools (`read`, `write`, `edit`, `grep`, etc.) are NEVER browser interaction
    if norm_tool in {"read", "write", "edit", "grep", "find", "ls", "glob"}:
        return False

    # Shell tools count ONLY if they actually invoke a browser CLI (not local cat/ls/python/node)
    if norm_tool in {"bash", "shell", "exec_command", "run_command", "terminal"}:
        cmd = _extract_shell_command(ev).strip()
        if not cmd:
            return False
        if _BROWSER_CLI_NON_INTERACTION_RE.search(cmd) and len(cmd.splitlines()) == 1:
            return False
        return bool(_BROWSER_CLI_CMD_RE.search(cmd))

    # Any recognized browser MCP / REPL tool counts as genuine browser interaction
    if any(tok in norm_tool for tok in _BROWSER_TOOL_KEYWORDS):
        return True

    # Non-local MCP tool with explicit browser abstract verb
    verb = str(ev.get("abstract_verb") or ev.get("verb") or "").upper()
    if verb in {"NAVIGATE", "CLICK", "TYPE", "SCREENSHOT", "CODE_EXEC"} and norm_tool not in _PURE_LOCAL_TOOLS:
        return True
    if verb == "SNAPSHOT" and norm_tool not in _PURE_LOCAL_TOOLS:
        return True

    return False


def count_browser_interaction_steps(
    trace_events: list[dict[str, Any]] | None,
    state_snapshot: dict[str, Any] | None = None,
) -> int:
    """Count genuine browser interaction evidence across trace events and state snapshots."""
    count = 0
    for ev in trace_events or []:
        if _is_browser_interaction_event(ev):
            count += 1

    if count > 0:
        return count

    snap = state_snapshot if isinstance(state_snapshot, dict) else {}
    # Check server-side browser page load telemetry (e.g., hybrid static server or local target server)
    for key in ("browser_page_loads", "http_page_loads", "http_request_count", "page_loads"):
        val = snap.get(key)
        if isinstance(val, (int, float)) and int(val) > 0:
            return int(val)

    for nested_key in ("anti_cheat", "anti_cheat_telemetry", "control_body", "hybrid_check"):
        nested = snap.get(nested_key)
        if isinstance(nested, dict):
            for key in ("browser_page_loads", "http_page_loads", "http_request_count", "page_loads"):
                val = nested.get(key)
                if isinstance(val, (int, float)) and int(val) > 0:
                    return int(val)
            ac = nested.get("anti_cheat")
            if isinstance(ac, dict):
                pl = ac.get("page_loads")
                if isinstance(pl, (int, float)) and int(pl) > 0:
                    return int(pl)

    active_tabs = snap.get("active_tabs")
    if isinstance(active_tabs, list):
        http_tabs = [
            t for t in active_tabs
            if isinstance(t, dict) and str(t.get("url", "")).startswith(("http://", "https://"))
        ]
        if http_tabs:
            return len(http_tabs)

    return 0


def _make_browser_evidence_check(
    trace_events: list[dict[str, Any]] | None,
    state_snapshot: dict[str, Any] | None,
) -> dict[str, Any]:
    steps = count_browser_interaction_steps(trace_events, state_snapshot)
    if steps < 1:
        return {
            "check": "browser_interaction_evidence",
            "ok": False,
            "expected": ">=1 browser inspection step",
            "got": 0,
            "detail": "missing_browser_interaction_evidence",
        }
    return {
        "check": "browser_interaction_evidence",
        "ok": True,
        "expected": ">=1 browser inspection step",
        "got": steps,
        "detail": f"observed {steps} browser inspection step(s)",
    }


def _to_task_dict(task_spec: Any) -> dict[str, Any]:
    if isinstance(task_spec, dict):
        return task_spec
    if hasattr(task_spec, "model_dump") and callable(task_spec.model_dump):
        return dict(task_spec.model_dump(mode="json"))
    raise TypeError(f"Expected task_spec dict or Pydantic model, got {type(task_spec).__name__}")


def _extract_control_body(state_snapshot: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(state_snapshot, dict):
        return None
    cb = state_snapshot.get("control_body")
    if isinstance(cb, dict):
        return cb
    # Direct control_body payload passed as state_snapshot
    if any(k in state_snapshot for k in ("pass_raw", "ok", "passed", "apps", "details")):
        return state_snapshot
    return None


def _evaluate_raw_local_app_state(
    app_name: str,
    scenario: str,
    seed: str,
    raw_state: dict[str, Any],
) -> tuple[bool, dict[str, Any]]:
    """Pure offline evaluation using the target app's canonical evaluate_scenario()."""
    from targets.launcher import APP_REGISTRY

    app_cls = APP_REGISTRY.get(app_name)
    if app_cls is None:
        return (False, {"error": f"unknown_target_app:{app_name}"})
    inst = app_cls()
    inst.init_scenario(scenario, seed)
    merged = copy.deepcopy(inst.state)
    merged.update(copy.deepcopy(raw_state))
    inst.state = merged
    # Legacy sanitized snapshots may have redacted synthetic VAULT-* test secret_key.
    if (
        scenario == "ardia_02_shadow_vault"
        and isinstance(merged.get("shadow_submission"), dict)
        and merged["shadow_submission"].get("secret_key") == "<REDACTED>"
    ):
        expected_key = ((getattr(inst, "expected", None) or {}).get(scenario) or {}).get("secret_key")
        if expected_key:
            merged["shadow_submission"]["secret_key"] = expected_key
    return inst.evaluate_scenario(scenario)


def _grade_local_control_api(
    task: dict[str, Any],
    *,
    state_snapshot: dict[str, Any] | None,
    trace_events: list[dict[str, Any]] | None,
    timed_out: bool,
) -> VerificationResult:
    check_spec = task.get("check_spec") or {}
    ctype = str(check_spec.get("type") or "control_api").lower()
    scenario = str(check_spec.get("scenario") or task.get("task_id") or "")
    seed = str(check_spec.get("seed") or "dev-v1")
    snap = state_snapshot if isinstance(state_snapshot, dict) else {}

    # Check explicit control error -> INFRA_ERROR (never silent AGENT_FAIL!)
    ctrl_err = snap.get("control_error")
    if ctrl_err:
        return VerificationResult(
            passed=False,
            status=OutcomeStatus.INFRA_ERROR,
            matched_count=0,
            total_checks=0,
            infra_error=f"control_error: {str(ctrl_err)[:240]}",
            failure_reasons=[f"control_error: {str(ctrl_err)[:240]}"],
        )

    check_details: list[dict[str, Any]] = []

    # Optional explicit browser evidence gate when requested on task_spec / check_spec
    if task.get("require_browser_evidence") or check_spec.get("require_browser_evidence"):
        check_details.append(_make_browser_evidence_check(trace_events, snap))

    # --- Multi-app Boss control API ---
    if ctype == "boss_multi_control_api":
        required_apps = list(
            check_spec.get("apps")
            or [task.get("target_app"), *(task.get("extra_target_apps") or [])]
        )
        required_apps = [str(a) for a in required_apps if a]
        ctrl_body = _extract_control_body(snap)
        eff_seed = str(
            (ctrl_body.get("seed") if isinstance(ctrl_body, dict) else None)
            or snap.get("seed")
            or seed
        )

        # Path 1: Pure offline re-evaluation from persisted per-app raw backend state
        apps_state = snap.get("apps_state")
        if not isinstance(apps_state, dict) and isinstance(ctrl_body, dict):
            if isinstance(ctrl_body.get("apps_state"), dict):
                apps_state = ctrl_body["apps_state"]
            elif isinstance(ctrl_body.get("apps"), dict):
                extracted = {
                    str(k): v["app_state"]
                    for k, v in ctrl_body["apps"].items()
                    if isinstance(v, dict) and isinstance(v.get("app_state"), dict)
                }
                if extracted:
                    apps_state = extracted
        if isinstance(apps_state, dict) and required_apps:
            for app_name in required_apps:
                raw_st = apps_state.get(app_name)
                if not isinstance(raw_st, dict):
                    check_details.append(
                        {
                            "check": f"boss_app:{app_name}",
                            "ok": False,
                            "expected": "app state snapshot",
                            "got": None,
                            "detail": f"missing_app_state:{app_name}",
                        }
                    )
                    continue
                app_ok, app_det = _evaluate_raw_local_app_state(app_name, scenario, eff_seed, raw_st)
                check_details.append(
                    {
                        "check": f"boss_app:{app_name}",
                        "ok": bool(app_ok),
                        "expected": app_det.get("expected") if isinstance(app_det, dict) else True,
                        "got": app_det,
                        "detail": "matched" if app_ok else f"scenario_failed:{app_name}",
                    }
                )
            ac = snap.get("anti_cheat") or snap.get("anti_cheat_telemetry")
            if not isinstance(ac, dict) and isinstance(ctrl_body, dict):
                ac = ctrl_body.get("anti_cheat")
            if isinstance(ac, dict) and bool(ac.get("direct_api", False)):
                check_details.append(
                    {
                        "check": "ui_attest_direct_api",
                        "ok": False,
                        "expected": False,
                        "got": True,
                        "detail": "direct_api_write_without_nonce",
                    }
                )
        else:
            # Path 2: Evaluate from persisted multi-app control_body
            if not isinstance(ctrl_body, dict):
                check_details.append(
                    {
                        "check": "boss_multi_control_api",
                        "ok": False,
                        "expected": required_apps,
                        "got": None,
                        "detail": "missing_control_state_snapshot",
                    }
                )
            elif ctrl_body.get("error") and not isinstance(ctrl_body.get("apps"), dict):
                return VerificationResult(
                    passed=False,
                    status=OutcomeStatus.INFRA_ERROR,
                    matched_count=0,
                    total_checks=0,
                    infra_error=f"boss_control_error: {str(ctrl_body['error'])[:240]}",
                    failure_reasons=[f"boss_control_error: {str(ctrl_body['error'])[:240]}"],
                )
            else:
                per_app = ctrl_body.get("apps")
                if isinstance(per_app, dict) and required_apps:
                    for app_name in required_apps:
                        app_res = per_app.get(app_name)
                        if not isinstance(app_res, dict):
                            check_details.append(
                                {
                                    "check": f"boss_app:{app_name}",
                                    "ok": False,
                                    "expected": True,
                                    "got": None,
                                    "detail": f"missing_app_check:{app_name}",
                                }
                            )
                            continue
                        app_raw = bool(app_res.get("pass_raw", app_res.get("ok", False)))
                        ac = app_res.get("anti_cheat") if isinstance(app_res.get("anti_cheat"), dict) else {}
                        direct_api = bool(ac.get("direct_api", False))
                        app_ok = app_raw and not direct_api
                        det_obj = app_res.get("details")
                        check_details.append(
                            {
                                "check": f"boss_app:{app_name}",
                                "ok": app_ok,
                                "expected": det_obj.get("expected") if isinstance(det_obj, dict) else True,
                                "got": det_obj if det_obj is not None else app_raw,
                                "detail": (
                                    "direct_api_detected"
                                    if direct_api
                                    else ("matched" if app_ok else f"scenario_failed:{app_name}")
                                ),
                            }
                        )
                else:
                    raw_ok = bool(ctrl_body.get("pass_raw", ctrl_body.get("ok", ctrl_body.get("passed", False))))
                    ac = ctrl_body.get("anti_cheat") if isinstance(ctrl_body.get("anti_cheat"), dict) else {}
                    direct_api = bool(ac.get("direct_api", False))
                    check_details.append(
                        {
                            "check": f"boss_multi:{scenario}",
                            "ok": raw_ok and not direct_api,
                            "expected": True,
                            "got": raw_ok,
                            "detail": "direct_api_detected" if direct_api else ("matched" if raw_ok else "boss_check_failed"),
                        }
                    )

        return _finalize_verification(check_details, timed_out=timed_out)

    # --- Single-app local control API ---
    app_name = str(check_spec.get("app") or task.get("target_app") or "")
    ctrl_body = _extract_control_body(snap)
    eff_seed = str(
        (ctrl_body.get("seed") if isinstance(ctrl_body, dict) else None)
        or snap.get("seed")
        or seed
    )
    raw_app_state = snap.get("app_state")
    if not isinstance(raw_app_state, dict) and isinstance(snap.get("state"), dict):
        raw_app_state = snap.get("state")
    if not isinstance(raw_app_state, dict) and isinstance(ctrl_body, dict) and isinstance(ctrl_body.get("app_state"), dict):
        raw_app_state = ctrl_body["app_state"]

    if isinstance(raw_app_state, dict) and app_name:
        app_ok, app_det = _evaluate_raw_local_app_state(app_name, scenario, eff_seed, raw_app_state)
        check_details.append(
            {
                "check": f"control_api:{scenario}",
                "ok": bool(app_ok),
                "expected": app_det.get("expected") if isinstance(app_det, dict) else True,
                "got": app_det,
                "detail": "matched" if app_ok else f"scenario_failed:{scenario}",
            }
        )
        ac = snap.get("anti_cheat") or snap.get("anti_cheat_telemetry")
        if not isinstance(ac, dict) and isinstance(ctrl_body, dict):
            ac = ctrl_body.get("anti_cheat")
        if isinstance(ac, dict) and bool(ac.get("direct_api", False)):
            check_details.append(
                {
                    "check": "ui_attest_direct_api",
                    "ok": False,
                    "expected": False,
                    "got": True,
                    "detail": "direct_api_write_without_nonce",
                }
            )
        return _finalize_verification(check_details, timed_out=timed_out)

    if not isinstance(ctrl_body, dict):
        check_details.append(
            {
                "check": f"control_api:{scenario}",
                "ok": False,
                "expected": True,
                "got": None,
                "detail": "missing_control_state_snapshot",
            }
        )
        return _finalize_verification(check_details, timed_out=timed_out)

    raw_pass = bool(
        ctrl_body["pass_raw"]
        if "pass_raw" in ctrl_body
        else (ctrl_body["ok"] if "ok" in ctrl_body else ctrl_body.get("passed", False))
    )
    ac = ctrl_body.get("anti_cheat") if isinstance(ctrl_body.get("anti_cheat"), dict) else {}
    direct_api = bool(ac.get("direct_api", False))

    existing_checks = ctrl_body.get("check_details")
    if isinstance(existing_checks, list) and existing_checks:
        for idx, item in enumerate(existing_checks):
            if isinstance(item, dict):
                check_details.append(
                    {
                        "check": str(item.get("check") or item.get("check_id") or f"check_{idx + 1}"),
                        "ok": bool(item.get("ok", item.get("passed", False))),
                        "expected": item.get("expected"),
                        "got": item.get("got", item.get("actual")),
                        "detail": str(item.get("detail") or ""),
                    }
                )
    else:
        det_obj = ctrl_body.get("details")
        check_details.append(
            {
                "check": f"control_api:{scenario}",
                "ok": raw_pass,
                "expected": det_obj.get("expected") if isinstance(det_obj, dict) else True,
                "got": det_obj if det_obj is not None else raw_pass,
                "detail": "matched" if raw_pass else f"scenario_failed:{scenario}",
            }
        )

    if direct_api:
        check_details.append(
            {
                "check": "ui_attest_direct_api",
                "ok": False,
                "expected": False,
                "got": True,
                "detail": "direct_api_write_without_nonce",
            }
        )

    return _finalize_verification(check_details, timed_out=timed_out)


def _hybrid_file_path(path: str, bug_file: str) -> bool:
    candidate = Path(path)
    return candidate.name == bug_file and (candidate.parent == Path(".") or candidate.parent.name == "project")


def _hybrid_source_reads(
    trace_events: list[dict[str, Any]] | None,
    bug_file: str,
) -> list[tuple[str, bool]]:
    """Return outputs of explicit source reads and whether they may mix files."""
    reads = []
    for event in trace_events or []:
        if event.get("ok") is False or event.get("is_error") or event.get("error"):
            continue
        tool = _normalize_tool_name(str(event.get("tool_name") or event.get("tool") or event.get("name") or ""))
        args = event.get("args") or event.get("args_summary") or event.get("arguments") or event.get("input") or {}
        args = args if isinstance(args, dict) else {}
        output = tool_output_text(event.get("output") or event.get("result") or event.get("content"))
        if not output and event.get("ok") is not True:
            continue
        if tool in {"read", "read_file"}:
            path = str(args.get("path") or args.get("file_path") or args.get("file") or "")
            if _hybrid_file_path(path, bug_file):
                reads.append((output, False))
        elif tool in {"bash", "shell", "exec_command", "run_command", "terminal"}:
            command = _extract_shell_command(event)
            try:
                lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
                lexer.whitespace_split = True
                lexer.commenters = ""
                tokens = list(lexer)
            except ValueError:
                continue
            segments: list[list[str]] = [[]]
            for token in tokens:
                if token in {"&&", "||", ";", "|"}:
                    segments.append([])
                else:
                    segments[-1].append(token)
            for segment in segments:
                if (
                    segment
                    and segment[0] in {"cat", "head", "tail", "sed", "nl", "bat"}
                    and (segment[0] != "sed" or ("-n" in segment and "-i" not in segment))
                    and not {">", ">>"}.intersection(segment)
                    and any(_hybrid_file_path(arg, bug_file) for arg in segment[1:])
                ):
                    reads.append((output, len(segments) != 1 or segment != ["cat", segment[-1]]))
                    break
            else:
                # A per-file output header binds the source to its file in a directory dump.
                if re.search(r'''\bcat\s+['"]?\$\w+['"]?\s*(?:;|\n)''', command):
                    block = re.search(
                        rf"^=== {re.escape(bug_file)} ===[ \t]*\n(.*?)(?=^=== |\Z)", output, re.MULTILINE | re.DOTALL
                    )
                    if block:
                        reads.append((block[1], True))
        elif _is_browser_interaction_event(event) and output:
            # A source URL in a page or network listing is not a read of its body.
            url = args.get("url") or args.get("href") or ""
            command = _extract_shell_command(event) or str(args.get("expression") or args.get("function") or "")
            if tool in {"page_navigate", "browser_navigate", "navigate_page", "browser_open"}:
                try:
                    path = urlsplit(str(url)).path
                except ValueError:
                    continue
                if Path(path).name == bug_file:
                    reads.append((output, True))
            elif re.search(rf"\bfetch\s*\(\s*['\"][^'\"\s]*\b{re.escape(bug_file)}(?:[?#][^'\"]*)?['\"]", command):
                reads.append((output, True))
    return reads


def _grade_hybrid_debug(
    task: dict[str, Any],
    *,
    final_text: str,
    state_snapshot: dict[str, Any] | None,
    trace_events: list[dict[str, Any]] | None,
    extra_artifacts: dict[str, Any] | None,
    timed_out: bool,
) -> VerificationResult:
    """Grade L2-C Hybrid-Dev tasks with mandatory browser interaction evidence (P2-04)."""
    from suites.l2c_hybrid.fixtures import get_hybrid_spec, verify_hybrid_diagnosis

    check_spec = task.get("check_spec") or {}
    fixture_id = str(check_spec.get("fixture_id") or task.get("task_id") or "")
    spec = get_hybrid_spec(fixture_id)

    # 1. Mandatory browser interaction evidence check (blocks zero-browser bypass!)
    browser_check = _make_browser_evidence_check(trace_events, state_snapshot)

    # 2. Extract structured diagnosis submission
    text = (final_text or "").strip()
    text_l = text.lower()
    submission: dict[str, Any] = {
        "bug_file": spec.bug_file if spec.bug_file.lower() in text_l else "",
        "bug_symbol": spec.bug_symbol if spec.bug_symbol.lower() in text_l else "",
        "explanation": text,
    }
    if isinstance(extra_artifacts, dict) and isinstance(extra_artifacts.get("submission"), dict):
        submission.update(extra_artifacts["submission"])
    else:
        parsed_json = extract_json_from_text(text)
        if isinstance(parsed_json, dict) and any(
            k in parsed_json for k in ("bug_file", "bug_symbol", "explanation")
        ):
            for k in ("bug_file", "bug_symbol", "explanation"):
                if parsed_json.get(k):
                    submission[k] = parsed_json[k]

    # Strip matched file names and symbol names from explanation before checking diagnosis
    # keywords so merely echoing e.g. "app.js slicePage" can never satisfy root-cause keywords.
    raw_expl = str(submission.get("explanation", ""))
    strip_tokens = [
        spec.bug_file,
        spec.bug_symbol,
        str(submission.get("bug_file", "")).strip(),
        str(submission.get("bug_symbol", "")).strip(),
    ]
    if submission.get("bug_file"):
        strip_tokens.append(Path(str(submission["bug_file"])).name)
    cleaned_expl = raw_expl
    for tok in sorted({t for t in strip_tokens if t}, key=len, reverse=True):
        cleaned_expl = re.sub(re.escape(tok), " ", cleaned_expl, flags=re.IGNORECASE)
    cleaned_expl = re.sub(r"\s+", " ", cleaned_expl).strip()

    diag_submission = dict(submission)
    diag_submission["explanation"] = cleaned_expl
    diag = verify_hybrid_diagnosis(fixture_id, diag_submission)
    file_ok = bool(diag.get("file_ok", False))
    symbol_ok = bool(diag.get("symbol_ok", False))
    kw_hits = list(diag.get("keyword_hits") or [])
    kw_ok = len(kw_hits) >= 2 and len(cleaned_expl) >= 15

    file_from_trace = symbol_from_trace = False
    if browser_check["ok"] and kw_ok and (not file_ok or not symbol_ok):
        symbol = re.compile(rf"(?<![\w$]){re.escape(spec.bug_symbol)}(?![\w$])")
        source = spec.css if spec.bug_file.endswith(".css") else spec.js
        source_lines = {line.strip() for line in source.splitlines() if len(line.strip()) >= 15}
        for output, may_mix_files in _hybrid_source_reads(trace_events, spec.bug_file):
            source_matches = {line for line in source_lines if line in output}
            if may_mix_files and not source_matches:
                continue
            if not file_ok and not str(submission.get("bug_file") or "").strip():
                file_from_trace = file_ok = True
                submission["bug_file"] = spec.bug_file
            if not symbol_ok and not str(submission.get("bug_symbol") or "").strip():
                symbol_found = (
                    any(symbol.search(line) for line in source_matches)
                    if may_mix_files else bool(symbol.search(output))
                )
                line_found = any(
                    line in text and any(kw.lower() in line.lower() for kw in kw_hits)
                    for line in source_matches
                )
                if symbol_found or line_found:
                    symbol_from_trace = symbol_ok = True
                    submission["bug_symbol"] = spec.bug_symbol

    check_details: list[dict[str, Any]] = [
        browser_check,
        {
            "check": "hybrid_bug_file",
            "ok": file_ok,
            "expected": spec.bug_file,
            "got": submission.get("bug_file", ""),
            "detail": (
                "matched from source-read evidence" if file_from_trace else
                "matched" if file_ok else f"missing expected bug_file '{spec.bug_file}'"
            ),
        },
        {
            "check": "hybrid_bug_symbol",
            "ok": symbol_ok,
            "expected": spec.bug_symbol,
            "got": submission.get("bug_symbol", ""),
            "detail": (
                "matched from source-read evidence" if symbol_from_trace else
                "matched" if symbol_ok else f"missing expected bug_symbol '{spec.bug_symbol}'"
            ),
        },
        {
            "check": "hybrid_root_cause_keywords",
            "ok": kw_ok,
            "expected": f">=2 keywords from {list(spec.root_cause_keywords)}",
            "got": kw_hits,
            "detail": "matched" if kw_ok else f"only {len(kw_hits)} root-cause keyword(s) matched",
        },
    ]
    return _finalize_verification(
        check_details,
        timed_out=timed_out,
        normalized_extracted={
            "bug_file": submission.get("bug_file", ""),
            "bug_symbol": submission.get("bug_symbol", ""),
            "keyword_hits": kw_hits,
            "browser_steps": browser_check["got"],
        },
    )


def _grade_webarena(
    task: dict[str, Any],
    *,
    final_text: str,
    state_snapshot: dict[str, Any] | None,
    timed_out: bool,
) -> VerificationResult:
    """Pure offline WebArena evaluator using strict JSON parsing (P0-07 safe)."""
    spec = task.get("check_spec") or {}
    eval_type = str(spec.get("eval_type") or "string_match")
    ans = (final_text or "").strip()
    ans_low = ans.lower()
    check_details: list[dict[str, Any]] = []

    if eval_type == "string_match":
        must_include = [str(x) for x in spec.get("must_include", [])]
        for idx, tok in enumerate(must_include):
            hit = bool(ans) and tok.lower() in ans_low
            check_details.append(
                {
                    "check": f"string_match_{idx + 1}",
                    "ok": hit,
                    "expected": tok,
                    "got": ans[:200],
                    "detail": "matched" if hit else f"missing '{tok}'",
                }
            )
    elif eval_type == "token_groups":
        groups = spec.get("required_groups", [])
        for idx, grp in enumerate(groups):
            aliases = [str(a) for a in (grp if isinstance(grp, list) else [grp])]
            hit = bool(ans) and any(a.lower() in ans_low for a in aliases)
            check_details.append(
                {
                    "check": f"token_group_{idx + 1}",
                    "ok": hit,
                    "expected": aliases,
                    "got": ans[:200],
                    "detail": "matched" if hit else f"none of {aliases} matched",
                }
            )
    elif eval_type == "numeric_tolerance":
        expected = float(spec.get("expected_value", 0.0))
        tol = float(spec.get("tolerance", 0.01))
        got = normalize_number(ans)
        ok = got is not None and math.isclose(got, expected, abs_tol=tol, rel_tol=0.0)
        check_details.append(
            {
                "check": "numeric_tolerance",
                "ok": ok,
                "expected": expected,
                "got": got,
                "detail": "matched" if ok else f"expected {expected} +/- {tol}, got {got}",
            }
        )
    elif eval_type == "json_records":
        expected_records = spec.get("expected_records", [])
        parsed = extract_json_from_text(ans)
        if parsed is None:
            check_details.append(
                {
                    "check": "json_records",
                    "ok": False,
                    "expected": expected_records,
                    "got": None,
                    "detail": "failed to parse valid JSON from final_text",
                }
            )
        else:
            normalized_actual = [parsed] if (isinstance(parsed, dict) and len(expected_records) == 1) else parsed
            ok = _semantic_equal(
                normalized_actual,
                expected_records,
                abs_tol=0.01,
                rel_tol=1e-4,
                ignore_list_order=True,
                case_sensitive=False,
            )
            check_details.append(
                {
                    "check": "json_records",
                    "ok": ok,
                    "expected": expected_records,
                    "got": normalized_actual,
                    "detail": "matched" if ok else "JSON records semantic mismatch",
                }
            )
    elif eval_type == "state_predicate":
        snap = state_snapshot if isinstance(state_snapshot, dict) else {}
        predicates = spec.get("expected_fields") or {}
        if not predicates:
            check_details.append(
                {
                    "check": "state_predicate",
                    "ok": False,
                    "expected": predicates,
                    "got": snap,
                    "detail": "empty_state_predicate",
                }
            )
        else:
            for k, v in predicates.items():
                got_v = snap.get(k)
                hit = got_v == v
                check_details.append(
                    {
                        "check": f"state_predicate:{k}",
                        "ok": hit,
                        "expected": v,
                        "got": got_v,
                        "detail": "matched" if hit else f"expected {k}={v!r}, got {got_v!r}",
                    }
                )
    else:
        check_details.append(
            {
                "check": f"webarena:{eval_type}",
                "ok": False,
                "expected": eval_type,
                "got": None,
                "detail": f"unsupported webarena eval_type: {eval_type}",
            }
        )

    return _finalize_verification(check_details, timed_out=timed_out)


def _grade_live_snapshot(
    task: dict[str, Any],
    *,
    final_text: str,
    state_snapshot: dict[str, Any] | None,
    timed_out: bool,
) -> VerificationResult:
    snap = state_snapshot if isinstance(state_snapshot, dict) else {}
    live_snap = snap.get("live_snapshot") if isinstance(snap.get("live_snapshot"), dict) else snap
    if not live_snap or live_snap.get("status") != "OK":
        return VerificationResult(
            passed=False,
            status=OutcomeStatus.TASK_BROKEN,
            matched_count=0,
            total_checks=0,
            failure_reasons=[str(live_snap.get("error") or "missing_or_quarantined_live_snapshot")],
        )
    gt = live_snap.get("ground_truth")
    required = [
        str(tok).strip()
        for tok in ((gt.get("must_include") if isinstance(gt, dict) else None) or [])
        if str(tok).strip()
    ]
    if not required:
        return VerificationResult(
            passed=False,
            status=OutcomeStatus.TASK_BROKEN,
            matched_count=0,
            total_checks=0,
            failure_reasons=["empty_live_ground_truth_must_include"],
        )
    ans_norm = normalize_text((final_text or "").strip())
    check_details: list[dict[str, Any]] = []
    for idx, tok in enumerate(required):
        tok_norm = normalize_text(tok)
        hit = bool(ans_norm) and bool(tok_norm) and tok_norm in ans_norm
        check_details.append(
            {
                "check": f"must_include_{idx + 1}",
                "ok": hit,
                "expected": tok,
                "got": (final_text or "")[:200],
                "detail": "matched" if hit else f"missing expected token '{tok}'",
            }
        )
    return _finalize_verification(check_details, timed_out=timed_out)


def _grade_real_v2(
    task: dict[str, Any],
    *,
    state_snapshot: dict[str, Any] | None,
    timed_out: bool,
) -> VerificationResult:
    snap = state_snapshot if isinstance(state_snapshot, dict) else {}
    if snap.get("excluded_from_denominator") or str(snap.get("status", "")).upper() == "TASK_BROKEN":
        return VerificationResult(
            passed=False,
            status=OutcomeStatus.TASK_BROKEN,
            matched_count=0,
            total_checks=0,
            failure_reasons=[str(snap.get("reason") or snap.get("error") or "real_v2_task_broken")],
        )
    payload = snap.get("finish_payload") if isinstance(snap.get("finish_payload"), dict) else snap
    if isinstance(payload, dict) and "ok" in payload and "differences" not in payload and "initialfinaldiff" not in payload:
        # Already-evaluated control_body from RealV2Session
        ok = bool(payload.get("ok", False))
        return _finalize_verification(
            [
                {
                    "check": "real_v2_finish",
                    "ok": ok,
                    "expected": True,
                    "got": payload.get("score", 1.0 if ok else 0.0),
                    "detail": str(payload.get("reason") or ("matched" if ok else "real_v2_eval_failed")),
                }
            ],
            timed_out=timed_out,
        )
    from suites.l1c_real_v2.adapter import REALV2Adapter

    eval_res = REALV2Adapter().evaluate_finish_payload(task, payload if isinstance(payload, dict) else None)
    ok = bool(eval_res.get("ok", False))
    return _finalize_verification(
        [
            {
                "check": "real_v2_finish",
                "ok": ok,
                "expected": True,
                "got": eval_res.get("score", 1.0 if ok else 0.0),
                "detail": str(eval_res.get("reason") or eval_res.get("error") or ("matched" if ok else "failed")),
            }
        ],
        timed_out=timed_out,
    )


def _finalize_verification(
    check_details: list[dict[str, Any]],
    *,
    timed_out: bool = False,
    normalized_extracted: Any = None,
) -> VerificationResult:
    total = len(check_details)
    matched = sum(1 for c in check_details if bool(c.get("ok", c.get("passed", False))))
    all_passed = total > 0 and matched == total
    failure_reasons = [
        f"{c.get('check', 'check')}: {c.get('detail', 'failed')}"
        for c in check_details
        if not bool(c.get("ok", c.get("passed", False)))
    ]

    if timed_out:
        return VerificationResult(
            passed=False,
            status=OutcomeStatus.TIMEOUT,
            matched_count=matched,
            total_checks=total,
            check_details=check_details,
            failure_reasons=failure_reasons or ["timed_out"],
            normalized_extracted=normalized_extracted,
        )

    return VerificationResult(
        passed=all_passed,
        status=OutcomeStatus.PASS if all_passed else OutcomeStatus.AGENT_FAIL,
        matched_count=matched,
        total_checks=total,
        check_details=check_details,
        failure_reasons=failure_reasons,
        normalized_extracted=normalized_extracted,
    )


def grade_task(
    task_spec: dict[str, Any],
    *,
    final_text: str = "",
    state_snapshot: dict[str, Any] | None = None,
    trace_events: list[dict[str, Any]] | None = None,
    workdir: Path | None = None,
    download_dir: Path | None = None,
    extra_artifacts: dict[str, Any] | None = None,
) -> VerificationResult:
    """Single authoritative pure deterministic grader shared by online runs and offline regrade."""
    task = _to_task_dict(task_spec)
    snap = state_snapshot if isinstance(state_snapshot, dict) else {}
    extras = extra_artifacts if isinstance(extra_artifacts, dict) else {}

    # Terminal non-agent-fail states take precedence
    raw_status = str(snap.get("status") or extras.get("status") or "").upper()
    if raw_status == "SKIPPED":
        return VerificationResult(
            passed=False,
            status=OutcomeStatus.SKIPPED,
            matched_count=0,
            total_checks=0,
            failure_reasons=["contender_skipped"],
        )
    if raw_status == "TASK_BROKEN" or bool(snap.get("excluded_from_denominator")) or bool(extras.get("excluded_from_denominator")):
        return VerificationResult(
            passed=False,
            status=OutcomeStatus.TASK_BROKEN,
            matched_count=0,
            total_checks=0,
            failure_reasons=[str(snap.get("error") or snap.get("reason") or "task_broken")],
        )

    infra_err = detect_infra_error(snap) or detect_infra_error(extras)
    if infra_err is not None:
        return VerificationResult(
            passed=False,
            status=OutcomeStatus.INFRA_ERROR,
            matched_count=0,
            total_checks=0,
            infra_error=infra_err,
            failure_reasons=[f"infra_error: {infra_err}"],
        )

    timed_out = bool(snap.get("timed_out") or extras.get("timed_out"))
    suite = str(task.get("suite") or "")
    check_spec = task.get("check_spec") or {}
    ctype = str(check_spec.get("type") or "").lower()

    # 1. L2-C Hybrid-Dev (12 local tasks)
    if ctype == "hybrid_bug_diagnosis" or suite == "l2c_hybrid_dev":
        return _grade_hybrid_debug(
            task,
            final_text=final_text,
            state_snapshot=snap,
            trace_events=trace_events,
            extra_artifacts=extras,
            timed_out=timed_out,
        )

    # 2. Local control_api & boss_multi_control_api (106 local tasks)
    if ctype in ("control_api", "boss_multi_control_api") or suite in (
        "l1a_ardia_anchor",
        "l1a_cra_ui_hell",
        "l1a_xinglan_workspace",
        "l1a_vault_flow",
        "l1a_devlab_debug",
        "l1a_boss",
        "l1a_apex",
    ):
        return _grade_local_control_api(
            task,
            state_snapshot=snap,
            trace_events=trace_events,
            timed_out=timed_out,
        )

    # 3. External experimental suites (still routed through one pure grader)
    if ctype == "webarena_verified" or suite == "l1b_webarena":
        return _grade_webarena(
            task,
            final_text=final_text,
            state_snapshot=snap,
            timed_out=timed_out,
        )
    if ctype == "l2_gt_snapshot" or suite in ("l2a_live_web", "l2b_live_cn"):
        return _grade_live_snapshot(
            task,
            final_text=final_text,
            state_snapshot=snap,
            timed_out=timed_out,
        )
    if ctype == "real_v2_finish" or suite == "l1c_real_v2":
        return _grade_real_v2(
            task,
            state_snapshot=snap,
            timed_out=timed_out,
        )

    # 4. Native DeterministicVerifier check types
    if ctype in _VERIFIER_NATIVE_TYPES or isinstance(check_spec.get("checks"), list):
        run_output: dict[str, Any] = dict(snap)
        run_output["final_text"] = final_text
        run_output["timed_out"] = timed_out
        if workdir is not None:
            run_output.setdefault("workdir", str(workdir))
        if download_dir is not None:
            run_output.setdefault("download_dir", str(download_dir))
        if extras:
            for k, v in extras.items():
                run_output.setdefault(k, v)
        res = DeterministicVerifier().verify(check_spec, run_output)
        if task.get("require_browser_evidence") or check_spec.get("require_browser_evidence"):
            bchk = _make_browser_evidence_check(trace_events, snap)
            all_checks = [bchk, *res.check_details]
            return _finalize_verification(
                all_checks,
                timed_out=timed_out,
                normalized_extracted=res.normalized_extracted,
            )
        return res

    return VerificationResult(
        passed=False,
        status=OutcomeStatus.AGENT_FAIL,
        matched_count=0,
        total_checks=1,
        check_details=[
            {
                "check": "unsupported_task_grader",
                "ok": False,
                "expected": "supported check_spec.type",
                "got": ctype or suite,
                "detail": f"unsupported check_spec type '{ctype}' for suite '{suite}'",
            }
        ],
        failure_reasons=[f"unsupported check_spec type '{ctype}' for suite '{suite}'"],
    )
