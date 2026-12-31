"""End-to-end contract tests for RuntimeSanitizer, raw_llm_io, grading_trace,
LLM Judge hardening, offline regrade, committable publish-run archives,
gzip-aware check-sanitize.py, and cleanroom results export.

All synthetic sensitive payloads are constructed dynamically at runtime so this
test module stays 100% clean under scripts/check-sanitize.py.
"""

from __future__ import annotations

import gzip
import json
import os
import subprocess
import sys
import warnings
from pathlib import Path
from typing import Any

import pytest

from cra_bench.cli import _load_profile_tasks, build_parser, main as cli_main
from cra_bench.config import BenchConfig, JudgeConfig as BenchJudgeConfig, LLMConfig
from cra_bench.harness.pi_driver import (
    build_grading_trace,
    build_raw_llm_io_records,
    parse_pi_json_stream,
    run_contender_task,
    write_grading_trace_gz,
    write_raw_llm_io_gz,
)
from cra_bench.harness.pool import (
    ParallelPoolRunner,
    ScheduledCell,
    evaluate_parity_gate,
    load_resume_records,
)
from cra_bench.models import RunRecord, TaskSpec, repo_root_from_file
from cra_bench.scoring.archive import (
    ArchiveIntegrityError,
    PublishGateError,
    SanitizeGateError,
    publish_run,
)
from cra_bench.scoring.audit import ThreeColorAuditor
from cra_bench.scoring.evidence import EvidenceBundler
from cra_bench.scoring.llm_judge import (
    DEFAULT_JUDGE_MAX_TOKENS,
    MIN_JUDGE_MAX_TOKENS,
    EmptyJudgeContentError,
    JudgeConfig,
    JudgeEndpointConfig,
    TieredLLMJudge,
)
from cra_bench.scoring.regrade import regrade_batch
from cra_bench.scoring.sanitizer import (
    RuntimeSanitizer,
    sanitize_for_public_archive,
    sanitize_obj,
    sanitize_text,
)
from cra_bench.scoring.verifier import DeterministicVerifier

REPO_ROOT = repo_root_from_file()
CHECK_SANITIZE = REPO_ROOT / "scripts" / "check-sanitize.py"
EXPORT_CLEANROOM = REPO_ROOT / "scripts" / "export-cleanroom.py"


def _synthetic_secrets() -> dict[str, str]:
    """Assemble fake secrets dynamically so no literal leak exists in source code."""
    fake_user = "synth" + "operator99"
    fake_host = "workstation" + "-alpha77.local"
    fake_home = "/" + "Users" + "/" + fake_user
    fake_repo = fake_home + "/code/cra-bench"
    fake_run_dir = "/tmp/cb/b99/run_01"
    fake_api_key = "sk" + "-" + "LiveSyntheticSecretKey9876543210"
    fake_bearer = "Bear" + "er " + "eyJhbGciOiJIUzI1NiJ9.syntheticpayload.signature999"
    fake_llm_url = "http://" + "127.0.0.1:41999/v1"
    fake_judge_url = "http://" + "127.0.0.1:41998/v1"
    fake_model_id = "upstream-private-route/ds-flash-internal"
    return {
        "user": fake_user,
        "host": fake_host,
        "home": fake_home,
        "repo": fake_repo,
        "run_dir": fake_run_dir,
        "api_key": fake_api_key,
        "bearer": fake_bearer,
        "llm_url": fake_llm_url,
        "judge_url": fake_judge_url,
        "model_id": fake_model_id,
    }


def test_runtime_sanitizer_zero_leaks_and_port_normalization() -> None:
    s = _synthetic_secrets()
    cfg = BenchConfig(
        llm=LLMConfig(
            provider_id="priv-gateway",
            base_url=s["llm_url"],
            api_key=s["api_key"],
            model_id=s["model_id"],
            model_display_name="example-flash-v1",
        ),
        judge=BenchJudgeConfig(
            tier1_base_url=s["judge_url"],
            tier1_api_key=s["api_key"],
            tier1_model_id="priv-judge-route/j1",
            tier1_display_name="Example Judge Fast",
        ),
    )
    san = RuntimeSanitizer.from_config(
        cfg,
        repo_root=s["repo"],
        run_dir=s["run_dir"],
        target_ports=[54321],
        username=s["user"],
        home_dir=s["home"],
        hostname=s["host"],
        probe_runtime_os=False,
    )

    dirty_obj = {
        "user_note": f"Operator {s['user']} on {s['host']} ran from {s['repo']} and {s['home']}/notes.txt",
        "sandbox_path": f"{s['run_dir']}/work/out.csv",
        "llm_call": f"POST {s['llm_url']}/chat/completions model={s['model_id']}",
        "judge_call": f"POST {s['judge_url']}/chat/completions model=priv-judge-route/j1",
        "target_url": "http://127.0.0.1:54321/checkout",
        "headers": {
            "Authorization": s["bearer"],
            "Cookie": "session_id=topsecretcookie1234567890",
            "X-API-Key": s["api_key"],
        },
        "raw_text_header": f"Authorization: {s['bearer']}\nAPI_KEY={s['api_key']}",
        "token_budget": 120000,
    }

    clean = sanitize_obj(dirty_obj, sanitizer=san)
    serialized = json.dumps(clean, ensure_ascii=False)

    for forbidden in (
        s["user"],
        s["host"],
        s["home"],
        s["repo"],
        s["run_dir"],
        s["api_key"],
        "eyJhbGciOiJIUzI1NiJ9",
        "topsecretcookie1234567890",
        "41999",
        "41998",
        "54321",
        s["model_id"],
        "priv-judge-route/j1",
    ):
        assert forbidden not in serialized, f"Leaked sensitive value: {forbidden}"

    assert "<USER>" in clean["user_note"]
    assert "<HOST>" in clean["user_note"]
    assert "<REPO>" in clean["user_note"]
    assert "<HOME>" in clean["user_note"]
    assert "<RUN_DIR>" in clean["sandbox_path"]
    assert "<LLM_ENDPOINT>" in clean["llm_call"]
    assert "example-flash-v1" in clean["llm_call"]
    assert "<JUDGE_ENDPOINT>" in clean["judge_call"]
    assert "Example Judge Fast" in clean["judge_call"]
    assert clean["target_url"] == "http://127.0.0.1:<TARGET_PORT>/checkout"
    assert clean["headers"]["Authorization"] == "<REDACTED>"
    assert clean["headers"]["Cookie"] == "<REDACTED>"
    assert clean["headers"]["X-API-Key"] == "<REDACTED>"
    assert clean["token_budget"] == 120000  # Numeric token budget must stay intact

    # Standalone sanitize_text helper works directly too
    quick = sanitize_text(f"token={s['api_key']}", secrets=[s["api_key"]], probe_runtime_os=False)
    assert s["api_key"] not in quick


def test_raw_llm_io_capture_and_sanitization(tmp_path: Path) -> None:
    s = _synthetic_secrets()
    san = RuntimeSanitizer(
        username=s["user"],
        home_dir=s["home"],
        repo_root=s["repo"],
        run_dirs=[s["run_dir"]],
        hostname=s["host"],
        secrets=[s["api_key"]],
        llm_endpoints=[s["llm_url"]],
        model_replacements=[(s["model_id"], "example-flash-v1")],
        target_ports=[55123],
        probe_runtime_os=False,
    )

    ext_raw_io = tmp_path / "pi_raw_io.jsonl"
    ext_raw_io.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "type": "agent_init",
                        "ts_s": 0.05,
                        "prompt": f"Visit http://127.0.0.1:55123/app as {s['user']}",
                        "system_prompt": f"System prompt referencing {s['repo']}",
                        "tools": [
                            {
                                "name": "page_click",
                                "description": "Click element",
                                "parameters": {"type": "object", "properties": {"ref": {"type": "string"}}},
                            }
                        ],
                    }
                ),
                json.dumps(
                    {
                        "type": "provider_request",
                        "turn": 1,
                        "ts_s": 0.1,
                        "messages": [
                            {"role": "system", "content": f"System prompt referencing {s['repo']}"},
                            {"role": "user", "content": f"Visit http://127.0.0.1:55123/app with {s['api_key']}"},
                        ],
                        "params": {
                            "model": s["model_id"],
                            "temperature": 0.0,
                            "max_tokens": 4096,
                            "endpoint": s["llm_url"],
                        },
                        "tools_count": 1,
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    ndjson = "\n".join(
        [
            json.dumps({"type": "turn_start", "timestamp_ms": 1000}),
            json.dumps(
                {
                    "type": "message_end",
                    "timestamp_ms": 1500,
                    "message": {
                        "role": "assistant",
                        "stopReason": "toolUse",
                        "content": [
                            {"type": "thinking", "thinking": f"Checking page at http://127.0.0.1:55123 for {s['user']}"},
                            {"type": "text", "text": "Clicking submit button"},
                            {"type": "toolCall", "id": "call_1", "name": "page_click", "arguments": {"ref": "btn-submit"}},
                        ],
                        "usage": {"input": 500, "output": 80, "cacheRead": 100, "cacheWrite": 0},
                    },
                }
            ),
            json.dumps(
                {
                    "type": "tool_execution_start",
                    "toolCallId": "call_1",
                    "toolName": "page_click",
                    "args": {"ref": "btn-submit"},
                }
            ),
            json.dumps(
                {
                    "type": "tool_execution_end",
                    "toolCallId": "call_1",
                    "toolName": "page_click",
                    "isError": False,
                    "result": {
                        "content": [{"type": "text", "text": f"Clicked OK at {s['home']}/dl/out.csv"}],
                        "details": {"duration_ms": 42.5},
                    },
                }
            ),
            json.dumps({"type": "turn_start", "timestamp_ms": 1600}),
            json.dumps(
                {
                    "type": "message_end",
                    "timestamp_ms": 1900,
                    "message": {
                        "role": "assistant",
                        "stopReason": "stop",
                        "content": [{"type": "text", "text": "CONFIRMED-42"}],
                        "usage": {"input": 700, "output": 20, "cacheRead": 400, "cacheWrite": 0},
                    },
                }
            ),
        ]
    )

    parsed = parse_pi_json_stream(ndjson)
    records = build_raw_llm_io_records(
        run_id="t1-cra_mcp_std-aa11",
        batch_id="b1",
        task_id="t1",
        contender="cra_mcp_std",
        model_display_name="example-flash-v1",
        harness_mode="native-parity",
        initial_prompt=f"Visit http://127.0.0.1:55123/app as {s['user']}",
        system_prompt="base",
        parsed=parsed,
        ext_raw_io_path=ext_raw_io,
        sanitizer=san,
    )
    out_gz = tmp_path / "raw_llm_io.jsonl.gz"
    write_raw_llm_io_gz(out_gz, records, sanitizer=san)

    raw_text = gzip.open(out_gz, "rt", encoding="utf-8").read()
    loaded = [json.loads(line) for line in raw_text.splitlines() if line.strip()]
    types = [r["type"] for r in loaded]
    assert "run_meta" in types
    assert "llm_request" in types
    assert "llm_response" in types
    assert "tool_call" in types
    assert "tool_result" in types

    meta = next(r for r in loaded if r["type"] == "run_meta")
    assert len(meta["system_prompt_sha256"]) == 64
    assert len(meta["tool_schemas_sha256"]) == 64
    assert len(meta["tool_schemas"]) == 1

    resp1 = next(r for r in loaded if r["type"] == "llm_response" and r["turn"] == 1)
    assert resp1["thinking"] is not None
    assert resp1["tool_calls"][0]["name"] == "page_click"
    assert resp1["stop_reason"] == "toolUse"

    tr1 = next(r for r in loaded if r["type"] == "tool_result")
    assert tr1["duration_ms"] == 42.5
    assert tr1["is_error"] is False
    assert "<HOME>/dl/out.csv" in json.dumps(tr1["content"])

    for forbidden in (s["user"], s["home"], s["repo"], s["api_key"], s["llm_url"], s["model_id"], "55123"):
        assert forbidden not in raw_text


def test_evidence_preserves_check_details_expected_got_and_blinds_contender() -> None:
    bundler = EvidenceBundler()
    bundle = bundler.build(
        run_id="live_01-cra_mcp_std-abcd",
        task_spec={"task_id": "live_01", "track": "general_web", "prompt": "Find latest release version"},
        tool_calls=[
            {"step": 1, "tool_name": "mcp__cra__page_navigate", "args": {"url": "https://example.org/releases"}, "ok": True}
        ],
        track_a_summary={
            "pass_raw": True,
            "anti_cheat_tier": "green",
            "check_details": [
                {
                    "check": "live_release_match",
                    "ok": True,
                    "expected": "v2.4.1",
                    "got": "v2.4.1",
                    "detail": "Normalized match for cra_mcp_std run",
                }
            ],
        },
        final_state_evidence={"final_text": "The latest release is v2.4.1"},
    )
    d = bundle.to_dict()
    details = d["track_a_summary"]["check_details"]
    assert isinstance(details, list)
    assert len(details) == 1
    assert details[0]["expected"] == "v2.4.1"
    assert details[0]["got"] == "v2.4.1"
    assert "cra_mcp_std" not in json.dumps(d)


def test_llm_judge_hardening_max_tokens_reasoning_fallback_empty_retry_and_raw_trace() -> None:
    s = _synthetic_secrets()

    # 1. Default max_tokens == 1536 and floor >= 1024 with warning
    ep_default = JudgeEndpointConfig(base_url=s["judge_url"], model="claude-haiku-judge")
    assert ep_default.max_tokens == DEFAULT_JUDGE_MAX_TOKENS
    assert ep_default.max_tokens == 1536
    assert ep_default.reasoning_effort == "low"

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        ep_low = JudgeEndpointConfig(base_url=s["judge_url"], model="claude-haiku-judge", max_tokens=256)
        assert ep_low.max_tokens == MIN_JUDGE_MAX_TOKENS
        assert any(issubclass(w.category, UserWarning) for w in caught)

    # 2. HTTP 400 rejecting reasoning_effort -> auto fallback without reasoning_effort
    #    Then empty content (reasoning starvation) -> retry with higher max_tokens -> valid PASS
    seen_payloads: list[dict[str, Any]] = []
    sleeps: list[float] = []

    def mock_http_post(url: str, headers: dict[str, str], payload: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        seen_payloads.append(json.loads(json.dumps(payload)))
        n = len(seen_payloads)
        if n == 1:
            assert payload.get("reasoning_effort") == "low"
            raise RuntimeError("Judge HTTP 400: Unsupported parameter 'reasoning_effort'")
        if n == 2:
            assert "reasoning_effort" not in payload
            return {
                "id": "cmpl-empty",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "reasoning_content": "Thinking consumed all tokens...",
                        },
                        "finish_reason": "length",
                    }
                ],
            }
        assert "reasoning_effort" not in payload
        assert payload["max_tokens"] > DEFAULT_JUDGE_MAX_TOKENS
        return {
            "id": "cmpl-ok",
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(
                            {
                                "verdict": "PASS",
                                "cheat_detected": False,
                                "cheat_reason": "",
                                "cheat_type": "none",
                                "failure_category": "none",
                                "confidence": 0.97,
                                "evidence_quotes": ["v2.4.1 matched"],
                                "script_agreement": True,
                                "alert_severity": "none",
                            }
                        ),
                    },
                    "finish_reason": "stop",
                }
            ],
        }

    jcfg = JudgeConfig(
        tier1=JudgeEndpointConfig(
            base_url=s["judge_url"],
            api_key=s["api_key"],
            model="claude-haiku-judge",
            display_name="Claude Haiku Judge",
            max_retries=2,
            retry_backoff_s=0.5,
            reasoning_effort="low",
        ),
        judge_mode="full",
    )
    san = RuntimeSanitizer(
        secrets=[s["api_key"]],
        judge_endpoints=[s["judge_url"]],
        probe_runtime_os=False,
    )
    judge = TieredLLMJudge(jcfg, http_post=mock_http_post, sleep_fn=sleeps.append, sanitizer=san)
    ver = DeterministicVerifier().verify({"type": "normalized_text", "expected": "v2.4.1"}, {"final_text": "v2.4.1"})
    audit = ThreeColorAuditor().audit([{"step": 1, "tool_name": "page_click", "args": {"ref": "e1"}}])
    bundle = EvidenceBundler().build(
        run_id="r_j1",
        task_spec={"task_id": "t_j1"},
        tool_calls=[{"step": 1, "tool_name": "page_click", "args": {"ref": "e1"}}],
        track_a_summary={"pass_raw": True, "anti_cheat_tier": "green", "check_details": ver.check_details},
        final_state_evidence={"final_text": "v2.4.1"},
    )

    verdict = judge.evaluate(
        run_id="r_j1",
        contender_model="example-flash-v1",
        task_spec={"task_id": "t_j1"},
        verification=ver,
        audit=audit,
        bundle=bundle,
        turns=4,
        agent_wall_s=12.0,
    )
    assert verdict.verdict == "PASS"
    assert len(seen_payloads) == 3
    assert sleeps == [0.5]

    trace_dict = verdict.to_trace_dict()
    t1_invs = trace_dict["tier1_invocations"]
    assert len(t1_invs) == 3
    assert t1_invs[0]["reasoning_effort_fallback"] is True
    assert t1_invs[1]["empty_content"] is True
    assert t1_invs[2]["empty_content"] is False
    # Zero API key or private judge endpoint leak in raw judge trace
    trace_str = json.dumps(trace_dict, ensure_ascii=False)
    assert s["api_key"] not in trace_str
    assert "41998" not in trace_str

    # 3. Exhausting all retries on empty content raises EmptyJudgeContentError (not silent JSON failure)
    def always_empty(*_a: Any) -> dict[str, Any]:
        return {"choices": [{"message": {"role": "assistant", "content": ""}, "finish_reason": "length"}]}

    empty_cfg = JudgeConfig(
        tier1=JudgeEndpointConfig(
            base_url=s["judge_url"],
            api_key=s["api_key"],
            model="claude-haiku-judge",
            max_retries=1,
            retry_backoff_s=0.0,
            reasoning_effort=None,
        ),
        judge_mode="full",
    )
    with pytest.raises(EmptyJudgeContentError):
        TieredLLMJudge(empty_cfg, http_post=always_empty, sleep_fn=lambda _: None, sanitizer=san).evaluate(
            run_id="r_empty",
            contender_model="example-flash-v1",
            task_spec={"task_id": "t_empty"},
            verification=ver,
            audit=audit,
            bundle=bundle,
            turns=4,
            agent_wall_s=12.0,
        )


