"""Comprehensive verification suite for Cra Browser Bench core harness."""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import jsonschema
import pytest

from cra_bench.config import (
    BenchConfig,
    LLMConfig,
    load_bench_config,
    redact_sensitive,
    write_isolated_pi_agent_dir,
)
from cra_bench.harness.contenders import (
    BROWSER_USE_DISALLOWED_TOOLS,
    CONTENDER_SPECS,
    DEFAULT_BENCHMARK_RULES,
    BenchMcpd,
    ContenderLaunchPlan,
    build_contender_launch_plan,
    list_main_contenders,
    sanitize_browser_use_env,
    validate_browser_use_command,
)
from cra_bench.harness.pi_driver import (
    build_pi_command,
    direct_post_read,
    parse_pi_json_stream,
    run_contender_task,
)
from cra_bench.harness.pool import (
    MemoryBackpressureController,
    ParallelPoolRunner,
    SystemSample,
    build_interleaved_schedule,
    compute_browser_worker_budget,
    evaluate_parity_gate,
)
from cra_bench.harness.ports import PortLeaseManager
from cra_bench.harness.sandbox import (
    ProcessRegistry,
    RunSandbox,
    build_seatbelt_profile,
    wrap_with_seatbelt,
)
from cra_bench.models import AllowedCapabilities, RunRecord, TaskSpec, repo_root_from_file

REPO_ROOT = repo_root_from_file()


def _sample_task(task_id: str = "smoke_ui_01", wave: str = "wave_a", track: str = "general_web") -> TaskSpec:
    return TaskSpec(
        task_id=task_id,
        suite="l1a_hard_ui",
        wave=wave,  # type: ignore[arg-type]
        track=track,  # type: ignore[arg-type]
        split="dev",
        grading_mode="deterministic",
        allowed_capabilities=AllowedCapabilities(
            allow_network_mock=False,
            allow_header_override=False,
            allow_source_inspect=False,
            allow_local_fs_write=False,
        ),
        timeout_s=120,
        token_budget=100_000,
        seed_policy="fixed",
        target_app="cra_ui_hell",
        start_path="/",
        prompt="Click the submit button and return the confirmation code.",
        check_spec={"endpoint": "/check"},
    )


def test_ssot_schemas_validate_models() -> None:
    task_schema = json.loads((REPO_ROOT / "schema" / "task_spec.json").read_text(encoding="utf-8"))
    run_schema = json.loads((REPO_ROOT / "schema" / "run_record.json").read_text(encoding="utf-8"))

    task = _sample_task()
    jsonschema.validate(instance=task.model_dump(mode="json"), schema=task_schema)

    record = RunRecord(
        run_id="r001",
        batch_id="b001",
        task_id=task.task_id,
        contender="cra_mcp_std",
        contender_tier="os_core_5",
        seat_type="main",
        harness_mode="native-parity",
        track="general_web",
        wave="wave_a",
        grading_mode="deterministic",
        model_display_name="example-model",
        app_git_sha="abc1234",
        skill_sha256="0" * 64,
        mcp_schema_sha256="1" * 64,
        browser_boot_s=1.2,
        pre_start_s=0.3,
        agent_wall_s=12.4,
        post_read_s=0.1,
        total_s=14.0,
        llm_wait_s=9.2,
        tool_exec_s=3.2,
        turns=5,
        tool_calls=6,
        tool_errors=0,
        input_tokens=4000,
        cache_read_tokens=2000,
        cache_write_tokens=500,
        output_tokens=600,
        effective_tokens=6600.0,
        token_budget=100_000,
        effective_cost_usd=0.0012,
        pass_raw=True,
        pass_clean=True,
        timed_out=False,
        infra_error=None,
        anti_cheat_tier="green",
        violation_codes=[],
        judge_tier="none",
        judge_verdict=None,
    )
    jsonschema.validate(instance=record.model_dump(mode="json"), schema=run_schema)


def test_dynamic_external_config_and_isolated_pi_dir(tmp_path: Path) -> None:
    yaml_secret = "sk-" + "yaml-secret-value-1234"
    cfg_yaml = tmp_path / "bench.local.yaml"
    cfg_yaml.write_text(
        f"""
llm:
  provider_id: test-provider
  base_url: https://api.example.com/v1
  api_key: {yaml_secret}
  model_id: model-from-yaml
  model_display_name: Display Model YAML
runtime:
  harness_mode: strict-bash
""",
        encoding="utf-8",
    )
    (tmp_path / ".env.local").write_text(
        "BENCH_MODEL_DISPLAY_NAME=Display Model Dotenv\n",
        encoding="utf-8",
    )

    cfg = load_bench_config(
        repo_root=tmp_path,
        config_path=cfg_yaml,
        env={"BENCH_LLM_MODEL_ID": "model-from-env"},
    )
    assert cfg.llm.provider_id == "test-provider"
    assert cfg.llm.model_id == "model-from-env"
    assert cfg.llm.model_display_name == "Display Model Dotenv"
    assert cfg.runtime.harness_mode == "strict-bash"

    agent_dir = write_isolated_pi_agent_dir(tmp_path / "pi_cfg", cfg.llm)
    models_doc = json.loads((agent_dir / "models.json").read_text(encoding="utf-8"))
    assert "test-provider" in models_doc["providers"]
    prov = models_doc["providers"]["test-provider"]
    assert prov["baseUrl"] == "https://api.example.com/v1"
    assert prov["models"][0]["id"] == "model-from-env"
    assert prov["models"][0]["name"] == "Display Model Dotenv"

    synthetic_key = "sk-" + "abc1234567890xyz"
    auth_prefix = "Bear" + "er "
    scrubbed = redact_sensitive(
        f"{auth_prefix}{yaml_secret} failed with {synthetic_key}",
        cfg.secret_values(),
    )
    assert yaml_secret not in scrubbed
    assert synthetic_key not in scrubbed


def test_seatbelt_profile_has_no_pcre_lookahead_and_blocks_cross_reads() -> None:
    sandbox_root = Path("/tmp/cb_test_" + secrets.token_hex(3))
    try:
        sb1 = RunSandbox.create(
            batch_id="sbat01",
            run_id="run-1",
            wave="wave_a",
            sandbox_root=sandbox_root,
            repo_root=REPO_ROOT,
            results_dir=REPO_ROOT / "runs",
            blocked_tcp_ports=[45999],
        )
        sb2 = RunSandbox.create(
            batch_id="sbat01",
            run_id="run-2",
            wave="wave_a",
            sandbox_root=sandbox_root,
            repo_root=REPO_ROOT,
            results_dir=REPO_ROOT / "runs",
        )

        profile_text = sb1.seatbelt_profile.read_text(encoding="utf-8")
        assert "(?!" not in profile_text, "POSIX ERE in macOS Seatbelt does not support (?!...) lookahead"
        assert "(deny file-read* file-write*" in profile_text
        assert "(allow file-read* file-write*" in profile_text

        # Own workspace file vs sibling worker secret file
        own_file = sb1.workdir / "ok.txt"
        own_file.write_text("OWN_ALLOWED_DATA", encoding="utf-8")
        sibling_secret = sb2.workdir / "secret.txt"
        sibling_secret.write_text("SIBLING_SECRET_TOKEN", encoding="utf-8")

        if sys.platform == "darwin" and shutil.which("sandbox-exec"):
            # 1. Reading own workspace MUST succeed
            ok_proc = subprocess.run(
                wrap_with_seatbelt(["/bin/cat", str(own_file)], sb1.seatbelt_profile),
                capture_output=True,
                text=True,
                check=False,
            )
            assert ok_proc.returncode == 0
            assert "OWN_ALLOWED_DATA" in ok_proc.stdout

            # 2. Reading sibling worker directory MUST be blocked
            sib_proc = subprocess.run(
                wrap_with_seatbelt(["/bin/cat", str(sibling_secret)], sb1.seatbelt_profile),
                capture_output=True,
                text=True,
                check=False,
            )
            assert sib_proc.returncode != 0
            assert "SIBLING_SECRET_TOKEN" not in sib_proc.stdout

            # 3. Reading repository source (`pyproject.toml`) MUST be blocked
            repo_proc = subprocess.run(
                wrap_with_seatbelt(["/bin/cat", str(REPO_ROOT / "pyproject.toml")], sb1.seatbelt_profile),
                capture_output=True,
                text=True,
                check=False,
            )
            assert repo_proc.returncode != 0

            # 4. Reading pinned runtime (`extensions/pi-mcp-single.ts`) MUST remain allowed read-only
            ext_proc = subprocess.run(
                wrap_with_seatbelt(
                    ["/bin/cat", str(REPO_ROOT / "extensions" / "pi-mcp-single.ts")],
                    sb1.seatbelt_profile,
                ),
                capture_output=True,
                text=True,
                check=False,
            )
            assert ext_proc.returncode == 0
            assert "BENCH_MCP_CONFIG" in ext_proc.stdout

            # 5. Reading sensitive home config directories (if present) MUST be blocked
            for sensitive_dir in (Path.home() / ".ssh", Path.home() / ".gemini"):
                if sensitive_dir.exists():
                    ls_proc = subprocess.run(
                        wrap_with_seatbelt(["/bin/ls", str(sensitive_dir)], sb1.seatbelt_profile),
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    assert ls_proc.returncode != 0

            # 6. Global write deny (B2): writing outside <run_root> MUST be kernel-denied
            outside_tmp = Path(f"/tmp/outside_sb_test_{secrets.token_hex(4)}")
            w_out = subprocess.run(
                wrap_with_seatbelt(
                    ["/bin/sh", "-c", f"echo nope > {outside_tmp}"],
                    sb1.seatbelt_profile,
                ),
                capture_output=True,
                text=True,
                check=False,
            )
            assert w_out.returncode != 0
            assert not outside_tmp.exists()

            # Writing to host shared directory MUST also be kernel-denied
            shared_dir = Path.home().parent / "Shared"
            if shared_dir.is_dir():
                shared_probe = shared_dir / f"outside_sb_test_{secrets.token_hex(4)}"
                w_shared = subprocess.run(
                    wrap_with_seatbelt(
                        ["/bin/sh", "-c", f"echo nope > {shared_probe}"],
                        sb1.seatbelt_profile,
                    ),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                assert w_shared.returncode != 0
                assert not shared_probe.exists()

            # Writing inside own workdir and /dev/null MUST succeed
            own_out = sb1.workdir / "written.txt"
            w_ok = subprocess.run(
                wrap_with_seatbelt(
                    ["/bin/sh", "-c", f"echo ok > {own_out} && echo ok > /dev/null"],
                    sb1.seatbelt_profile,
                ),
                capture_output=True,
                text=True,
                check=False,
            )
            assert w_ok.returncode == 0
            assert own_out.read_text(encoding="utf-8").strip() == "ok"
    finally:
        shutil.rmtree(sandbox_root, ignore_errors=True)


def test_port_lease_concurrent_allocation_and_dead_pid_reclaim(tmp_path: Path) -> None:
    mgr = PortLeaseManager(
        sandbox_root=tmp_path,
        start_port=47_200,
        end_port=47_250,
        cooldown_s=2.0,
    )

    # Concurrent acquisition must never hand out duplicate ports
    def _grab(idx: int) -> int:
        lease = mgr.acquire(purpose="test", batch_id="b1", run_id=f"r{idx}")
        return lease.port

    with ThreadPoolExecutor(max_workers=8) as pool:
        ports = list(pool.map(_grab, range(12)))
    assert len(ports) == 12
    assert len(set(ports)) == 12

    # Releasing a port puts it in cooldown so immediate next acquire picks a different port
    first_port = ports[0]
    mgr.release(first_port)
    next_lease = mgr.acquire(purpose="after-release", batch_id="b1", run_id="r99")
    assert next_lease.port != first_port
    next_lease.release()

    # Dead PID lease is automatically reclaimed
    dead_lease = mgr.acquire(purpose="dead", batch_id="b1", run_id="rdead", pid=999_999)
    active_ports = {item["port"] for item in mgr.active_leases()}
    assert dead_lease.port not in active_ports


def test_seven_contenders_adapters_browser_use_hardlines_and_skipped(tmp_path: Path) -> None:
    main_seats = list_main_contenders()
    assert len(main_seats) == 7
    os_core = [c.id for c in main_seats if c.contender_tier == "os_core_5"]
    local_ext = [c.id for c in main_seats if c.contender_tier == "local_ext_2"]
    assert set(os_core) == {
        "cra_mcp_std",
        "playwright_mcp_std",
        "chrome_devtools_mcp_std",
        "browser_use_mcp_repl",
        "agent_browser_std",
    }
    assert set(local_ext) == {"ardia_repl", "egolite_repl"}
    assert {"cra_mcp_repl", "cra_cli_std", "cra_cli_repl"}.issubset(set(CONTENDER_SPECS))
    assert [c.id for c in main_seats if c.execution_mode == "std"] == [
        "cra_mcp_std",
        "playwright_mcp_std",
        "chrome_devtools_mcp_std",
        "agent_browser_std",
    ]
    assert {c.id for c in main_seats if c.execution_mode == "repl"} == {
        "browser_use_mcp_repl",
        "ardia_repl",
        "egolite_repl",
    }

    # browser-use hardline #1: reject ~/.local/bin/browser-use and missing --cli-mcp
    with pytest.raises(ValueError, match="local ~/.local/bin/browser-use"):
        validate_browser_use_command(["/tmp/.local/bin/browser-use", "--cli-mcp"])
    with pytest.raises(ValueError, match="--cli-mcp"):
        validate_browser_use_command(["uvx", "--from", "browser-use", "browser-use"])
    validate_browser_use_command(["uvx", "--from", "browser-use", "browser-use", "--cli-mcp"])

    # browser-use hardlines #1 & #2: strip all LLM API keys and block Chrome CDP attach
    dirty_env = {
        "PATH": "/usr/bin:/bin",
        "OPENAI_API_KEY": "sk-secret",
        "ANTHROPIC_API_KEY": "sk-ant-secret",
        "GEMINI_API_KEY": "gm-secret",
        "DEEPSEEK_API_KEY": "ds-secret",
        "BROWSER_USE_API_KEY": "bu-secret",
        "SAFE_VAR": "ok",
    }
    clean_env = sanitize_browser_use_env(dirty_env, tmp_path / "home", tmp_path / "profile")
    for leaked in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "DEEPSEEK_API_KEY",
        "BROWSER_USE_API_KEY",
    ):
        assert leaked not in clean_env
    assert clean_env["BROWSER_USE_HEADLESS"] == "true"
    assert clean_env["BROWSER_USE_DISABLE_CDP_ATTACH"] == "1"
    assert clean_env["HOME"] == str(tmp_path / "home")
    assert clean_env["SAFE_VAR"] == "ok"

    # Build plans across all 7 + ablation contenders
    cfg = BenchConfig(
        llm=LLMConfig(model_display_name="deepseek-v3-example"),
    )
    mock_chromium = tmp_path / "mock-chromium"
    mock_chromium.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    mock_chromium.chmod(0o755)
    cfg.contenders.chrome_executable = str(mock_chromium)
    cfg.contenders.ardia_bin = str(tmp_path / "nonexistent-ardia")
    cfg.contenders.egolite_bin = str(tmp_path / "nonexistent-egolite")

    sandbox_root = Path("/tmp/cb_adp_" + secrets.token_hex(3))
    try:
        sb = RunSandbox.create(
            batch_id="adp01",
            run_id="r-adp",
            wave="wave_a",
            sandbox_root=sandbox_root,
            repo_root=REPO_ROOT,
        )
        bu_plan = build_contender_launch_plan("browser_use_mcp_repl", config=cfg, sandbox=sb, repo_root=REPO_ROOT)
        assert bu_plan.available
        assert bu_plan.mcp_config is not None
        assert set(BROWSER_USE_DISALLOWED_TOOLS).issubset(set(bu_plan.mcp_config["deny_tools"]))
        assert bu_plan.mcp_config["env"]["BROWSER_USE_HEADLESS"] == "true"

        pw_plan = build_contender_launch_plan("playwright_mcp_std", config=cfg, sandbox=sb, repo_root=REPO_ROOT)
        if pw_plan.available:
            assert pw_plan.mcp_config is not None
            assert "--headless" in pw_plan.mcp_config["command"]
            assert "--isolated" in pw_plan.mcp_config["command"]
            # Must NOT restrict default Playwright MCP capabilities via --caps=...
            assert not any(arg.startswith("--caps") for arg in pw_plan.mcp_config["command"])
        else:
            assert pw_plan.skip_reason and "SKIPPED" in pw_plan.skip_reason

        cdt_plan = build_contender_launch_plan("chrome_devtools_mcp_std", config=cfg, sandbox=sb, repo_root=REPO_ROOT)
        if cdt_plan.available:
            assert cdt_plan.mcp_config is not None
            cdt_cmd = cdt_plan.mcp_config["command"]
            assert "--headless" in cdt_cmd
            assert any(arg.startswith("--userDataDir=") for arg in cdt_cmd)
            assert "--isolated" not in cdt_cmd
            assert "--no-usage-statistics" not in cdt_cmd
        else:
            assert cdt_plan.skip_reason and "SKIPPED" in cdt_plan.skip_reason

        # Verify pi command for native-parity vs strict-bash
        pi_bin = REPO_ROOT / "node_modules" / ".bin" / "pi"
        cmd_native = build_pi_command(
            pi_bin=pi_bin,
            config=cfg,
            plan=bu_plan,
            prompt="Open page",
            repo_root=REPO_ROOT,
            mcp_tool_allowlist=["browser_exec", "browser_screenshot"],
        )
        assert "--no-skills" in cmd_native
        assert "--no-extensions" in cmd_native
        assert "-e" in cmd_native
        assert "bash,read,browser_exec,browser_screenshot" in cmd_native

        # Missing local_ext_2 binaries transparently return SKIPPED RunRecord
        for missing_id in ("ardia_repl", "egolite_repl"):
            rec = run_contender_task(
                task=_sample_task(),
                contender_id=missing_id,
                batch_id="b-skip",
                run_id=f"r-{missing_id}",
                config=cfg,
                repo_root=REPO_ROOT,
                results_dir=tmp_path / "runs",
            )
            assert rec.status == "skipped"
            assert rec.skip_reason and "SKIPPED" in rec.skip_reason
            assert rec.model_display_name == "deepseek-v3-example"
    finally:
        shutil.rmtree(sandbox_root, ignore_errors=True)


def test_cra_cli_skill_excludes_repl_in_standard_mode_only(monkeypatch: pytest.MonkeyPatch) -> None:
    from cra_bench.harness import contenders

    skill = """# Cra from the shell

- Use `tab_open` to open a page.
- Use `browser_repl` to run JavaScript.
  Return the result to the agent.
- Use `page_snapshot` to list elements.

```sh
cra browser_repl code='return 1;'
```

```sh
cra page_snapshot tabId=<id>
```"""
    monkeypatch.setattr(contenders, "resolve_cra_executable", lambda _: Path("/bin/false"))
    monkeypatch.setattr(contenders, "_detect_cra_build_identity", lambda _: ("unknown", ""))
    read_skill = Mock(return_value=skill)
    monkeypatch.setattr(contenders, "_read_cli_skill", read_skill)

    cfg = BenchConfig(llm=LLMConfig(model_display_name="example-model"))
    with tempfile.TemporaryDirectory(prefix="cb_", dir="/tmp") as sandbox_root:
        sandbox = RunSandbox.create(
            batch_id="cli",
            run_id="cli",
            sandbox_root=sandbox_root,
            use_seatbelt=False,
        )
        std = build_contender_launch_plan("cra_cli_std", config=cfg, sandbox=sandbox)
        repl = build_contender_launch_plan("cra_cli_repl", config=cfg, sandbox=sandbox)
        mcp = build_contender_launch_plan("cra_mcp_repl", config=cfg, sandbox=sandbox)

    assert std.cra_allows_repl is False
    assert "browser_repl is disabled" in std.system_prompt
    assert "use standard cra CLI subcommands instead" in std.system_prompt
    assert "run JavaScript" not in std.system_prompt
    assert "Return the result to the agent" not in std.system_prompt
    assert "code='return 1;'" not in std.system_prompt
    assert "- Use `page_snapshot`" in std.system_prompt
    assert "```sh\ncra page_snapshot tabId=<id>\n```" in std.system_prompt
    assert std.system_prompt.count("```") == 2
    assert repl.cra_allows_repl is True
    assert repl.system_prompt == f"{skill}\n\n{DEFAULT_BENCHMARK_RULES}".strip()
    assert mcp.cra_repl_only is True
    assert mcp.system_prompt == DEFAULT_BENCHMARK_RULES
    assert read_skill.call_count == 2


def test_pi_launch_disconnects_stdin(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from cra_bench.harness import pi_driver

    cfg = BenchConfig(llm=LLMConfig(model_display_name="example-model"))
    cfg.runtime.use_seatbelt = False
    plan = ContenderLaunchPlan(spec=CONTENDER_SPECS["cra_cli_std"], available=True)
    monkeypatch.setattr(pi_driver, "build_contender_launch_plan", Mock(return_value=plan))
    monkeypatch.setattr(pi_driver, "resolve_pi_binary", Mock(return_value=Path("pi")))
    proxy = Mock(port=1234, local_base_url="http://127.0.0.1:1234", session_token="test-token")
    proxy_factory = Mock()
    proxy_factory.return_value.start.return_value = proxy
    monkeypatch.setattr(pi_driver, "LocalLLMProxy", proxy_factory)

    real_popen = subprocess.Popen
    read_fd, write_fd = os.pipe()
    command = [
        sys.executable,
        "-c",
        "import os, select; assert select.select([0], [], [], 0)[0] and os.read(0, 1) == b''",
    ]

    def launch_stdin_reader(_cmd, **kwargs):
        # Simulate the benchmark's parent stdin being an idle pipe with its writer still open.
        kwargs.setdefault("stdin", read_fd)
        return real_popen(command, **kwargs)

    popen = Mock(side_effect=launch_stdin_reader)
    monkeypatch.setattr(pi_driver.subprocess, "Popen", popen)
    with os.fdopen(read_fd, "rb"), os.fdopen(write_fd, "wb"), tempfile.TemporaryDirectory(
        prefix="cb_", dir="/tmp"
    ) as sandbox_root:
        cfg.runtime.sandbox_root = sandbox_root
        record = run_contender_task(
            task=_sample_task(),
            contender_id="cra_cli_std",
            batch_id="stdin",
            run_id="stdin",
            config=cfg,
            repo_root=REPO_ROOT,
            results_dir=tmp_path,
        )

    assert popen.call_count == 1
    assert popen.call_args.kwargs.get("stdin") == subprocess.DEVNULL
    assert not record.timed_out
    assert record.infra_error is None


def test_strict_bash_bench_mcpd_ipc_roundtrip(tmp_path: Path) -> None:
    """Verify strict-bash long-lived Unix socket MCP daemon works with fast local IPC."""
    mock_server = tmp_path / "mock_mcp.py"
    mock_server.write_text(
        """
import json, sys
for line in sys.stdin:
    req = json.loads(line)
    mid = req.get("id")
    method = req.get("method")
    if method == "initialize":
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2025-03-26", "serverInfo": {"name": "mock"}}}
    elif method == "tools/list":
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"tools": [{"name": "echo_tool", "description": "Echo input", "inputSchema": {"type": "object"}}]}}
    elif method == "tools/call":
        args = req["params"].get("arguments", {})
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": "ECHO:" + str(args.get("msg", ""))}]}}
    else:
        continue
    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
""",
        encoding="utf-8",
    )
    sock_dir = Path(tempfile.mkdtemp(prefix="bmcpd_", dir="/tmp"))
    try:
        mcpd = BenchMcpd(
            mcp_command=[sys.executable, str(mock_server)],
            mcp_env=dict(os.environ),
            socket_path=sock_dir / "d.sock",
            shots_dir=sock_dir / "shots",
        )
        schema_sha, schema_toks = mcpd.start()
        try:
            assert len(schema_sha) == 64
            assert schema_toks > 0
            wrapper = mcpd.write_cli_wrapper(sock_dir)
            out_list = json.loads(subprocess.check_output([str(wrapper), "list"], text=True))
            assert out_list["ok"] is True
            assert out_list["tools"][0]["name"] == "echo_tool"

            t0 = time.monotonic()
            out_call = json.loads(
                subprocess.check_output(
                    [str(wrapper), "call", "echo_tool", '{"msg": "hello"}'],
                    text=True,
                )
            )
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            assert out_call["ok"] is True
            assert out_call["text"] == "ECHO:hello"
            assert elapsed_ms < 1000.0
        finally:
            mcpd.stop()
    finally:
        shutil.rmtree(sock_dir, ignore_errors=True)


def test_pool_waves_backpressure_hysteresis_and_parity_gate() -> None:
    # 1. Docker-aware memory budget
    w_a = compute_browser_worker_budget(
        total_ram_mb=49_152,
        host_baseline_rss_mb=10_240,
        active_docker_vm_rss_mb=0,
        avg_contender_mem_reserve_mb=1800,
        wave="wave_a",
    )
    w_b = compute_browser_worker_budget(
        total_ram_mb=49_152,
        host_baseline_rss_mb=10_240,
        active_docker_vm_rss_mb=8_192,
        avg_contender_mem_reserve_mb=1800,
        wave="wave_b",
    )
    assert w_a == 12
    assert w_b <= 6
    assert w_b < w_a

    # 2. Sticky-swap recovery via hysteresis DRAIN_PROBE (must NOT deadlock!)
    ctrl = MemoryBackpressureController(drain_probe_hold_s=5.0)
    assert ctrl.state == "NORMAL"
    # 2 consecutive pressured frames -> PAUSED
    ctrl.update(SystemSample(1.0, 49152, 22.0, 21.0, 2000.0, 35.0, 0.5), active_workers=6)
    ctrl.update(SystemSample(2.0, 49152, 21.0, 21.5, 2200.0, 30.0, 0.5), active_workers=6)
    assert ctrl.state == "PAUSED"
    assert ctrl.allowed_new_slots(SystemSample(2.0, 49152, 21.0, 21.5, 2200.0, 30.0, 0.5), 6, 10) == 0

    # Even with high sticky swap_used_mb=2200, swap_growth_rate=0 + active_workers=0 recovers to DRAIN_PROBE!
    ctrl.update(SystemSample(10.0, 49152, 55.0, 12.0, 2200.0, 0.0, 0.2), active_workers=0)
    assert ctrl.state == "DRAIN_PROBE"
    assert ctrl.allowed_new_slots(SystemSample(10.0, 49152, 55.0, 12.0, 2200.0, 0.0, 0.2), 0, 10) == 1

    # After drain_probe_hold_s without pressure -> NORMAL
    ctrl.update(SystemSample(16.0, 49152, 52.0, 12.5, 2200.0, 0.0, 0.3), active_workers=1)
    assert ctrl.state == "NORMAL"
    assert ctrl.swap_baseline_mb == 2200.0

    # 3. Wave exclusivity + cross-contender interleaved scheduling
    tasks = [_sample_task("t_b1", wave="wave_b"), _sample_task("t_a1", wave="wave_a"), _sample_task("t_a2", wave="wave_a")]
    sched = build_interleaved_schedule(tasks, ["cra_mcp_std", "playwright_mcp_std", "chrome_devtools_mcp_std"], seed=7)
    waves = [c.wave for c in sched]
    # All wave_a cells strictly precede wave_b cells
    assert waves[:6] == ["wave_a"] * 6
    assert waves[6:] == ["wave_b"] * 3

    # 4. Parity gate checks
    def _mk(tid: str, pass_clean: bool, wall: float, turns: int = 5, infra: str | None = None) -> RunRecord:
        return RunRecord(
            run_id=f"r-{tid}",
            batch_id="b",
            task_id=tid,
            contender="cra_mcp_std",
            contender_tier="os_core_5",
            seat_type="main",
            harness_mode="native-parity",
            track="general_web",
            wave="wave_a",
            grading_mode="deterministic",
            model_display_name="example-model",
            agent_wall_s=wall,
            turns=turns,
            tool_calls=10,
            tool_errors=0,
            pass_raw=pass_clean,
            pass_clean=pass_clean,
            infra_error=infra,
        )

    base = [_mk("t1", True, 10.0), _mk("t2", True, 12.0)]
    conc_ok = [_mk("t1", True, 10.5), _mk("t2", True, 12.6)]
    conc_bad = [_mk("t1", True, 16.0), _mk("t2", False, 20.0, infra="crash")]
    assert evaluate_parity_gate(base, conc_ok).passed is True
    bad_gate = evaluate_parity_gate(base, conc_bad)
    assert bad_gate.passed is False
    assert bad_gate.infra_errors_concurrent == 1


def test_engine_family_shared_cap_and_non_starvation() -> None:
    """4 Cra variants mixed with Chromium contenders must never exceed 4 concurrent Cra
    instances AND must immediately schedule idle Chromium contenders without starvation or deadlock."""
    # Verify engine_family assignments
    for cid in ("cra_mcp_std", "cra_mcp_repl", "cra_cli_std", "cra_cli_repl"):
        assert CONTENDER_SPECS[cid].engine_family == "cra"
    for cid in ("playwright_mcp_std", "chrome_devtools_mcp_std", "browser_use_mcp_repl", "agent_browser_std", "ardia_repl"):
        assert CONTENDER_SPECS[cid].engine_family == "chromium"
    assert CONTENDER_SPECS["egolite_repl"].engine_family == "other"

    contenders = [
        "cra_mcp_std",
        "cra_mcp_repl",
        "cra_cli_std",
        "cra_cli_repl",
        "playwright_mcp_std",
        "chrome_devtools_mcp_std",
        "browser_use_mcp_repl",
        "agent_browser_std",
    ]
    tasks = [_sample_task(f"fam_t{i}", wave="wave_a") for i in range(4)]

    lock = threading.Lock()
    in_flight_total = 0
    in_flight_by_family: dict[str, int] = {"cra": 0, "chromium": 0}
    observed_peak_total = 0
    observed_peak_by_family: dict[str, int] = {"cra": 0, "chromium": 0}

    def _fake_exec(cell) -> RunRecord:
        nonlocal in_flight_total, observed_peak_total
        spec = CONTENDER_SPECS[cell.contender]
        fam = spec.engine_family
        with lock:
            in_flight_total += 1
            in_flight_by_family[fam] = in_flight_by_family.get(fam, 0) + 1
            if in_flight_total > observed_peak_total:
                observed_peak_total = in_flight_total
            if in_flight_by_family[fam] > observed_peak_by_family.get(fam, 0):
                observed_peak_by_family[fam] = in_flight_by_family[fam]
        try:
            # Make Cra slower than Chromium so Cra saturates its family cap while Chromium stays busy
            time.sleep(0.06 if fam == "cra" else 0.03)
        finally:
            with lock:
                in_flight_total -= 1
                in_flight_by_family[fam] -= 1
        return RunRecord(
            run_id=f"r-{cell.task.task_id}-{cell.contender}",
            batch_id="bfam",
            task_id=cell.task.task_id,
            contender=cell.contender,
            contender_tier=spec.contender_tier,
            seat_type=spec.seat_type,
            harness_mode="native-parity",
            track="general_web",
            wave="wave_a",
            grading_mode="deterministic",
            model_display_name="example-model",
            pass_raw=True,
            pass_clean=True,
        )

    runner = ParallelPoolRunner(
        max_workers_by_wave={"wave_a": 10, "wave_b": 4, "wave_c": 4},
        max_family_slots={"cra": 4, "chromium": 10},
        rpm_limit=10_000,
    )
    records = runner.run_all(tasks, contenders, _fake_exec, seed=11, enable_backpressure=False)
    assert len(records) == len(tasks) * len(contenders)
    # Hard invariant: across all 4 Cra variants (16 theoretical per-contender slots),
    # simultaneous in-flight Cra instances must NEVER exceed 4.
    assert observed_peak_by_family["cra"] <= 4
    assert runner.last_run_stats["peak_by_family"]["cra"] <= 4
    # Non-starvation invariant: Chromium contenders must run concurrently while Cra is capped,
    # pushing total in-flight well beyond 4 (up to 10).
    assert observed_peak_total >= 8
    assert observed_peak_by_family["chromium"] >= 4


def test_macos_friendly_backpressure_thresholds_and_config_override(tmp_path: Path) -> None:
    """Verify macOS-tuned defaults do not false-throttle at 22% free RAM / 0 swap rate,
    but do pause on genuine low-free / swap-surge / high-compressed-ratio pressure."""
    ctrl = MemoryBackpressureController(drain_probe_hold_s=2.0)
    assert ctrl.pause_mem_free_pct == pytest.approx(15.0)
    assert ctrl.resume_mem_free_pct == pytest.approx(20.0)
    assert ctrl.pause_swap_rate_mb_s == pytest.approx(40.0)
    assert ctrl.pause_compressed_ratio == pytest.approx(0.42)

    # 36 GB macOS at 22% free (~8 GB), 9.5 GB compressor (0.264 ratio), 0 MB/s swap -> NORMAL (no false pause!)
    for t in (1.0, 2.0, 3.0, 4.0):
        st = ctrl.update(SystemSample(t, 36864, 22.0, 9.5, 1200.0, 0.0, 0.4), active_workers=10)
        assert st == "NORMAL"

    # Trigger 1: mem_free_pct < 15% for 2 frames -> PAUSED
    ctrl.update(SystemSample(5.0, 36864, 14.0, 10.0, 1200.0, 0.0, 0.5), active_workers=10)
    assert ctrl.state == "NORMAL"
    ctrl.update(SystemSample(6.0, 36864, 13.5, 10.0, 1200.0, 0.0, 0.5), active_workers=10)
    assert ctrl.state == "PAUSED"

    # Recover at >=20% free, compressed ratio <=0.36, swap_rate <=5 (3 good frames -> DRAIN_PROBE -> NORMAL)
    for t in (7.0, 8.0, 9.0):
        ctrl.update(SystemSample(t, 36864, 21.0, 12.0, 1200.0, 0.0, 0.3), active_workers=4)
    assert ctrl.state == "DRAIN_PROBE"
    ctrl.update(SystemSample(12.0, 36864, 22.0, 11.5, 1200.0, 0.0, 0.3), active_workers=1)
    assert ctrl.state == "NORMAL"

    # Trigger 2: swap_growth_rate_mb_s > 40 MB/s -> PAUSED
    ctrl.update(SystemSample(13.0, 36864, 25.0, 8.0, 1300.0, 45.0, 0.4), active_workers=8)
    ctrl.update(SystemSample(14.0, 36864, 25.0, 8.0, 1400.0, 50.0, 0.4), active_workers=8)
    assert ctrl.state == "PAUSED"

    # Trigger 3: compressed_ratio > 0.42 (16 GB / 36 GB = 0.444) -> PAUSED
    ctrl2 = MemoryBackpressureController()
    ctrl2.update(SystemSample(1.0, 36864, 25.0, 16.0, 0.0, 0.0, 0.4), active_workers=8)
    ctrl2.update(SystemSample(2.0, 36864, 25.0, 16.2, 0.0, 0.0, 0.4), active_workers=8)
    assert ctrl2.state == "PAUSED"

    # Config override round-trip via bench.local.yaml
    cfg_yaml = tmp_path / "bench.local.yaml"
    cfg_yaml.write_text(
        """
judge:
  allow_same_family_judge: true
runtime:
  max_family_slots:
    cra: 3
    chromium: 8
  pause_mem_free_pct: 12.5
  resume_mem_free_pct: 18.5
  pause_swap_rate_mb_s: 55.0
  pause_compressed_ratio: 0.45
""",
        encoding="utf-8",
    )
    cfg = load_bench_config(repo_root=tmp_path, config_path=cfg_yaml, env={})
    assert cfg.judge.allow_same_family_judge is True
    assert cfg.runtime.max_family_slots == {"cra": 3, "chromium": 8}
    bp = MemoryBackpressureController(**cfg.runtime.backpressure_kwargs())
    assert bp.pause_mem_free_pct == pytest.approx(12.5)
    assert bp.resume_mem_free_pct == pytest.approx(18.5)
    assert bp.pause_swap_rate_mb_s == pytest.approx(55.0)
    assert bp.pause_compressed_ratio == pytest.approx(0.45)


def test_process_registry_dual_factor_cleanup(tmp_path: Path) -> None:
    reg = ProcessRegistry(tmp_path, "pgtest")
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        start_new_session=True,
    )
    pgid, start_time = reg.register(proc.pid, kind="test_worker", run_id="r1")
    assert pgid == proc.pid
    assert start_time > 0

    # Wrong start_time must NOT kill process (PID-reuse safety guard)
    assert ProcessRegistry._matches_identity(proc.pid, start_time + 1000.0) is False

    # Reap cleanly with verified identity
    reaped = reg.terminate_all(term_grace_s=2.0)
    proc.wait(timeout=3)
    assert reaped == 1


def test_pi_json_parser_and_decoupled_post_read() -> None:
    sample_ndjson = "\n".join(
        [
            json.dumps({"type": "session", "version": 3}),
            json.dumps({"type": "turn_start"}),
            json.dumps(
                {
                    "type": "tool_execution_start",
                    "toolCallId": "tc1",
                    "toolName": "read",
                    "args": {"path": "/tmp/shot_001.png"},
                }
            ),
            json.dumps(
                {
                    "type": "tool_execution_end",
                    "toolCallId": "tc1",
                    "toolName": "read",
                    "isError": False,
                    "result": {"details": {"duration_ms": 12.5}},
                }
            ),
            json.dumps(
                {
                    "type": "message_end",
                    "message": {
                        "role": "assistant",
                        "content": [{"type": "text", "text": "DONE_OK"}],
                        "usage": {"input": 1000, "output": 200, "cacheRead": 500, "cacheWrite": 100},
                    },
                }
            ),
        ]
    )
    parsed = parse_pi_json_stream(sample_ndjson)
    assert parsed.turns == 1
    assert parsed.tool_calls == 1
    assert parsed.image_read_extra_turns == 1
    assert parsed.input_tokens == 1000
    assert parsed.cache_read_tokens == 500
    assert parsed.cache_write_tokens == 100
    assert parsed.output_tokens == 200
    assert parsed.final_assistant_text == "DONE_OK"

    payload, elapsed = direct_post_read(control_url=None)
    assert payload == {}
    assert elapsed >= 0.0