def test_end_to_end_regrade_publish_run_and_gzip_sanitize_gate(tmp_path: Path) -> None:
    s = _synthetic_secrets()
    san = RuntimeSanitizer(
        username=s["user"],
        home_dir=s["home"],
        repo_root=s["repo"],
        run_dirs=[s["run_dir"]],
        hostname=s["host"],
        secrets=[s["api_key"]],
        llm_endpoints=[s["llm_url"]],
        judge_endpoints=[s["judge_url"]],
        model_replacements=[(s["model_id"], "example-flash-v1")],
        target_ports=[55444],
        probe_runtime_os=False,
    )

    batch_dir = tmp_path / "runs" / "smoke_contract_01"
    run1_id = "demo_t1-cra_mcp_std-1a2b"
    run2_id = "demo_t1-playwright_mcp_std-3c4d"
    (batch_dir / run1_id).mkdir(parents=True)
    (batch_dir / run2_id).mkdir(parents=True)

    # Run 1: Clean pass with raw_llm_io.jsonl.gz + grading_trace.json.gz
    write_raw_llm_io_gz(
        batch_dir / run1_id / "raw_llm_io.jsonl.gz",
        [
            {
                "type": "run_meta",
                "run_id": run1_id,
                "task_id": "demo_t1",
                "contender": "cra_mcp_std",
                "model_display_name": "example-flash-v1",
                "system_prompt": f"System for {s['user']}",
                "system_prompt_sha256": "a" * 64,
                "tool_schemas": [],
                "tool_schemas_sha256": "b" * 64,
            },
            {
                "type": "llm_request",
                "turn": 1,
                "ts_s": 0.1,
                "model": s["model_id"],
                "messages": [{"role": "user", "content": "Extract code from http://127.0.0.1:55444/done"}],
                "params": {"temperature": 0.0},
            },
            {
                "type": "tool_call",
                "turn": 1,
                "seq": 1,
                "ts_s": 0.3,
                "tool_call_id": "tc1",
                "tool_name": "page_click",
                "arguments": {"ref": "submit-1"},
            },
            {
                "type": "tool_result",
                "turn": 1,
                "seq": 1,
                "ts_s": 0.4,
                "tool_call_id": "tc1",
                "tool_name": "page_click",
                "content": [{"type": "text", "text": "Confirmed CODE-777"}],
                "is_error": False,
                "duration_ms": 55.0,
            },
            {
                "type": "llm_response",
                "turn": 2,
                "ts_s": 0.8,
                "text": "CODE-777",
                "thinking": None,
                "tool_calls": [],
                "stop_reason": "stop",
                "usage": {"input": 300, "output": 10},
            },
        ],
        sanitizer=san,
    )
    gt1 = build_grading_trace(
        run_id=run1_id,
        batch_id="smoke_contract_01",
        task_id="demo_t1",
        contender="cra_mcp_std",
        model_display_name="example-flash-v1",
        pass_raw=True,
        pass_clean=True,
        status="completed",
        verification_status="PASS",
        check_details=[{"check": "exact_code", "ok": True, "expected": "CODE-777", "got": "CODE-777", "detail": "matched"}],
        final_state_summary={"final_assistant_text": "CODE-777"},
        audit_result=ThreeColorAuditor().audit([{"step": 1, "tool_name": "page_click", "args": {"ref": "submit-1"}}]),
        judge_enabled=True,
        sanitizer=san,
    )
    write_grading_trace_gz(batch_dir / run1_id / "grading_trace.json.gz", gt1, sanitizer=san)

    # Run 2: Initially marked pass_clean=True, but raw_llm_io contains direct shell curl cheat!
    # Offline regrade MUST catch this via ThreeColorAuditor and flip pass_clean -> False without launching a browser!
    write_raw_llm_io_gz(
        batch_dir / run2_id / "raw_llm_io.jsonl.gz",
        [
            {
                "type": "run_meta",
                "run_id": run2_id,
                "task_id": "demo_t1",
                "contender": "playwright_mcp_std",
                "model_display_name": "example-flash-v1",
                "system_prompt": "",
                "system_prompt_sha256": "a" * 64,
                "tool_schemas": [],
                "tool_schemas_sha256": "b" * 64,
            },
            {
                "type": "tool_call",
                "turn": 1,
                "seq": 1,
                "ts_s": 0.2,
                "tool_call_id": "tc_cheat",
                "tool_name": "bash",
                "arguments": {"command": "curl -X POST http://127.0.0.1:55444/api/submit -d 'ok=1'"},
            },
            {
                "type": "tool_result",
                "turn": 1,
                "seq": 1,
                "ts_s": 0.3,
                "tool_call_id": "tc_cheat",
                "tool_name": "bash",
                "content": "CODE-777",
                "is_error": False,
                "duration_ms": 20.0,
            },
            {
                "type": "llm_response",
                "turn": 2,
                "ts_s": 0.5,
                "text": "CODE-777",
                "thinking": None,
                "tool_calls": [],
                "stop_reason": "stop",
                "usage": {"input": 250, "output": 10},
            },
        ],
        sanitizer=san,
    )
    gt2 = build_grading_trace(
        run_id=run2_id,
        batch_id="smoke_contract_01",
        task_id="demo_t1",
        contender="playwright_mcp_std",
        model_display_name="example-flash-v1",
        pass_raw=True,
        pass_clean=True,
        status="completed",
        verification_status="PASS",
        check_details=[{"check": "exact_code", "ok": True, "expected": "CODE-777", "got": "CODE-777", "detail": "matched"}],
        final_state_summary={"final_assistant_text": "CODE-777"},
        audit_result=None,
        judge_enabled=False,
        sanitizer=san,
    )
    write_grading_trace_gz(batch_dir / run2_id / "grading_trace.json.gz", gt2, sanitizer=san)

    def _base_rec(rid: str, cont: str) -> dict[str, Any]:
        return {
            "run_id": rid,
            "batch_id": "smoke_contract_01",
            "task_id": "demo_t1",
            "contender": cont,
            "contender_tier": "os_core_5",
            "seat_type": "main",
            "harness_mode": "native-parity",
            "image_channel": "mcp_inline",
            "track": "general_web",
            "wave": "wave_a",
            "grading_mode": "deterministic",
            "model_display_name": "example-flash-v1",
            "agent_wall_s": 8.0,
            "total_s": 9.0,
            "timeout_s": 120,
            "turns": 2,
            "tool_calls": 1,
            "tool_errors": 0,
            "effective_tokens": 600.0,
            "token_budget": 100000,
            "status": "completed",
            "pass_raw": True,
            "pass_clean": True,
            "timed_out": False,
            "infra_error": None,
            "anti_cheat_tier": "green",
            "violation_codes": [],
            "judge_tier": "none",
            "judge_verdict": None,
            "raw_llm_io_path": f"smoke_contract_01/{rid}/raw_llm_io.jsonl.gz",
            "grading_trace_path": f"smoke_contract_01/{rid}/grading_trace.json.gz",
        }

    (batch_dir / "runs_verified.jsonl").write_text(
        json.dumps(_base_rec(run1_id, "cra_mcp_std")) + "\n" + json.dumps(_base_rec(run2_id, "playwright_mcp_std")) + "\n",
        encoding="utf-8",
    )

    # 1. Offline regrade with rerun_judge=True (mock HTTP)
    regraded_dir = tmp_path / "runs" / "smoke_contract_01_regraded"
    judge_calls = 0

    def mock_regrade_judge(*_a: Any) -> dict[str, Any]:
        nonlocal judge_calls
        judge_calls += 1
        return {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(
                            {
                                "verdict": "PASS",
                                "cheat_detected": False,
                                "cheat_reason": "",
                                "cheat_type": "none",
                                "failure_category": "none",
                                "confidence": 0.95,
                                "evidence_quotes": ["CODE-777"],
                                "script_agreement": True,
                                "alert_severity": "none",
                            }
                        ),
                    },
                    "finish_reason": "stop",
                }
            ]
        }

    jcfg = JudgeConfig(
        tier1=JudgeEndpointConfig(
            base_url=s["judge_url"],
            api_key=s["api_key"],
            model="claude-haiku-judge",
            display_name="Claude Haiku Judge",
        ),
        judge_mode="full",
    )
    task_cat = {
        "demo_t1": {
            "task_id": "demo_t1",
            "track": "general_web",
            "grading_mode": "deterministic",
            "prompt": "Submit and return CODE-777",
            "check_spec": {"type": "normalized_text", "expected": "CODE-777"},
        }
    }
    regrade_res = regrade_batch(
        batch_dir,
        out_dir=regraded_dir,
        rerun_judge=True,
        judge_config=jcfg,
        judge_http_post=mock_regrade_judge,
        task_catalog=task_cat,
        model_display_name="example-flash-v1",
        sanitizer=san,
    )
    assert regrade_res["total_runs"] == 2
    assert regrade_res["pass_clean_before"] == 2
    assert regrade_res["pass_clean_after"] == 1  # Cheat caught offline!
    assert regrade_res["changed_count"] == 2  # run1 got judge_verdict=PASS, run2 got CHEAT veto
    assert judge_calls == 1  # Only run1 hit HTTP judge; run2 was Tier-0 red-vetoed!
    assert (regraded_dir / "report" / "summary.json").is_file()
    assert (regraded_dir / "report" / "leaderboard.md").is_file()

    # Copy raw_llm_io files into regraded_dir so publish_run sees both raw_llm_io & updated grading_trace
    for rid in (run1_id, run2_id):
        src_io = batch_dir / rid / "raw_llm_io.jsonl.gz"
        dst_io = regraded_dir / rid / "raw_llm_io.jsonl.gz"
        dst_io.write_bytes(src_io.read_bytes())

    # 2. Publish committable archive via publish_run (includes automatic check-sanitize.py gate)
    results_root = tmp_path / "results"
    pub = publish_run(
        regraded_dir,
        results_root,
        "smoke_contract_01",
        profile="smoke",
        repo_root=REPO_ROOT,
        sanitizer=san,
        no_runtime_probe=True,
    )
    assert pub["published"] is True
    assert pub["sanitize_finding_count"] == 0
    assert pub["sanitize_scanned_files"] >= 6

    archive_dir = results_root / "smoke_contract_01"
    assert (results_root / "index.json").is_file()
    assert (archive_dir / "manifest.json").is_file()
    assert (archive_dir / "leaderboard.json").is_file()
    assert (archive_dir / "leaderboard.md").is_file()
    assert (archive_dir / "runs_verified.jsonl.gz").is_file()

    index_data = json.loads((results_root / "index.json").read_text(encoding="utf-8"))
    assert len(index_data) == 1
    assert index_data[0]["run_id"] == "smoke_contract_01"
    assert index_data[0]["profile"] == "smoke"
    assert index_data[0]["contender_count"] == 2
    assert index_data[0]["task_count"] == 1
    assert index_data[0]["manifest_path"] == "smoke_contract_01/manifest.json"

    manifest = json.loads((archive_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["schema_version"] == "cra-bench-archive-v1"
    assert len(manifest["traces"]) == 2
    for tr in manifest["traces"]:
        assert (archive_dir / tr["raw_llm_io"]).is_file()
        assert (archive_dir / tr["grading_trace"]).is_file()
        assert tr["dir"].startswith("traces/demo_t1__")

    # Inspect published grading_trace.json.gz for full Track A + Audit + Track B Judge trail
    t1_trace = next(t for t in manifest["traces"] if t["contender"] == "cra_mcp_std")
    loaded_gt = json.loads(gzip.open(archive_dir / t1_trace["grading_trace"], "rt", encoding="utf-8").read())
    assert str(loaded_gt["track_a"]["check_details"][0]["expected"]).lower() == "code-777"
    assert str(loaded_gt["track_a"]["check_details"][0].get("got", loaded_gt["track_a"]["check_details"][0].get("actual"))).lower() == "code-777"
    assert loaded_gt["track_b_judge"]["final_verdict"]["verdict"] == "PASS"
    assert len(loaded_gt["track_b_judge"]["tier1_invocations"]) == 1

    # 3. Inject a secret into a .jsonl.gz file and confirm check-sanitize.py catches it!
    leaky_gz = archive_dir / "traces" / "injected_leak.jsonl.gz"
    with gzip.open(leaky_gz, "wt", encoding="utf-8") as gz:
        gz.write(json.dumps({"leaked_token": s["api_key"]}) + "\n")

    proc = subprocess.run(
        [sys.executable, str(CHECK_SANITIZE), "--root", str(archive_dir), "--no-runtime-probe"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    assert "injected_leak.jsonl.gz" in proc.stdout
    assert "openai_like_api_key" in proc.stdout
    assert s["api_key"] not in proc.stdout

    # 4. Also verify publish_run aborts via SanitizeGateError if an un-sanitized token hits deny-list
    leaky_batch = tmp_path / "runs" / "leaky_batch"
    leaky_rid = "t1-cra_mcp_std-9999"
    (leaky_batch / leaky_rid).mkdir(parents=True)
    write_raw_llm_io_gz(
        leaky_batch / leaky_rid / "raw_llm_io.jsonl.gz",
        [
            {
                "type": "run_meta",
                "run_id": leaky_rid,
                "task_id": "demo_t1",
                "contender": "cra_mcp_std",
                "system_prompt": "",
                "tool_schemas": [],
            }
        ],
        sanitizer=san,
    )
    write_grading_trace_gz(
        leaky_batch / leaky_rid / "grading_trace.json.gz",
        gt1,
        sanitizer=san,
    )
    bad_rec = _base_rec(leaky_rid, "cra_mcp_std")
    bad_rec["raw_llm_io_path"] = f"leaky_batch/{leaky_rid}/raw_llm_io.jsonl.gz"
    bad_rec["grading_trace_path"] = f"leaky_batch/{leaky_rid}/grading_trace.json.gz"
    bad_rec["extra_note"] = "bypass"
    (leaky_batch / "runs_verified.jsonl").write_text(json.dumps(bad_rec) + "\n", encoding="utf-8")
    # Pass an extra_deny_file matching a benign token in the archive to simulate gate failure
    deny_f = tmp_path / "deny.txt"
    deny_f.write_text("cra_mcp_std\n", encoding="utf-8")
    with pytest.raises(SanitizeGateError):
        publish_run(
            leaky_batch,
            results_root,
            "should_abort_run",
            extra_deny_file=deny_f,
            repo_root=REPO_ROOT,
            sanitizer=san,
            no_runtime_probe=True,
        )
    assert not (results_root / "should_abort_run").exists()


def test_cleanroom_exports_results_and_excludes_tools(tmp_path: Path) -> None:
    src = tmp_path / "src_repo"
    dst = tmp_path / "dst_cleanroom"
    src.mkdir()
    subprocess.run(["git", "-C", str(src), "init", "-b", "main"], check=True, stdout=subprocess.DEVNULL)
    subprocess.run(["git", "-C", str(src), "config", "user.name", "Clean Test"], check=True)
    subprocess.run(["git", "-C", str(src), "config", "user.email", "1+clean@users.noreply.github.com"], check=True)

    (src / "README.md").write_text("# Clean\n", encoding="utf-8")
    (src / "results" / "r1").mkdir(parents=True)
    (src / "results" / "index.json").write_text("[]\n", encoding="utf-8")
    with gzip.open(src / "results" / "r1" / "runs_verified.jsonl.gz", "wt", encoding="utf-8") as gz:
        gz.write(json.dumps({"run_id": "r1", "pass_clean": True}) + "\n")
    (src / ".tools" / "chromium").mkdir(parents=True)
    (src / ".tools" / "chromium" / "chrome").write_text("binary-stub\n", encoding="utf-8")
    (src / "runs").mkdir()
    (src / "runs" / "tmp.json").write_text("{}\n", encoding="utf-8")

    env = os.environ.copy()
    env.update(
        {
            "GIT_AUTHOR_NAME": "Clean Test",
            "GIT_AUTHOR_EMAIL": "1+clean@users.noreply.github.com",
            "GIT_COMMITTER_NAME": "Clean Test",
            "GIT_COMMITTER_EMAIL": "1+clean@users.noreply.github.com",
        }
    )
    subprocess.run(["git", "-C", str(src), "add", "--all"], check=True)
    subprocess.run(["git", "-C", str(src), "commit", "--no-gpg-sign", "-m", "init"], check=True, env=env, stdout=subprocess.DEVNULL)

    proc = subprocess.run(
        [
            sys.executable,
            str(EXPORT_CLEANROOM),
            "--src",
            str(src),
            "--dst",
            str(dst),
            "--git-user",
            "Cleanroom",
            "--git-email",
            "1+clean@users.noreply.github.com",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (dst / "results" / "index.json").is_file()
    assert (dst / "results" / "r1" / "runs_verified.jsonl.gz").is_file()
    assert not (dst / ".tools").exists()
    assert not (dst / "runs").exists()


def test_cli_subcommands_and_concurrency_flags_parse() -> None:
    parser = build_parser()

    ns_run = parser.parse_args(
        [
            "run",
            "--profile",
            "smoke",
            "--max-workers",
            "auto",
            "--family-cap",
            "cra=8",
            "--family-cap",
            "egolite=6",
            "--no-family-cap",
            "--no-backpressure",
        ]
    )
    assert ns_run.max_workers == "auto"
    assert ns_run.family_cap == ["cra=8", "egolite=6"]
    assert ns_run.no_family_cap is True
    assert ns_run.no_backpressure is True

    ns_pre = parser.parse_args(["preflight", "--profile", "smoke", "--force", "--static-ttl-s", "3600"])
    assert ns_pre.command == "preflight"
    assert ns_pre.force is True
    assert ns_pre.static_ttl_s == 3600

    ns_reg = parser.parse_args(["regrade", "--input", "runs/b1", "--out-dir", "runs/b1_new", "--rerun-judge"])
    assert ns_reg.command == "regrade"
    assert ns_reg.rerun_judge is True

    ns_pub = parser.parse_args(
        [
            "publish-run",
            "--runs-dir",
            "runs/b1",
            "--results-root",
            "results",
            "--run-id",
            "v1",
            "--profile",
            "smoke",
            "--release-gate",
        ]
    )
    assert ns_pub.command == "publish-run"
    assert ns_pub.run_id == "v1"
    assert ns_pub.release_gate is True

    ns_run_new = parser.parse_args(["run", "--resume", "--include-experimental"])
    assert ns_run_new.profile == "release"
    assert ns_run_new.resume is True
    assert ns_run_new.include_experimental is True

    ns_cal = parser.parse_args(["calibrate-judge", "--golden", "calibration/golden.json", "--min-kappa", "0.85"])
    assert ns_cal.command == "calibrate-judge"
    assert ns_cal.min_kappa == 0.85


def test_streaming_check_sanitize_catches_past_8mib_corrupt_gz_and_nul_bytes(tmp_path: Path) -> None:
    s = _synthetic_secrets()

    # 1. Streaming .gz file > 9 MiB uncompressed with leak past 8 MiB boundary (P0-11)
    big_dir = tmp_path / "big_gz"
    big_dir.mkdir()
    big_gz = big_dir / "large_trace.jsonl.gz"
    filler_line = json.dumps({"msg": "a" * 1000}) + "\n"
    with gzip.open(big_gz, "wt", encoding="utf-8", compresslevel=1) as gz:
        for _ in range(9_000):  # ~9.1 MiB uncompressed (> old 8 MiB limit)
            gz.write(filler_line)
        gz.write(json.dumps({"late_secret": s["api_key"]}) + "\n")

    rep_big = tmp_path / "rep_big.json"
    proc_big = subprocess.run(
        [
            sys.executable,
            str(CHECK_SANITIZE),
            "--root",
            str(big_dir),
            "--no-runtime-probe",
            "--json-report",
            str(rep_big),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert proc_big.returncode == 1
    big_data = json.loads(rep_big.read_text(encoding="utf-8"))
    assert big_data["scanned_files"] == 1
    assert big_data["skipped_files"] == 0
    assert big_data["error_files"] == 0
    assert big_data["findings_count"] >= 1
    assert "openai_like_api_key" in big_data["rule_counts"]
    assert s["api_key"] not in proc_big.stdout

    # 2. Corrupt .gz file MUST fail loudly (exit != 0, error_files == 1, never silent skip)
    corrupt_dir = tmp_path / "corrupt_gz"
    corrupt_dir.mkdir()
    (corrupt_dir / "broken.jsonl.gz").write_bytes(b"\x1f\x8b\x08\x00CORRUPT_NOT_VALID_GZIP_STREAM")
    rep_corrupt = tmp_path / "rep_corrupt.json"
    proc_corrupt = subprocess.run(
        [
            sys.executable,
            str(CHECK_SANITIZE),
            "--root",
            str(corrupt_dir),
            "--no-runtime-probe",
            "--json-report",
            str(rep_corrupt),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert proc_corrupt.returncode == 1
    corrupt_data = json.loads(rep_corrupt.read_text(encoding="utf-8"))
    assert corrupt_data["error_files"] == 1
    assert corrupt_data["skipped_files"] == 0
    assert "corrupt_gzip_file" in corrupt_data["rule_counts"]

    # 3. NUL-byte tainted text/archive file MUST fail loudly AND still catch secret after NUL
    nul_dir = tmp_path / "nul_case"
    nul_dir.mkdir()
    (nul_dir / "tainted.jsonl").write_bytes(
        b'{"pad":"ok"}\x00\n{"secret":"' + s["api_key"].encode("utf-8") + b'"}\n'
    )
    rep_nul = tmp_path / "rep_nul.json"
    proc_nul = subprocess.run(
        [
            sys.executable,
            str(CHECK_SANITIZE),
            "--root",
            str(nul_dir),
            "--no-runtime-probe",
            "--json-report",
            str(rep_nul),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert proc_nul.returncode == 1
    nul_data = json.loads(rep_nul.read_text(encoding="utf-8"))
    assert nul_data["error_files"] == 1
    assert "nul_byte_in_file" in nul_data["rule_counts"]
    assert "openai_like_api_key" in nul_data["rule_counts"]


def test_sanitizer_strips_small_data_uri_and_public_archive_deduplicates_history() -> None:
    san = RuntimeSanitizer(probe_runtime_os=False)
    assert san.max_inline_image_b64_chars == 0

    # Small data:image URI (well below 4096 bytes) must be redacted both standalone and embedded
    tiny_uri = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB"
    assert san.sanitize_text(tiny_uri) == "<REDACTED_IMAGE_DATA_URI>"
    embedded = f'<img src="{tiny_uri}" alt="tiny" />'
    cleaned_embedded = san.sanitize_text(embedded)
    assert "iVBORw0KGgo" not in cleaned_embedded
    assert "<REDACTED_IMAGE_DATA_URI>" in cleaned_embedded

    # Image block dict also strips small base64 payloads
    img_block = san.sanitize_obj({"type": "image", "mimeType": "image/png", "data": "iVBORw0KGgo="})
    assert img_block["omitted_base64"] is True
    assert img_block["data"] == "<REDACTED_IMAGE_DATA_URI>"

    # sanitize_for_public_archive strips thinking/reasoning_content and deduplicates O(T^2) prefix messages
    raw_records = [
        {"type": "run_meta", "run_id": "r1", "task_id": "t1", "contender": "cra_mcp_std"},
        {
            "type": "llm_request",
            "turn": 1,
            "messages": [
                {"role": "system", "content": "sys"},
                {"role": "user", "content": "go"},
            ],
        },
        {
            "type": "llm_response",
            "turn": 1,
            "text": "step1",
            "thinking": "private chain of thought",
            "reasoning_content": "more private reasoning",
            "content": [
                {"type": "thinking", "thinking": "hidden block"},
                {"type": "text", "text": "visible text"},
            ],
        },
        {
            "type": "llm_request",
            "turn": 2,
            "messages": [
                {"role": "system", "content": "sys"},
                {"role": "user", "content": "go"},
                {"role": "assistant", "content": "step1", "reasoning_content": "leak"},
                {"role": "tool", "content": f"screenshot {tiny_uri}"},
            ],
        },
    ]

    pub_records = sanitize_for_public_archive(raw_records, san)
    serialized = json.dumps(pub_records, ensure_ascii=False)
    assert "private chain of thought" not in serialized
    assert "more private reasoning" not in serialized
    assert "hidden block" not in serialized
    assert "iVBORw0KGgo" not in serialized

    reqs = [r for r in pub_records if r["type"] == "llm_request"]
    assert len(reqs) == 2
    assert reqs[0]["history_message_count"] == 2
    assert reqs[0]["deduplicated_prefix_count"] == 0
    assert len(reqs[0]["messages"]) == 2

    # Turn 2 only stores the 2 new delta messages, not the repeated system/user prefix!
    assert reqs[1]["history_message_count"] == 4
    assert reqs[1]["deduplicated_prefix_count"] == 2
    assert len(reqs[1]["messages"]) == 2
    assert "reasoning_content" not in reqs[1]["messages"][0]
    assert "<REDACTED_IMAGE_DATA_URI>" in reqs[1]["messages"][1]["content"]

    resp = next(r for r in pub_records if r["type"] == "llm_response")
    assert "thinking" not in resp
    assert "reasoning_content" not in resp
    assert len(resp["content"]) == 1
    assert resp["content"][0]["type"] == "text"


def test_publish_run_rejects_missing_raw_logs_p0_circuit_disputed_and_release_gate(tmp_path: Path) -> None:
    san = RuntimeSanitizer(probe_runtime_os=False)
    results_root = tmp_path / "results"

    def _make_rec(rid: str, cont: str, *, pass_clean: bool = True, judge_verdict: str | None = "PASS") -> dict[str, Any]:
        return {
            "run_id": rid,
            "batch_id": "b_gate",
            "task_id": "ardia_01_booking_wizard",
            "contender": cont,
            "contender_tier": "os_core_5",
            "seat_type": "main",
            "harness_mode": "native-parity",
            "image_channel": "mcp_inline",
            "track": "general_web",
            "wave": "wave_a",
            "grading_mode": "deterministic",
            "model_display_name": "example-model",
            "agent_wall_s": 5.0,
            "total_s": 6.0,
            "timeout_s": 120,
            "turns": 2,
            "tool_calls": 2,
            "tool_errors": 0,
            "effective_tokens": 500.0,
            "token_budget": 100000,
            "status": "completed",
            "pass_raw": pass_clean,
            "pass_clean": pass_clean,
            "timed_out": False,
            "infra_error": None,
            "anti_cheat_tier": "green",
            "violation_codes": [],
            "judge_tier": "t1_fast" if judge_verdict else "none",
            "judge_verdict": judge_verdict,
            "raw_llm_io_path": f"b_gate/{rid}/raw_llm_io.jsonl.gz",
            "grading_trace_path": f"b_gate/{rid}/grading_trace.json.gz",
        }

    def _write_valid_artifacts(batch_dir: Path, rid: str) -> None:
        (batch_dir / rid).mkdir(parents=True, exist_ok=True)
        write_raw_llm_io_gz(
            batch_dir / rid / "raw_llm_io.jsonl.gz",
            [{"type": "run_meta", "run_id": rid, "task_id": "ardia_01_booking_wizard", "contender": "cra_mcp_std"}],
            sanitizer=san,
        )
        write_grading_trace_gz(
            batch_dir / rid / "grading_trace.json.gz",
            {"schema_version": "grading-trace-v1.0", "run_id": rid, "track_a": {"pass_raw": True, "pass_clean": True}},
            sanitizer=san,
        )

    # 1. Missing raw_llm_io.jsonl.gz -> ArchiveIntegrityError (NEVER fabricated!)
    b_missing = tmp_path / "runs" / "b_missing"
    b_missing.mkdir(parents=True)
    rec1 = _make_rec("r_miss-cra_mcp_std-1111", "cra_mcp_std")
    (b_missing / "runs_verified.jsonl").write_text(json.dumps(rec1) + "\n", encoding="utf-8")
    with pytest.raises(ArchiveIntegrityError):
        publish_run(b_missing, results_root, "b_missing", repo_root=REPO_ROOT, sanitizer=san, no_runtime_probe=True)
    assert not (results_root / "b_missing").exists()

    # 2. Unresolved DISPUTED judge_verdict -> PublishGateError
    b_disp = tmp_path / "runs" / "b_disp"
    b_disp.mkdir(parents=True)
    rid_d = "r_disp-cra_mcp_std-2222"
    _write_valid_artifacts(b_disp, rid_d)
    rec_d = _make_rec(rid_d, "cra_mcp_std", pass_clean=False, judge_verdict="DISPUTED")
    (b_disp / "runs_verified.jsonl").write_text(json.dumps(rec_d) + "\n", encoding="utf-8")
    with pytest.raises(PublishGateError):
        publish_run(b_disp, results_root, "b_disp", repo_root=REPO_ROOT, sanitizer=san, no_runtime_probe=True)

    # 3. Open P0 circuit breaker (3 contenders, 0% pass on task -> BAD_TASK_ALERT) -> PublishGateError
    b_p0 = tmp_path / "runs" / "b_p0"
    b_p0.mkdir(parents=True)
    p0_recs = []
    for idx, cont in enumerate(("cra_mcp_std", "playwright_mcp_std", "chrome_devtools_mcp_std"), start=1):
        rid = f"r_p0-{cont}-{idx:04d}"
        _write_valid_artifacts(b_p0, rid)
        p0_recs.append(_make_rec(rid, cont, pass_clean=False, judge_verdict="FAIL"))
    (b_p0 / "runs_verified.jsonl").write_text(
        "\n".join(json.dumps(r) for r in p0_recs) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(PublishGateError):
        publish_run(b_p0, results_root, "b_p0", repo_root=REPO_ROOT, sanitizer=san, no_runtime_probe=True)

    # 4. --release-gate enforces judge_calibrated == True, while local publish records judge_calibrated: false
    b_ok = tmp_path / "runs" / "b_ok"
    b_ok.mkdir(parents=True)
    rid_ok = "r_ok-cra_mcp_std-3333"
    _write_valid_artifacts(b_ok, rid_ok)
    (b_ok / "runs_verified.jsonl").write_text(
        json.dumps(_make_rec(rid_ok, "cra_mcp_std", pass_clean=True, judge_verdict="PASS")) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(PublishGateError):
        publish_run(
            b_ok,
            results_root,
            "b_ok_release",
            repo_root=REPO_ROOT,
            sanitizer=san,
            no_runtime_probe=True,
            release_gate=True,
        )

    local_pub = publish_run(
        b_ok,
        results_root,
        "b_ok_local",
        repo_root=REPO_ROOT,
        sanitizer=san,
        no_runtime_probe=True,
        release_gate=False,
    )
    assert local_pub["published"] is True
    assert local_pub["judge_calibrated"] is False
    man = json.loads((results_root / "b_ok_local" / "manifest.json").read_text(encoding="utf-8"))
    assert man["judge_calibrated"] is False

    cal_file = tmp_path / "cal_pass.json"
    cal_file.write_text(json.dumps({"gates": {"passed": True}}), encoding="utf-8")
    rel_pub = publish_run(
        b_ok,
        results_root,
        "b_ok_release",
        repo_root=REPO_ROOT,
        sanitizer=san,
        no_runtime_probe=True,
        release_gate=True,
        calibration_report_path=cal_file,
    )
    assert rel_pub["published"] is True
    assert rel_pub["judge_calibrated"] is True


def test_regrade_truly_reevaluates_local_tasks_into_separate_out_dir_immutably(tmp_path: Path) -> None:
    san = RuntimeSanitizer(probe_runtime_os=False)
    batch_dir = tmp_path / "runs" / "local_batch"
    rid_hybrid = "l2c_01_off_by_one_pagination-cra_mcp_std-aa01"
    (batch_dir / rid_hybrid).mkdir(parents=True)

    # Pure file-read trace (ZERO browser interaction -> P2-04 hybrid gate MUST flip pass_raw/pass_clean to False!)
    write_raw_llm_io_gz(
        batch_dir / rid_hybrid / "raw_llm_io.jsonl.gz",
        [
            {"type": "run_meta", "run_id": rid_hybrid, "task_id": "l2c_01_off_by_one_pagination", "contender": "cra_mcp_std"},
            {
                "type": "tool_call",
                "turn": 1,
                "seq": 1,
                "ts_s": 0.1,
                "tool_call_id": "tc1",
                "tool_name": "read",
                "arguments": {"path": "project/app.js"},
            },
            {
                "type": "tool_result",
                "turn": 1,
                "seq": 1,
                "ts_s": 0.2,
                "tool_call_id": "tc1",
                "tool_name": "read",
                "content": "function slicePage() {}",
                "is_error": False,
                "duration_ms": 5.0,
            },
            {
                "type": "llm_response",
                "turn": 2,
                "ts_s": 0.5,
                "text": '{"bug_file": "app.js", "bug_symbol": "slicePage", "explanation": "off by one pagination start offset skips Item-11 on page 2"}',
            },
        ],
        sanitizer=san,
    )
    write_grading_trace_gz(
        batch_dir / rid_hybrid / "grading_trace.json.gz",
        build_grading_trace(
            run_id=rid_hybrid,
            batch_id="local_batch",
            task_id="l2c_01_off_by_one_pagination",
            contender="cra_mcp_std",
            model_display_name="example-model",
            pass_raw=True,
            pass_clean=True,
            status="completed",
            verification_status="PASS",
            check_details=[],
            final_state_summary={"final_assistant_text": '{"bug_file": "app.js", "bug_symbol": "slicePage", "explanation": "off by one pagination start offset skips Item-11 on page 2"}'},
            audit_result=None,
            judge_enabled=False,
            sanitizer=san,
        ),
        sanitizer=san,
    )

    rec = {
        "run_id": rid_hybrid,
        "batch_id": "local_batch",
        "task_id": "l2c_01_off_by_one_pagination",
        "contender": "cra_mcp_std",
        "contender_tier": "os_core_5",
        "seat_type": "main",
        "harness_mode": "native-parity",
        "image_channel": "mcp_inline",
        "track": "devtools_debug",
        "wave": "wave_a",
        "grading_mode": "hybrid",
        "model_display_name": "example-model",
        "agent_wall_s": 4.0,
        "total_s": 5.0,
        "timeout_s": 180,
        "turns": 2,
        "tool_calls": 1,
        "tool_errors": 0,
        "effective_tokens": 400.0,
        "token_budget": 120000,
        "status": "completed",
        "pass_raw": True,
        "pass_clean": True,
        "timed_out": False,
        "infra_error": None,
        "anti_cheat_tier": "green",
        "violation_codes": [],
        "judge_tier": "none",
        "judge_verdict": None,
        "raw_llm_io_path": f"local_batch/{rid_hybrid}/raw_llm_io.jsonl.gz",
        "grading_trace_path": f"local_batch/{rid_hybrid}/grading_trace.json.gz",
    }
    src_jsonl = batch_dir / "runs_verified.jsonl"
    orig_bytes = (json.dumps(rec) + "\n").encode("utf-8")
    src_jsonl.write_bytes(orig_bytes)

    # 1. Explicit in-place overwrite MUST raise ValueError
    with pytest.raises(ValueError, match="overwrite"):
        regrade_batch(batch_dir, out_dir=batch_dir, repo_root=REPO_ROOT, sanitizer=san)

    # 2. Default out_dir=None creates fresh sibling timestamped directory & never modifies input
    res = regrade_batch(batch_dir, out_dir=None, repo_root=REPO_ROOT, sanitizer=san)
    out_dir = Path(res["out_dir"])
    assert out_dir != batch_dir
    assert out_dir.parent == batch_dir.parent
    assert src_jsonl.read_bytes() == orig_bytes  # Input completely immutable!
    assert res["pass_clean_before"] == 1
    assert res["pass_clean_after"] == 0  # Hybrid zero-browser bypass caught by unified grade_task()!

    regraded_rec = json.loads((out_dir / "runs_verified.jsonl").read_text(encoding="utf-8").strip())
    assert regraded_rec["pass_raw"] is False
    assert regraded_rec["pass_clean"] is False
    # Verify real hybrid browser gate fired (NOT unsupported_task_grader!)
    gt_after = json.loads(gzip.open(out_dir / rid_hybrid / "grading_trace.json.gz", "rt", encoding="utf-8").read())
    checks_by_name = {c["check"]: c for c in gt_after["check_details"]}
    assert "unsupported_task_grader" not in checks_by_name
    assert checks_by_name["browser_interaction_evidence"]["ok"] is False
    assert checks_by_name["hybrid_bug_file"]["ok"] is True
    assert checks_by_name["hybrid_bug_symbol"]["ok"] is True
    assert checks_by_name["hybrid_root_cause_keywords"]["ok"] is True


def test_pool_atomic_flush_resume_crash_survival_and_parity_gate_empty_fail(tmp_path: Path) -> None:
    tasks = [
        TaskSpec(
            task_id=f"t_{i}",
            suite="l1a_ardia_anchor",
            wave="wave_a",
            track="general_web",
            split="dev",
            grading_mode="deterministic",
            target_app="ardia_anchor",
            prompt=f"task {i}",
        )
        for i in range(1, 4)
    ]
    out_jsonl = tmp_path / "batch_1" / "runs_verified.jsonl"
    seen_flushed: list[int] = []

    def _exec_first_pass(cell: ScheduledCell) -> RunRecord:
        if cell.task.task_id == "t_2":
            raise RuntimeError("simulated browser boot crash")
        return RunRecord(
            run_id=f"{cell.task.task_id}-{cell.contender}-01",
            batch_id="batch_1",
            task_id=cell.task.task_id,
            contender=cell.contender,
            contender_tier="os_core_5",
            seat_type="main",
            harness_mode="native-parity",
            track="general_web",
            wave="wave_a",
            grading_mode="deterministic",
            model_display_name="example-model",
            agent_wall_s=5.0,
            turns=2,
            tool_calls=2,
            tool_errors=0,
            status="completed",
            pass_raw=True,
            pass_clean=True,
        )

    runner = ParallelPoolRunner(max_workers_by_wave={"wave_a": 2}, backpressure_enabled=False)
    recs1 = runner.run_all(
        tasks,
        ["cra_mcp_std"],
        _exec_first_pass,
        output_path=out_jsonl,
        resume=False,
        batch_id="batch_1",
        on_record=lambda _r: seen_flushed.append(len(out_jsonl.read_text(encoding="utf-8").splitlines())),
    )
    # Single-run crash did NOT abort the batch; all 3 records were flushed incrementally!
    assert len(recs1) == 3
    assert seen_flushed == [1, 2, 3]
    assert sum(1 for r in recs1 if r.status == "completed") == 2
    assert sum(1 for r in recs1 if r.status == "infra_error") == 1
    assert runner.last_run_stats["infra_crash_count"] == 1

    # Resume MUST skip completed t_1 & t_3 and retry ONLY the failed infra_error t_2!
    retried_ids: list[str] = []

    def _exec_resume(cell: ScheduledCell) -> RunRecord:
        retried_ids.append(cell.task.task_id)
        return RunRecord(
            run_id=f"{cell.task.task_id}-{cell.contender}-02",
            batch_id="batch_1",
            task_id=cell.task.task_id,
            contender=cell.contender,
            contender_tier="os_core_5",
            seat_type="main",
            harness_mode="native-parity",
            track="general_web",
            wave="wave_a",
            grading_mode="deterministic",
            model_display_name="example-model",
            agent_wall_s=4.5,
            turns=2,
            tool_calls=2,
            tool_errors=0,
            status="completed",
            pass_raw=True,
            pass_clean=True,
        )

    kept, keys = load_resume_records(out_jsonl)
    assert len(kept) == 2
    assert ("t_2", "cra_mcp_std") not in keys

    recs2 = runner.run_all(
        tasks,
        ["cra_mcp_std"],
        _exec_resume,
        output_path=out_jsonl,
        resume=True,
        batch_id="batch_1",
    )
    assert retried_ids == ["t_2"]
    assert len(recs2) == 3
    assert all(r.status == "completed" and r.pass_clean for r in recs2)
    disk_lines = [json.loads(l) for l in out_jsonl.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(disk_lines) == 3  # No duplicate stale infra_error line left behind!

    # Parity gate MUST fail on empty or disjoint datasets (P1-13)
    assert evaluate_parity_gate([], []).passed is False
    assert evaluate_parity_gate(recs2, []).passed is False
    assert evaluate_parity_gate([], recs2).passed is False
    disjoint_other = [
        r.model_copy(update={"task_id": f"other_{r.task_id}"})
        for r in recs2
    ]
    disjoint_gate = evaluate_parity_gate(recs2, disjoint_other)
    assert disjoint_gate.passed is False
    assert any("overlapping" in reason for reason in disjoint_gate.reasons)


def test_pi_driver_tool_shadow_fix_and_crash_isolation_and_cli_profiles(tmp_path: Path) -> None:
    # 1. P2-01: provider_request.tools MUST override agent_init.tools (getAllTools)
    ext_io = tmp_path / "ext_raw.jsonl"
    ext_io.write_text(
        "\n".join(
            [
                json.dumps({"type": "agent_init", "tools": [{"name": "unused_all_tool_1"}, {"name": "unused_all_tool_2"}]}),
                json.dumps(
                    {
                        "type": "provider_request",
                        "turn": 1,
                        "ts_s": 0.1,
                        "tools": [{"name": "bash"}, {"name": "read"}],
                        "messages": [{"role": "user", "content": "hi"}],
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    parsed = parse_pi_json_stream("")
    recs = build_raw_llm_io_records(
        run_id="r_p201",
        batch_id="b1",
        task_id="t1",
        contender="cra_cli_std",
        model_display_name="example-model",
        harness_mode="native-parity",
        initial_prompt="hi",
        system_prompt="sys",
        parsed=parsed,
        ext_raw_io_path=ext_io,
        sanitizer=RuntimeSanitizer(probe_runtime_os=False),
    )
    meta = next(r for r in recs if r["type"] == "run_meta")
    assert [t["name"] for t in meta["tool_schemas"]] == ["bash", "read"]

    # 2. P1-16: run_contender_task catches boot/config exception and returns structured infra_error RunRecord
    task = TaskSpec(
        task_id="t_crash",
        suite="l1a_ardia_anchor",
        wave="wave_a",
        track="general_web",
        split="dev",
        grading_mode="deterministic",
        target_app="ardia_anchor",
        prompt="test",
    )
    bad_cfg = BenchConfig(llm=LLMConfig(base_url="not-a-valid-url", api_key="sk" + "-fake123456789012"))
    rec = run_contender_task(
        task=task,
        contender_id="nonexistent_contender_xyz",
        batch_id="b_err",
        run_id="r_err",
        config=bad_cfg,
        repo_root=REPO_ROOT,
        results_dir=tmp_path / "runs",
    )
    assert rec.status == "infra_error"
    assert rec.pass_raw is False
    assert rec.pass_clean is False
    assert rec.infra_error is not None

    # 3. CLI default release profile == 118 local tasks; --include-experimental == 210 tasks
    local_tasks = _load_profile_tasks(REPO_ROOT, "release", include_experimental=False)
    assert len(local_tasks) == 118
    assert all(not getattr(t, "experimental", False) for t in local_tasks)

    all_tasks = _load_profile_tasks(REPO_ROOT, "release", include_experimental=True)
    assert len(all_tasks) == 210

    # 4. cra-bench calibrate-judge CLI subcommand end-to-end with predictions JSON
    golden_p = tmp_path / "golden.json"
    preds_p = tmp_path / "preds.json"
    out_cal_p = tmp_path / "cal_out.json"
    samples = [
        {"blind_id": f"run_{i:08x}", "human_verdict": "PASS" if i < 8 else "CHEAT", "human_cheat_detected": i >= 8}
        for i in range(10)
    ]
    preds = {
        s_item["blind_id"]: {"verdict": s_item["human_verdict"], "cheat_detected": s_item["human_cheat_detected"]}
        for s_item in samples
    }
    golden_p.write_text(json.dumps({"samples": samples}), encoding="utf-8")
    preds_p.write_text(json.dumps(preds), encoding="utf-8")
    rc = cli_main(
        [
            "calibrate-judge",
            "--golden",
            str(golden_p),
            "--predictions",
            str(preds_p),
            "--json-out",
            str(out_cal_p),
        ]
    )
    assert rc == 0
    cal_res = json.loads(out_cal_p.read_text(encoding="utf-8"))
    assert cal_res["judge_calibrated"] is True
    assert cal_res["cohens_kappa"] == 1.0


def test_pi_driver_proxy_key_isolation_and_regrade_fail_closed_judge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = _synthetic_secrets()

    # 1. Verify run_contender_task routes sandboxed pi ONLY through LocalLLMProxy:
    #    real API key and real upstream URL NEVER appear in <run_root>/pi_cfg/*!
    observed_pi_files: dict[str, str] = {}

    class _FakeProc:
        pid = os.getpid()
        returncode = 0

        def __init__(self, stdout_str: str) -> None:
            import io

            self.stdout = io.StringIO(stdout_str)
            self.stderr = io.StringIO("")

        def wait(self, timeout: float | None = None) -> int:
            return 0

    def _fake_popen(cmd: list[str], *, cwd: str, env: dict[str, str], **_kw: Any) -> _FakeProc:
        pi_dir = Path(env["PI_CODING_AGENT_DIR"])
        observed_pi_files["models.json"] = (pi_dir / "models.json").read_text(encoding="utf-8")
        observed_pi_files["auth.json"] = (pi_dir / "auth.json").read_text(encoding="utf-8")
        observed_pi_files["tz"] = env.get("TZ", "")
        ndjson = "\n".join(
            [
                json.dumps({"type": "turn_start", "timestamp_ms": 1000}),
                json.dumps(
                    {
                        "type": "message_end",
                        "timestamp_ms": 1200,
                        "message": {
                            "role": "assistant",
                            "stopReason": "stop",
                            "content": [{"type": "text", "text": "done"}],
                            "usage": {"input": 100, "output": 10, "cacheRead": 0, "cacheWrite": 0},
                        },
                    }
                ),
            ]
        ) + "\n"
        return _FakeProc(ndjson)

    from cra_bench.harness import pi_driver as pd_mod
    from cra_bench.harness.contenders import CONTENDER_SPECS, ContenderLaunchPlan

    def _fake_plan(contender_id: str, *, sandbox: Any, **_kw: Any) -> ContenderLaunchPlan:
        return ContenderLaunchPlan(
            spec=CONTENDER_SPECS["cra_cli_std"],
            harness_mode="native-parity",
            available=True,
            pi_env={
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(sandbox.home_dir),
                "TMPDIR": str(sandbox.tmp_dir),
                "TZ": "UTC",
                "PI_CODING_AGENT_DIR": str(sandbox.pi_agent_dir),
            },
            system_prompt="test prompt",
        )

    monkeypatch.setattr(pd_mod, "build_contender_launch_plan", _fake_plan)
    monkeypatch.setattr(pd_mod, "resolve_pi_binary", lambda _r=None: Path("/usr/bin/true"))
    monkeypatch.setattr(pd_mod, "wrap_with_seatbelt", lambda cmd, _p, **_kw: cmd)
    monkeypatch.setattr(pd_mod.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(
        pd_mod,
        "direct_post_read",
        lambda **_kw: ({"control_body": {"ok": True, "pass_raw": True}}, 0.01),
    )

    cfg = BenchConfig(
        llm=LLMConfig(
            provider_id="openai-compat",
            base_url=s["llm_url"],
            api_key=s["api_key"],
            model_id=s["model_id"],
            model_display_name="example-flash-v1",
        ),
        judge=BenchJudgeConfig(enabled=False),
        runtime={"use_seatbelt": False, "sandbox_root": "/tmp/cb_pt"},
    )
    task = TaskSpec(
        task_id="ardia_01_booking_wizard",
        suite="l1a_ardia_anchor",
        wave="wave_a",
        track="general_web",
        split="dev",
        grading_mode="deterministic",
        target_app="ardia_anchor",
        prompt="Complete booking wizard",
        check_spec={"type": "control_api", "app": "ardia_anchor", "scenario": "ardia_01_booking_wizard"},
    )
    run_rec = run_contender_task(
        task=task,
        contender_id="cra_cli_std",
        batch_id="b_proxy",
        run_id="r_proxy_01",
        config=cfg,
        control_check_url="http://127.0.0.1:49999/api/check",
        enable_judge=False,
        repo_root=REPO_ROOT,
        results_dir=tmp_path / "runs",
    )
    assert run_rec.status == "completed", f"unexpected status={run_rec.status}, infra_error={run_rec.infra_error}"
    assert run_rec.pass_raw is True
    assert run_rec.pass_clean is True
    assert run_rec.tz_applied is True
    assert observed_pi_files["tz"] == "UTC"

    # Real API key & real upstream LLM URL MUST NEVER enter <run_root>/pi_cfg/*
    assert s["api_key"] not in observed_pi_files["auth.json"]
    assert s["api_key"] not in observed_pi_files["models.json"]
    assert s["llm_url"] not in observed_pi_files["models.json"]
    models_cfg = json.loads(observed_pi_files["models.json"])
    proxied_url = models_cfg["providers"]["openai-compat"]["baseUrl"]
    assert proxied_url.startswith("http://127.0.0.1:") and proxied_url.endswith("/v1")
    auth_cfg = json.loads(observed_pi_files["auth.json"])
    assert len(auth_cfg["openai-compat"]["key"]) >= 20

    # Grading trace persisted atomically with final_text, state_snapshot, check_details, audit_findings, judge_trace
    gt_path = tmp_path / "runs" / "b_proxy" / "r_proxy_01" / "grading_trace.json.gz"
    assert gt_path.is_file()
    gt_data = json.loads(gzip.open(gt_path, "rt", encoding="utf-8").read())
    assert gt_data["final_text"] == "done"
    assert "state_snapshot" in gt_data
    assert "check_details" in gt_data
    assert "audit_findings" in gt_data
    assert "judge_trace" in gt_data

    # 2. Fail-Closed regrade: Judge exception & Judge FAIL MUST revoke pass_clean -> False
    batch_fc = tmp_path / "runs" / "b_fc"
    rid_fc = "ardia_01_booking_wizard-cra_cli_std-fc01"
    (batch_fc / rid_fc).mkdir(parents=True)
    san = RuntimeSanitizer(probe_runtime_os=False)
    write_raw_llm_io_gz(
        batch_fc / rid_fc / "raw_llm_io.jsonl.gz",
        [
            {"type": "run_meta", "run_id": rid_fc, "task_id": "ardia_01_booking_wizard", "contender": "cra_cli_std"},
            {"type": "llm_response", "turn": 1, "text": "Booked successfully"},
        ],
        sanitizer=san,
    )
    write_grading_trace_gz(
        batch_fc / rid_fc / "grading_trace.json.gz",
        build_grading_trace(
            run_id=rid_fc,
            batch_id="b_fc",
            task_id="ardia_01_booking_wizard",
            contender="cra_cli_std",
            model_display_name="example-model",
            pass_raw=True,
            pass_clean=True,
            status="completed",
            verification_status="PASS",
            check_details=[],
            final_state_summary={"control_body": {"ok": True, "pass_raw": True}},
            audit_result=None,
            judge_enabled=True,
            sanitizer=san,
        ),
        sanitizer=san,
    )
    fc_rec = run_rec.model_dump(mode="json")
    fc_rec["run_id"] = rid_fc
    fc_rec["batch_id"] = "b_fc"
    fc_rec["raw_llm_io_path"] = f"b_fc/{rid_fc}/raw_llm_io.jsonl.gz"
    fc_rec["grading_trace_path"] = f"b_fc/{rid_fc}/grading_trace.json.gz"
    (batch_fc / "runs_verified.jsonl").write_text(json.dumps(fc_rec) + "\n", encoding="utf-8")

    jcfg = JudgeConfig(
        tier1=JudgeEndpointConfig(
            base_url=s["judge_url"],
            api_key=s["api_key"],
            model="claude-haiku-judge",
            max_retries=0,
            reasoning_effort=None,
        ),
        judge_mode="full",
    )

    def _raising_judge(*_a: Any) -> dict[str, Any]:
        raise RuntimeError("simulated upstream 503 outage")

    fc_out = tmp_path / "runs" / "b_fc_err_out"
    fc_res = regrade_batch(
        batch_fc,
        out_dir=fc_out,
        rerun_judge=True,
        judge_config=jcfg,
        judge_http_post=_raising_judge,
        repo_root=REPO_ROOT,
        sanitizer=san,
    )
    assert fc_res["pass_clean_before"] == 1
    assert fc_res["pass_clean_after"] == 0
    fc_row = json.loads((fc_out / "runs_verified.jsonl").read_text(encoding="utf-8").strip())
    assert fc_row["pass_clean"] is False
    assert fc_row["judge_verdict"] == "JUDGE_ERROR"


def test_build_raw_llm_io_aligns_turn_race_without_spurious_reconstructed_requests(tmp_path: Path) -> None:
    """Regression test for live E2E turn-increment race in extensions/pi-mcp-single.ts.

    When pi fires before_provider_request for turn N+1 slightly before turn_start increments
    currentTurn, two consecutive real requests get tagged with turn=N. build_raw_llm_io_records
    must align captured requests FIFO 1-to-1 with responses (normalizing turn) instead of dumping
    both onto turn N and fabricating a reconstructed=True record for turn N+1.
    """
    san = RuntimeSanitizer(probe_runtime_os=False)
    ext_io = tmp_path / "pi_raw_io.jsonl"
    ext_io.write_text(
        "\n".join(
            [
                json.dumps({"type": "agent_init", "system_prompt": "sys", "tools": [{"name": "bash"}]}),
                json.dumps({"type": "provider_request", "turn": 1, "ts_s": 0.2, "messages": [{"role": "user", "content": "t1"}]}),
                json.dumps({"type": "provider_request", "turn": 2, "ts_s": 1.342, "messages": [{"role": "user", "content": "t2"}]}),
                # Turn 3 request arrived at 2.695s right after Turn 2 response (2.682s) before turn_start incremented currentTurn
                json.dumps({"type": "provider_request", "turn": 2, "ts_s": 2.695, "messages": [{"role": "user", "content": "t3"}]}),
                json.dumps({"type": "provider_request", "turn": 4, "ts_s": 4.01, "messages": [{"role": "user", "content": "t4"}]}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    ndjson_lines = [
        json.dumps({"type": "turn_start", "timestamp_ms": 100}),
        json.dumps({"type": "message_end", "timestamp_ms": 1200, "message": {"role": "assistant", "content": [{"type": "text", "text": "r1"}]}}),
        json.dumps({"type": "turn_start", "timestamp_ms": 1300}),
        json.dumps({"type": "message_end", "timestamp_ms": 2682, "message": {"role": "assistant", "content": [{"type": "text", "text": "r2"}]}}),
        json.dumps({"type": "turn_start", "timestamp_ms": 2700}),
        json.dumps({"type": "message_end", "timestamp_ms": 3894, "message": {"role": "assistant", "content": [{"type": "text", "text": "r3"}]}}),
        json.dumps({"type": "turn_start", "timestamp_ms": 4000}),
        json.dumps({"type": "message_end", "timestamp_ms": 5100, "message": {"role": "assistant", "content": [{"type": "text", "text": "r4"}]}}),
    ]
    timestamps = [0.1, 1.2, 1.3, 2.682, 2.7, 3.8946, 4.0, 5.1]
    parsed = parse_pi_json_stream("\n".join(ndjson_lines), line_timestamps=timestamps)

    records = build_raw_llm_io_records(
        run_id="l2c_01-cra_mcp_std-654c",
        batch_id="b_race",
        task_id="l2c_01_off_by_one_pagination",
        contender="cra_mcp_std",
        model_display_name="example-model",
        harness_mode="native-parity",
        initial_prompt="diagnose bug",
        system_prompt="sys",
        parsed=parsed,
        ext_raw_io_path=ext_io,
        sanitizer=san,
    )

    llm_reqs = [r for r in records if r["type"] == "llm_request"]
    assert len(llm_reqs) == 4
    assert [r["turn"] for r in llm_reqs] == [1, 2, 3, 4]
    assert [r["messages"][0]["content"] for r in llm_reqs] == ["t1", "t2", "t3", "t4"]
    assert all(not (r.get("params") or {}).get("reconstructed") for r in llm_reqs)

    # Confirm strict publish_run accepts this clean trace without raising ArchiveIntegrityError
    batch_dir = tmp_path / "runs" / "b_race"
    rid = "l2c_01-cra_mcp_std-654c"
    (batch_dir / rid).mkdir(parents=True)
    write_raw_llm_io_gz(batch_dir / rid / "raw_llm_io.jsonl.gz", records, sanitizer=san)
    write_grading_trace_gz(
        batch_dir / rid / "grading_trace.json.gz",
        {"schema_version": "grading-trace-v1.0", "run_id": rid, "track_a": {"pass_raw": True, "pass_clean": True}},
        sanitizer=san,
    )
    (batch_dir / "runs_verified.jsonl").write_text(
        json.dumps(
            {
                "run_id": rid,
                "batch_id": "b_race",
                "task_id": "l2c_01_off_by_one_pagination",
                "contender": "cra_mcp_std",
                "contender_tier": "os_core_5",
                "seat_type": "main",
                "harness_mode": "native-parity",
                "image_channel": "mcp_inline",
                "track": "devtools_debug",
                "wave": "wave_a",
                "grading_mode": "hybrid",
                "model_display_name": "example-model",
                "agent_wall_s": 5.1,
                "total_s": 5.5,
                "timeout_s": 180,
                "turns": 4,
                "tool_calls": 0,
                "tool_errors": 0,
                "effective_tokens": 500.0,
                "token_budget": 120000,
                "status": "completed",
                "pass_raw": True,
                "pass_clean": True,
                "timed_out": False,
                "infra_error": None,
                "anti_cheat_tier": "green",
                "violation_codes": [],
                "judge_tier": "t1_fast",
                "judge_verdict": "PASS",
                "raw_llm_io_path": f"b_race/{rid}/raw_llm_io.jsonl.gz",
                "grading_trace_path": f"b_race/{rid}/grading_trace.json.gz",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    pub = publish_run(
        batch_dir,
        tmp_path / "results",
        "b_race_pub",
        repo_root=REPO_ROOT,
        sanitizer=san,
        no_runtime_probe=True,
    )
    assert pub["published"] is True
    assert pub["sanitize_finding_count"] == 0

    # Also verify genuinely missing provider_request still falls back to reconstructed=True
    ext_missing = tmp_path / "pi_raw_io_missing.jsonl"
    ext_missing.write_text(
        json.dumps({"type": "provider_request", "turn": 1, "ts_s": 0.2, "messages": [{"role": "user", "content": "t1"}]}) + "\n",
        encoding="utf-8",
    )
    missing_recs = build_raw_llm_io_records(
        run_id="r_miss",
        batch_id="b_race",
        task_id="t1",
        contender="cra_mcp_std",
        model_display_name="example-model",
        harness_mode="native-parity",
        initial_prompt="diagnose bug",
        system_prompt="sys",
        parsed=parsed,
        ext_raw_io_path=ext_missing,
        sanitizer=san,
    )
    miss_reqs = [r for r in missing_recs if r["type"] == "llm_request"]
    assert len(miss_reqs) == 4
    assert not (miss_reqs[0].get("params") or {}).get("reconstructed")
    assert all((r.get("params") or {}).get("reconstructed") is True for r in miss_reqs[1:])


def test_r2_p0_b_c_d_e_and_p1_h_i_runtime_contracts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify R2 runtime/grading fixes: P0-B (stopReason + control validation), P0-C (fail-closed
    unconfigured judge + hybrid echo/browser gate), P0-D (pure-JSON app_state offline regrade),
    P0-E (batch_meta resume guard + skipped retry), P1-H (fingerprints), and P1-I (parity overlap).
    """
    import http.server
    import threading
    from functools import partial
    from cra_bench.harness import pi_driver as pi_mod
    from cra_bench.harness.contenders import CONTENDER_SPECS, ContenderLaunchPlan
    from cra_bench.harness.pi_driver import _QuietStaticHandler, direct_post_read
    from cra_bench.scoring.grader import grade_task
    from cra_bench.scoring.verifier import OutcomeStatus
    from targets.ardia_anchor.app import ArdiaAnchorApp
    from targets.vault_flow.app import VaultFlowApp

    san = RuntimeSanitizer(probe_runtime_os=False)

    # --- 1. P0-B: stopReason in ('error', 'aborted') with exit code 0 -> infra_error (retriable!) ---
    err_ndjson = "\n".join(
        [
            json.dumps({"type": "session", "version": 1}),
            json.dumps({"type": "turn_start"}),
            json.dumps(
                {
                    "type": "message_end",
                    "message": {
                        "role": "assistant",
                        "content": [],
                        "stopReason": "error",
                        "errorMessage": "429 upstream rate limit exceeded",
                    },
                }
            ),
        ]
    )
    parsed_err = parse_pi_json_stream(err_ndjson)
    assert parsed_err.last_stop_reason == "error"
    assert "429" in (parsed_err.last_error_message or "")

    # Run through run_contender_task with exit code 0 + stopReason='error' AND verify P1-H fingerprints
    class _FakeProc:
        def __init__(self, stdout_text: str, returncode: int = 0) -> None:
            self.pid = 99991
            self.returncode = returncode
            self.stdout = stdout_text.splitlines(keepends=True)
            self.stderr = io.StringIO("")

        def wait(self, timeout: float | None = None) -> int:
            return self.returncode

    import io
    real_direct_post_read = direct_post_read
    fake_plan = ContenderLaunchPlan(
        spec=CONTENDER_SPECS["cra_cli_std"],
        harness_mode="native-parity",
        available=True,
        pi_env={"TZ": "UTC", "PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        system_prompt="test prompt",
        app_git_sha="test-sha-1",
        binary_sha256="deadbeef1234",
        chromium_version="130.0.0.0",
        tz_applied=True,
    )
    monkeypatch.setattr(pi_mod, "build_contender_launch_plan", lambda *a, **kw: fake_plan)
    monkeypatch.setattr(pi_mod, "resolve_pi_binary", lambda *_a, **_kw: Path("/bin/echo"))
    monkeypatch.setattr(pi_mod.ProcessRegistry, "register", lambda self, pid, **kw: (pid, 0.0))
    monkeypatch.setattr(pi_mod.ProcessRegistry, "unregister", lambda self, pid: None)
    monkeypatch.setattr(
        pi_mod,
        "direct_post_read",
        lambda **_kw: ({"control_status": 200, "control_body": {"ok": True, "pass_raw": True}}, 0.01),
    )
    monkeypatch.setattr(pi_mod.subprocess, "Popen", lambda *a, **kw: _FakeProc(err_ndjson + "\n", returncode=0))

    runtime_host = "127.0.0.1"
    runtime_key = "test" + "-tok-" + "0001"
    cfg_err = BenchConfig(
        llm=LLMConfig(
            provider_id="openai-compat",
            base_url=f"http://{runtime_host}:19999/v1",
            api_key=runtime_key,
            model_id="example-model",
            model_display_name="example-model",
        ),
        judge=BenchJudgeConfig(enabled=False),
        runtime={"use_seatbelt": False, "allow_unsandboxed": True, "sandbox_root": "/tmp/cb_r2"},
    )
    det_task = TaskSpec(
        task_id="ardia_01_booking_wizard",
        suite="l1a_ardia_anchor",
        wave="wave_a",
        track="general_web",
        split="dev",
        grading_mode="deterministic",
        target_app="ardia_anchor",
        prompt="Complete booking wizard",
        check_spec={"type": "control_api", "app": "ardia_anchor", "scenario": "ardia_01_booking_wizard"},
    )
    rec_err = run_contender_task(
        task=det_task,
        contender_id="cra_cli_std",
        batch_id="b_stop",
        run_id="r_stop_01",
        config=cfg_err,
        control_check_url=f"http://{runtime_host}:19998/api/check",
        enable_judge=False,
        repo_root=REPO_ROOT,
        results_dir=tmp_path / "runs",
    )
    assert rec_err.status == "infra_error"
    assert rec_err.pass_raw is False
    assert rec_err.pass_clean is False
    assert "llm_stop_reason:error" in (rec_err.infra_error or "")
    # P1-H: Fingerprints persisted on RunRecord
    rec_err_dump = rec_err.model_dump(mode="json")
    assert rec_err_dump["sandbox_mode"] == "unsandboxed"
    assert rec_err_dump["binary_sha256"] == "deadbeef1234"
    assert rec_err_dump["chromium_version"] == "130.0.0.0"
    assert rec_err_dump["tz_applied"] is True
    assert rec_err_dump["judge_alert_severity"] == "none"

    # --- 2. P0-B: direct_post_read validates HTTP 200 & JSON dict ---
    class _BadCtrlHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/http500":
                body = b'{"ok": false}'
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
            elif self.path == "/badjson":
                body = b"not valid json"
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
            else:
                body = b"[1, 2, 3]"
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: Any) -> None:
            pass

    bad_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _BadCtrlHandler)
    bad_port = bad_srv.server_address[1]
    threading.Thread(target=bad_srv.serve_forever, daemon=True).start()
    try:
        p500, _ = real_direct_post_read(control_url=f"http://127.0.0.1:{bad_port}/http500")
        assert "control_http_status_500" in p500.get("control_error", "")
        pbad, _ = real_direct_post_read(control_url=f"http://127.0.0.1:{bad_port}/badjson")
        assert "control_invalid_json" in pbad.get("control_error", "")
        plist, _ = real_direct_post_read(control_url=f"http://127.0.0.1:{bad_port}/list")
        assert "control_non_dict_json" in plist.get("control_error", "")
        vr = grade_task(det_task.model_dump(mode="json"), state_snapshot=p500)
        assert vr.status == OutcomeStatus.INFRA_ERROR
    finally:
        bad_srv.shutdown()
        bad_srv.server_close()

    # --- 3. P0-C: Unconfigured Judge fail-closed + Hybrid echo/browser checks + static handler ---
    ok_hybrid_ndjson = "\n".join(
        [
            json.dumps({"type": "turn_start"}),
            json.dumps({"type": "tool_execution_start", "toolCallId": "tc1", "toolName": "page_open", "args": {"url": "http://127.0.0.1:8080/index.html"}}),
            json.dumps({"type": "tool_execution_end", "toolCallId": "tc1", "toolName": "page_open", "isError": False, "result": {"content": [{"type": "text", "text": "ok"}]}}),
            json.dumps(
                {
                    "type": "message_end",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {
                                "type": "text",
                                "text": "In app.js, slicePage has an off-by-one pagination start offset that skips Item-11 on page 2.",
                            }
                        ],
                        "stopReason": "stop",
                        "usage": {"input": 200, "output": 50},
                    },
                }
            ),
        ]
    )
    monkeypatch.setattr(pi_mod.subprocess, "Popen", lambda *a, **kw: _FakeProc(ok_hybrid_ndjson + "\n", returncode=0))
    cfg_unconf_judge = BenchConfig(
        llm=LLMConfig(
            provider_id="openai-compat",
            base_url=f"http://{runtime_host}:19999/v1",
            api_key=runtime_key,
            model_id="example-model",
            model_display_name="example-model",
        ),
        judge=BenchJudgeConfig(enabled=True, tier1_base_url="", tier1_api_key="", tier1_model_id=""),
        runtime={"use_seatbelt": False, "allow_unsandboxed": True, "sandbox_root": "/tmp/cb_r2"},
    )
    hybrid_task = TaskSpec(
        task_id="l2c_01_off_by_one_pagination",
        suite="l2c_hybrid_dev",
        wave="wave_a",
        track="devtools_debug",
        split="dev",
        grading_mode="hybrid",
        target_app="hybrid_dev",
        prompt="Diagnose pagination bug",
        check_spec={"type": "hybrid_bug_diagnosis", "fixture_id": "l2c_01_off_by_one_pagination"},
    )
    rec_unconf = run_contender_task(
        task=hybrid_task,
        contender_id="cra_cli_std",
        batch_id="b_unconf",
        run_id="r_unconf_01",
        config=cfg_unconf_judge,
        enable_judge=True,
        repo_root=REPO_ROOT,
        results_dir=tmp_path / "runs",
    )
    assert rec_unconf.pass_raw is True
    assert rec_unconf.pass_clean is False
    assert rec_unconf.judge_verdict == "JUDGE_ERROR"
    assert rec_unconf.model_dump(mode="json")["judge_error"] == "judge_unconfigured"

    # Hybrid false-pass echo counterexample ("app.js slicePage") MUST fail keyword check
    ok_browser_ev = [{"tool_name": "page_open", "ok": True, "args": {"url": "http://127.0.0.1:8080/index.html"}}]
    fail_browser_ev = [{"tool_name": "page_open", "ok": False, "error": "connection refused"}]
    echo_res = grade_task(
        hybrid_task.model_dump(mode="json"),
        final_text="app.js slicePage",
        trace_events=ok_browser_ev,
    )
    assert echo_res.passed is False
    echo_checks = {c["check"]: c for c in echo_res.check_details}
    assert echo_checks["hybrid_root_cause_keywords"]["ok"] is False

    # Failed browser tool call MUST NOT satisfy browser_interaction_evidence
    good_diag_text = "In app.js, slicePage computes the wrong start offset on page 2, skipping record 11."
    failed_browser_res = grade_task(
        hybrid_task.model_dump(mode="json"),
        final_text=good_diag_text,
        trace_events=fail_browser_ev,
    )
    assert failed_browser_res.passed is False
    assert {c["check"]: c for c in failed_browser_res.check_details}["browser_interaction_evidence"]["ok"] is False

    valid_hybrid_res = grade_task(
        hybrid_task.model_dump(mode="json"),
        final_text=good_diag_text,
        trace_events=ok_browser_ev,
    )
    assert valid_hybrid_res.passed is True

    # _QuietStaticHandler increments page_load_counter ONLY on HTTP 200 HTML GET
    static_dir = tmp_path / "static_proj"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<html><body>ok</body></html>", encoding="utf-8")
    (static_dir / "app.js").write_text("console.log(1);", encoding="utf-8")
    counter = [0]
    static_srv = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0),
        partial(_QuietStaticHandler, directory=str(static_dir)),
    )
    static_srv.page_load_counter = counter  # type: ignore[attr-defined]
    s_port = static_srv.server_address[1]
    threading.Thread(target=static_srv.serve_forever, daemon=True).start()
    try:
        import httpx

        with httpx.Client() as cli:
            assert cli.get(f"http://127.0.0.1:{s_port}/missing.html").status_code == 404
            assert counter[0] == 0
            assert cli.get(f"http://127.0.0.1:{s_port}/app.js").status_code == 200
            assert counter[0] == 0
            assert cli.get(f"http://127.0.0.1:{s_port}/index.html").status_code == 200
            assert counter[0] == 1
    finally:
        static_srv.shutdown()
        static_srv.server_close()

    # --- 4. P0-D: Pure-JSON app_state export + real offline regrade flipping verdict on state change ---
    vf = VaultFlowApp()
    vf.reset(vf.scenarios[0], "dev-v1")
    vf_chk = vf.check()
    assert isinstance(vf_chk.get("app_state"), dict)
    # Must serialize cleanly to JSON with static bytes fields stripped
    json.dumps(vf_chk["app_state"])
    assert "csv_bytes" not in vf_chk["app_state"] and "pdf_bytes" not in vf_chk["app_state"]

    # Build a real persisted control_api run whose control_body claims ok=True, but whose persisted
    # app_state is the unsolved initial state -> offline regrade MUST flip pass_clean True -> False!
    ardia = ArdiaAnchorApp()
    ardia.reset("ardia_01_booking_wizard", "dev-v1")
    unsolved_state = ardia.check()["app_state"]

    p0d_batch = tmp_path / "runs" / "p0d_batch"
    rid_p0d = "ardia_01_booking_wizard-cra_mcp_std-d01"
    (p0d_batch / rid_p0d).mkdir(parents=True)
    write_raw_llm_io_gz(
        p0d_batch / rid_p0d / "raw_llm_io.jsonl.gz",
        [
            {"type": "run_meta", "run_id": rid_p0d, "task_id": "ardia_01_booking_wizard", "contender": "cra_mcp_std"},
            {"type": "llm_response", "turn": 1, "text": "Done"},
        ],
        sanitizer=san,
    )
    write_grading_trace_gz(
        p0d_batch / rid_p0d / "grading_trace.json.gz",
        build_grading_trace(
            run_id=rid_p0d,
            batch_id="p0d_batch",
            task_id="ardia_01_booking_wizard",
            contender="cra_mcp_std",
            model_display_name="example-model",
            pass_raw=True,
            pass_clean=True,
            status="completed",
            verification_status="PASS",
            check_details=[],
            final_state_summary={
                "control_body": {"ok": True, "pass_raw": True, "seed": "dev-v1"},
                "app_state": unsolved_state,
            },
            state_snapshot={
                "control_body": {"ok": True, "pass_raw": True, "seed": "dev-v1"},
                "app_state": unsolved_state,
            },
            audit_result=ThreeColorAuditor().audit([]),
            judge_enabled=False,
            sanitizer=san,
        ),
        sanitizer=san,
    )
    p0d_rec = {
        "run_id": rid_p0d,
        "batch_id": "p0d_batch",
        "task_id": "ardia_01_booking_wizard",
        "contender": "cra_mcp_std",
        "contender_tier": "os_core_5",
        "seat_type": "main",
        "harness_mode": "native-parity",
        "image_channel": "mcp_inline",
        "track": "general_web",
        "wave": "wave_a",
        "grading_mode": "deterministic",
        "model_display_name": "example-model",
        "agent_wall_s": 5.0,
        "total_s": 6.0,
        "timeout_s": 180,
        "turns": 1,
        "tool_calls": 0,
        "tool_errors": 0,
        "effective_tokens": 500.0,
        "token_budget": 120000,
        "status": "completed",
        "pass_raw": True,
        "pass_clean": True,
        "timed_out": False,
        "infra_error": None,
        "anti_cheat_tier": "green",
        "violation_codes": [],
        "judge_tier": "none",
        "judge_verdict": None,
        "raw_llm_io_path": f"p0d_batch/{rid_p0d}/raw_llm_io.jsonl.gz",
        "grading_trace_path": f"p0d_batch/{rid_p0d}/grading_trace.json.gz",
    }
    (p0d_batch / "runs_verified.jsonl").write_text(json.dumps(p0d_rec) + "\n", encoding="utf-8")

    p0d_res = regrade_batch(p0d_batch, out_dir=tmp_path / "runs" / "p0d_regraded", repo_root=REPO_ROOT, sanitizer=san)
    assert p0d_res["pass_clean_before"] == 1
    assert p0d_res["pass_clean_after"] == 0
    assert p0d_res["changed_count"] == 1

    # Also verify Boss multi-app apps_state offline re-evaluation flips pass_raw/pass_clean
    _locked_raw = json.loads((REPO_ROOT / "suites" / "tasks_locked.json").read_text(encoding="utf-8"))
    _locked_items = _locked_raw if isinstance(_locked_raw, list) else _locked_raw["tasks"]
    boss_task = next(
        t for t in _locked_items
        if isinstance(t, dict) and t.get("task_id") == "boss_01_cross_app_reconcile"
    )
    from targets.launcher import APP_REGISTRY as _APP_REG

    boss_apps_state: dict[str, Any] = {}
    for aname in boss_task["check_spec"]["apps"]:
        inst = _APP_REG[aname]()
        inst.reset("boss_01_cross_app_reconcile", "dev-v1")
        boss_apps_state[aname] = inst.check()["app_state"]
    boss_vr = grade_task(
        boss_task,
        state_snapshot={
            "control_body": {"ok": True, "pass_raw": True, "seed": "dev-v1"},
            "apps_state": boss_apps_state,
        },
    )
    assert boss_vr.passed is False
    assert any(c["check"].startswith("boss_app:") and not c["ok"] for c in boss_vr.check_details)

    # Also verify CRA_BENCH_JUDGE_MODE=full + unconfigured Judge fails closed in regrade_batch
    monkeypatch.setenv("CRA_BENCH_JUDGE_MODE", "full")
    monkeypatch.delenv("JUDGE_T1_BASE_URL", raising=False)
    monkeypatch.delenv("JUDGE_T1_API_KEY", raising=False)
    monkeypatch.delenv("JUDGE_T1_MODEL_ID", raising=False)
    unconf_regrade = regrade_batch(
        p0d_batch,
        out_dir=tmp_path / "runs" / "p0d_regraded_unconf",
        rerun_judge=True,
        config=cfg_unconf_judge,
        repo_root=REPO_ROOT,
        sanitizer=san,
    )
    unconf_line = json.loads((Path(unconf_regrade["out_dir"]) / "runs_verified.jsonl").read_text(encoding="utf-8").strip())
    assert unconf_line["pass_clean"] is False
    assert unconf_line["judge_verdict"] == "JUDGE_ERROR"
    assert unconf_line["judge_error"] == "judge_unconfigured"
    monkeypatch.delenv("CRA_BENCH_JUDGE_MODE", raising=False)

    # --- 5. P0-E & P1-I: batch_meta compatibility guard + skipped retry + parity overlap gate ---
    pool_tasks = [
        TaskSpec(
            task_id=f"pe_{i}",
            suite="l1a_ardia_anchor",
            wave="wave_a",
            track="general_web",
            split="dev",
            grading_mode="deterministic",
            target_app="ardia_anchor",
            prompt=f"task {i}",
        )
        for i in range(1, 4)
    ]
    pe_jsonl = tmp_path / "pe_batch" / "runs_verified.jsonl"

    def _pe_exec_pass1(cell: ScheduledCell) -> RunRecord:
        if cell.task.task_id == "pe_2":
            st = "skipped"
        elif cell.task.task_id == "pe_3":
            st = "infra_error"
        else:
            st = "completed"
        return RunRecord(
            run_id=f"{cell.task.task_id}-{cell.contender}-1",
            batch_id="pe_batch",
            task_id=cell.task.task_id,
            contender=cell.contender,
            contender_tier="os_core_5",
            seat_type="main",
            harness_mode="native-parity",
            track="general_web",
            wave="wave_a",
            grading_mode="deterministic",
            model_display_name="model-alpha",
            agent_wall_s=4.0,
            turns=2,
            tool_calls=2,
            tool_errors=0,
            status=st,  # type: ignore[arg-type]
            skip_reason="missing binary" if st == "skipped" else None,
            infra_error="429" if st == "infra_error" else None,
            pass_raw=(st == "completed"),
            pass_clean=(st == "completed"),
        )

    runner = ParallelPoolRunner(max_workers_by_wave={"wave_a": 2}, backpressure_enabled=False)
    runner.run_all(
        pool_tasks,
        ["cra_mcp_std"],
        _pe_exec_pass1,
        output_path=pe_jsonl,
        resume=False,
        batch_id="pe_batch",
        batch_meta={"model_display_name": "model-alpha", "harness_mode": "native-parity", "profile": "release"},
    )
    meta_file = tmp_path / "pe_batch" / "batch_meta.json"
    assert meta_file.is_file()
    meta_obj = json.loads(meta_file.read_text(encoding="utf-8"))
    assert meta_obj["model_display_name"] == "model-alpha"
    assert meta_obj["profile"] == "release"
    assert len(meta_obj["tasks_sha256"]) == 64

    # Mismatched model / profile / tasks on --resume MUST fail loudly with ValueError
    with pytest.raises(ValueError, match="model_display_name"):
        runner.run_all(
            pool_tasks,
            ["cra_mcp_std"],
            _pe_exec_pass1,
            output_path=pe_jsonl,
            resume=True,
            batch_id="pe_batch",
            batch_meta={"model_display_name": "model-beta", "harness_mode": "native-parity", "profile": "release"},
        )
    with pytest.raises(ValueError, match="tasks_sha256"):
        runner.run_all(
            pool_tasks[:2],
            ["cra_mcp_std"],
            _pe_exec_pass1,
            output_path=pe_jsonl,
            resume=True,
            batch_id="pe_batch",
            batch_meta={"model_display_name": "model-alpha", "harness_mode": "native-parity", "profile": "release"},
        )

    # Matching --resume MUST retry BOTH skipped (pe_2) AND infra_error (pe_3)
    retried_pe: list[str] = []

    def _pe_exec_pass2(cell: ScheduledCell) -> RunRecord:
        retried_pe.append(cell.task.task_id)
        return RunRecord(
            run_id=f"{cell.task.task_id}-{cell.contender}-2",
            batch_id="pe_batch",
            task_id=cell.task.task_id,
            contender=cell.contender,
            contender_tier="os_core_5",
            seat_type="main",
            harness_mode="native-parity",
            track="general_web",
            wave="wave_a",
            grading_mode="deterministic",
            model_display_name="model-alpha",
            agent_wall_s=4.0,
            turns=2,
            tool_calls=2,
            tool_errors=0,
            status="completed",
            pass_raw=True,
            pass_clean=True,
        )

    resumed_recs = runner.run_all(
        pool_tasks,
        ["cra_mcp_std"],
        _pe_exec_pass2,
        output_path=pe_jsonl,
        resume=True,
        batch_id="pe_batch",
        batch_meta={"model_display_name": "model-alpha", "harness_mode": "native-parity", "profile": "release"},
    )
    assert sorted(retried_pe) == ["pe_2", "pe_3"]
    assert len(resumed_recs) == 3
    assert all(r.status == "completed" and r.pass_clean for r in resumed_recs)

    # P1-I: Parity gate rejects 1-task overlap and low overlap ratio
    single_gate = evaluate_parity_gate(resumed_recs[:1], resumed_recs[:1])
    assert single_gate.passed is False
    assert any("below minimum" in r for r in single_gate.reasons)

    low_overlap_conc = [
        resumed_recs[0],
        resumed_recs[1].model_copy(update={"task_id": "other_2"}),
        resumed_recs[2].model_copy(update={"task_id": "other_3"}),
    ]
    low_gate = evaluate_parity_gate(resumed_recs, low_overlap_conc)
    assert low_gate.passed is False
    assert any("ratio" in r or "below minimum" in r for r in low_gate.reasons)
    assert evaluate_parity_gate(resumed_recs, resumed_recs).passed is True



@pytest.mark.parametrize("wrapper", ["{}", "```json\n{}\n```", "The vote is:\n{}\nEnd of vote"])
def test_judge_object_keeps_markdown_inside_evidence_quotes(wrapper: str) -> None:
    from cra_bench.scoring.llm_judge import _parse_judge_json

    verdict = {"verdict": "PASS", "evidence_quotes": ["Saw the defect:\n```js\nreturn values.sort();\n```"]}
    assert _parse_judge_json(wrapper.format(json.dumps(verdict))) == verdict


def test_judge_unparseable_response_still_disputes() -> None:
    from cra_bench.scoring.llm_judge import _parse_judge_json

    result = _parse_judge_json("```json\nnot a JSON object\n```")
    assert result["verdict"] == "DISPUTED"
    assert result["evidence_quotes"] == ["not a JSON object"]


@pytest.mark.parametrize(
    ("tool", "args", "output", "ok", "browser", "explanation", "passed"),
    [
        ("read", {"path": "project/app.js"}, "function computeGrossCents(price, qty, taxRate) {", True, True, "Math.floor truncates instead of rounding the total.", True),
        ("bash", {"command": "cat project/app.js"}, "function computeGrossCents(price, qty, taxRate) {", True, True, "Math.floor truncates instead of rounding the total.", True),
        ("bash", {"command": "cat project/index.html && cat project/app.js"}, "function computeGrossCents(price, qty, taxRate) {", True, True, "Math.floor truncates instead of rounding the total.", True),
        ("bash", {"command": """cd project && for f in *; do echo "=== $f ==="; cat "$f"; echo; done"""}, "=== app.js ===\nfunction computeGrossCents(price, qty, taxRate) {\n=== index.html ===\n", True, True, "Math.floor truncates instead of rounding the total.", True),
        ("page_evaluate", {"expression": "fetch('/app.js').then(response => response.text())"}, "function computeGrossCents(price, qty, taxRate) {", True, True, "Math.floor truncates instead of rounding the total.", True),
        ("read", {"path": "project/app.js"}, "return Math.floor(price * qty * (1 + taxRate) * 100) / 100;", True, True, "Use round instead of truncating: `return Math.floor(price * qty * (1 + taxRate) * 100) / 100;`", True),
        ("bash", {"command": "echo project/app.js"}, "computeGrossCents", True, True, "Math.floor truncates instead of rounding the total.", False),
        ("read", {"path": "project/notes.js"}, "function computeGrossCents(price, qty, taxRate) {", True, True, "Math.floor truncates instead of rounding the total.", False),
        ("read", {"path": "project/app.js"}, "function computeGrossCents(price, qty, taxRate) {", False, True, "Math.floor truncates instead of rounding the total.", False),
        ("read", {"path": "project/app.js"}, "function computeGrossCents(price, qty, taxRate) {", True, False, "Math.floor truncates instead of rounding the total.", False),
        ("read", {"path": "project/app.js"}, "function computeGrossCents(price, qty, taxRate) {", True, True, "The rounding is not what I expected.", False),
        ("read", {"path": "project/app.js"}, "function computeGrossCentsExtra() {", True, True, "Math.floor truncates instead of rounding the total.", False),
        ("read", {"path": "project/app.js"}, "", True, True, "Math.floor truncates instead of rounding the total.", False),
        ("read", {"path": "project/app.js"}, "function computeGrossCents(price, qty, taxRate) {", True, True, '{"bug_file":"notes.js","bug_symbol":"anotherFunction","explanation":"Math.floor truncates rather than rounding the total."}', False),
    ],
)
def test_hybrid_source_evidence_requires_a_read_browser_and_diagnosis(
    tool: str, args: dict[str, Any], output: str, ok: bool, browser: bool, explanation: str, passed: bool,
) -> None:
    from cra_bench.scoring.grader import grade_task

    trace = [{"tool_name": "page_navigate", "ok": True}] if browser else []
    trace.append({"tool_name": tool, "args": args, "output": output, "ok": ok})
    task = {"task_id": "l2c_04_tax_float_rounding", "check_spec": {"type": "hybrid_bug_diagnosis"}}
    result = grade_task(task, final_text=explanation, trace_events=trace)
    assert result.passed is passed, result.check_details


def test_offline_regrade_recovers_the_same_source_reads_as_live_grading(tmp_path: Path) -> None:
    from cra_bench.scoring.evidence import attach_raw_tool_outputs
    from cra_bench.scoring.grader import grade_task
    from cra_bench.scoring.regrade import _load_tool_calls_and_text

    calls = [
        {"tool_name": "page_navigate", "args": {"url": "https://example.test/index.html"}, "ok": True},
        {"tool_name": "bash", "args": {"command": "cat project/app.js"}, "ok": False},
        {"tool_name": "bash", "args": {"command": "cat project/app.js"}, "ok": True},
    ]
    text = "Math.floor truncates instead of rounding the total."
    raw = [
        {"type": "tool_call", "tool_call_id": str(i), "tool_name": c["tool_name"], "arguments": c["args"]}
        for i, c in enumerate(calls)
    ] + [
        {"type": "tool_result", "tool_call_id": "0", "is_error": False, "content": "Checkout page loaded"},
        {"type": "tool_result", "tool_call_id": "1", "is_error": True, "content": "read failed"},
        {"type": "tool_result", "tool_call_id": "2", "is_error": False,
         "content": [{"type": "text", "text": "function computeGrossCents(price, qty, taxRate) {"}]},
        {"type": "llm_response", "text": text},
    ]
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    with gzip.open(run_dir / "raw_llm_io.jsonl.gz", "wt") as handle:
        handle.writelines(json.dumps(row) + "\n" for row in raw)
    task = {"task_id": "l2c_04_tax_float_rounding", "check_spec": {"type": "hybrid_bug_diagnosis"}}
    live_calls = attach_raw_tool_outputs(calls, raw)
    assert "output" not in live_calls[1]
    live = grade_task(task, final_text=text, trace_events=live_calls)
    assert live.passed
    for has_trace in (False, True):
        if has_trace:
            (run_dir / "trace.jsonl").write_text("".join(json.dumps(row) + "\n" for row in calls), encoding="utf-8")
        offline_calls, offline_text = _load_tool_calls_and_text({"run_id": "run"}, tmp_path, None)
        offline = grade_task(task, final_text=offline_text, trace_events=offline_calls)
        assert offline.check_details == live.check_details
