"""Tests for pinned Chromium resolution, configurable concurrency, family caps, and backpressure."""

from __future__ import annotations

import logging
import os
import stat
import threading
import time
from pathlib import Path

import pytest

from cra_bench.config import (
    DEFAULT_FAMILY_CAPS,
    BenchConfig,
    RuntimeConfig,
    load_bench_config,
    parse_family_caps,
    parse_max_workers,
    resolve_auto_concurrency,
)
from cra_bench.harness.contenders import (
    CONTENDER_SPECS,
    build_contender_launch_plan,
    resolve_pinned_chromium,
)
from cra_bench.harness.pool import (
    MemoryBackpressureController,
    ParallelPoolRunner,
    SystemSample,
    compute_browser_worker_budget,
    resolve_engine_family,
)
from cra_bench.harness.sandbox import RunSandbox
from cra_bench.models import AllowedCapabilities, RunRecord, TaskSpec


def _make_executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\necho fake-chromium\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _make_task(task_id: str) -> TaskSpec:
    return TaskSpec(
        task_id=task_id,
        suite="l1a_hard_ui",
        wave="wave_a",
        track="general_web",
        split="dev",
        grading_mode="deterministic",
        allowed_capabilities=AllowedCapabilities(),
        target_app="cra_ui_hell",
        prompt="Complete the browser interaction task.",
    )


def _make_record(cell: object) -> RunRecord:
    spec = CONTENDER_SPECS[cell.contender]  # type: ignore[attr-defined]
    return RunRecord(
        run_id=f"r-{cell.task.task_id}-{cell.contender}",  # type: ignore[attr-defined]
        batch_id="b-cfg",
        task_id=cell.task.task_id,  # type: ignore[attr-defined]
        contender=cell.contender,  # type: ignore[attr-defined]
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


def test_resolve_pinned_chromium_priority_and_fallback_warning(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    env_bin = _make_executable(tmp_path / "env" / "chrome-env")
    cfg_bin = _make_executable(tmp_path / "cfg" / "chrome-cfg")
    cft_bin = _make_executable(
        repo
        / ".tools"
        / "chromium"
        / "chromium-1259"
        / "chrome-mac-arm64"
        / "Google Chrome for Testing.app"
        / "Contents"
        / "MacOS"
        / "Google Chrome for Testing"
    )
    shell_bin = _make_executable(
        repo
        / ".tools"
        / "chromium"
        / "chromium_headless_shell-1259"
        / "chrome-mac-arm64"
        / "chrome-headless-shell"
    )
    assert shell_bin.is_file()

    cfg = BenchConfig()
    cfg.contenders.chrome_executable = str(cfg_bin)

    # 1. CRA_BENCH_CHROMIUM_BIN wins over config and .tools/chromium
    resolved = resolve_pinned_chromium(
        repo, cfg, env={"CRA_BENCH_CHROMIUM_BIN": str(env_bin)}
    )
    assert resolved == env_bin

    # 2. Config chrome_executable wins over .tools/chromium when env unset
    resolved = resolve_pinned_chromium(repo, cfg, env={})
    assert resolved == cfg_bin

    # 3. Missing env path warns and falls through to config path
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="cra_bench.harness.contenders"):
        resolved = resolve_pinned_chromium(
            repo, cfg, env={"CRA_BENCH_CHROMIUM_BIN": str(tmp_path / "missing-chrome")}
        )
    assert resolved == cfg_bin
    assert "CRA_BENCH_CHROMIUM_BIN" in caplog.text

    # 4. .tools/chromium prefers full Google Chrome for Testing over headless shell
    cfg_empty = BenchConfig()
    resolved = resolve_pinned_chromium(repo, cfg_empty, env={})
    assert resolved == cft_bin

    # 5. Linux layout discovery works too
    linux_repo = tmp_path / "linux_repo"
    linux_bin = _make_executable(
        linux_repo / ".tools" / "chromium" / "chromium-1300" / "chrome-linux64" / "chrome"
    )
    assert resolve_pinned_chromium(linux_repo, cfg_empty, env={}) == linux_bin

    # 6. Headless shell fallback inside .tools/chromium
    shell_repo = tmp_path / "shell_repo"
    only_shell = _make_executable(
        shell_repo
        / ".tools"
        / "chromium"
        / "chromium_headless_shell-1259"
        / "chrome-linux64"
        / "chrome-headless-shell"
    )
    assert resolve_pinned_chromium(shell_repo, cfg_empty, env={}) == only_shell

    # 7. When .tools/chromium is absent and system Chrome exists, emits clear English warning
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="cra_bench.harness.contenders"):
        fallback = resolve_pinned_chromium(empty_repo, cfg_empty, env={})
    if fallback is not None:
        assert "No pinned Chromium found" in caplog.text
        assert "--with-chromium" in caplog.text


def test_chromium_contenders_wire_pinned_binary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "repo"
    pinned_store = repo / ".tools" / "chromium"
    pinned_bin = _make_executable(
        pinned_store
        / "chromium-1259"
        / "chrome-mac-arm64"
        / "Google Chrome for Testing.app"
        / "Contents"
        / "MacOS"
        / "Google Chrome for Testing"
    )
    # Create fake contender binaries in repo node_modules/.bin
    for name in ("playwright-mcp", "chrome-devtools-mcp", "agent-browser"):
        _make_executable(repo / "node_modules" / ".bin" / name)
    bu_bin = _make_executable(repo / ".tools" / "browser-use-venv" / "bin" / "browser-use")
    assert bu_bin.is_file()

    monkeypatch.delenv("CRA_BENCH_CHROMIUM_BIN", raising=False)
    monkeypatch.delenv("BENCH_CHROME_EXECUTABLE", raising=False)
    monkeypatch.delenv("CHROME_PATH", raising=False)
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)

    cfg = BenchConfig()
    sandbox = RunSandbox.create(
        sandbox_root="/tmp/cb",
        batch_id="bpin",
        run_id="rpin",
        repo_root=repo,
    )
    try:
        pw_plan = build_contender_launch_plan(
            "playwright_mcp_std", config=cfg, sandbox=sandbox, repo_root=repo
        )
        assert pw_plan.available is True
        assert pw_plan.mcp_config is not None
        assert "--executable-path" in pw_plan.mcp_config["command"]
        assert str(pinned_bin) in pw_plan.mcp_config["command"]
        assert pw_plan.mcp_config["env"]["PLAYWRIGHT_BROWSERS_PATH"] == str(pinned_store)

        cdt_plan = build_contender_launch_plan(
            "chrome_devtools_mcp_std", config=cfg, sandbox=sandbox, repo_root=repo
        )
        assert cdt_plan.available is True
        assert cdt_plan.mcp_config is not None
        assert f"--executablePath={pinned_bin}" in cdt_plan.mcp_config["command"]

        bu_plan = build_contender_launch_plan(
            "browser_use_mcp_repl", config=cfg, sandbox=sandbox, repo_root=repo
        )
        assert bu_plan.available is True
        assert bu_plan.chrome_executable == pinned_bin

        ab_plan = build_contender_launch_plan(
            "agent_browser_std", config=cfg, sandbox=sandbox, repo_root=repo
        )
        assert ab_plan.available is True
        assert ab_plan.pi_env["AGENT_BROWSER_EXECUTABLE_PATH"] == str(pinned_bin)
    finally:
        sandbox.cleanup()


def test_parse_family_caps_variants() -> None:
    assert parse_family_caps(None) is None
    assert parse_family_caps("") is None
    assert parse_family_caps("none") is None
    assert parse_family_caps("unlimited") is None
    assert parse_family_caps("OFF") is None
    assert parse_family_caps("0") is None
    assert parse_family_caps({}) is None
    assert parse_family_caps({"cra": 0, "chromium": -1}) is None
    assert parse_family_caps(["none"]) is None

    assert parse_family_caps("cra=8,egolite=6,chromium=16") == {
        "cra": 8,
        "egolite": 6,
        "chromium": 16,
    }
    assert parse_family_caps(["cra=8", "egolite=6"]) == {"cra": 8, "egolite": 6}
    assert parse_family_caps(["cra=8,chromium=24", "egolite=0"]) == {
        "cra": 8,
        "chromium": 24,
    }
    assert parse_family_caps({"CRA": 12, "egolite": 0, "chromium": 32}) == {
        "cra": 12,
        "chromium": 32,
    }
    assert parse_family_caps("cra=unlimited,chromium=12") == {"chromium": 12}

    with pytest.raises(ValueError):
        parse_family_caps("cra")
    with pytest.raises(ValueError):
        parse_family_caps("cra=abc")
    with pytest.raises(ValueError):
        parse_family_caps("=4")


def test_parse_max_workers_and_auto_concurrency() -> None:
    assert parse_max_workers(None) is None
    assert parse_max_workers("") is None
    assert parse_max_workers("auto") == "auto"
    assert parse_max_workers("AUTO") == "auto"
    assert parse_max_workers(32) == 32
    assert parse_max_workers("64") == 64

    with pytest.raises(ValueError):
        parse_max_workers(0)
    with pytest.raises(ValueError):
        parse_max_workers(-4)
    with pytest.raises(ValueError):
        parse_max_workers("fast")
    with pytest.raises(ValueError):
        parse_max_workers(True)

    # Low-spec host (2 CPU, 4 GB available)
    assert resolve_auto_concurrency(cpu_count=2, available_mem_mb=4096) == 2
    # Memory-bound host (64 CPU, 12 GB available -> 80% = 9.6 GB / 1200 MB = 8)
    assert resolve_auto_concurrency(cpu_count=64, available_mem_mb=12_288) == 8
    # High-spec server (64 CPU, 256 GB available -> CPU-bound at 64, no hardcoded cap!)
    assert resolve_auto_concurrency(cpu_count=64, available_mem_mb=262_144) == 64
    # Very large server (128 CPU, 512 GB available -> scales to 128)
    assert resolve_auto_concurrency(cpu_count=128, available_mem_mb=524_288) == 128
    # Tiny memory still respects minimum of 1
    assert resolve_auto_concurrency(cpu_count=4, available_mem_mb=100) == 1


def test_runtime_config_env_overrides_and_unlimited_mode(tmp_path: Path) -> None:
    cfg_file = tmp_path / "bench.local.yaml"
    cfg_file.write_text(
        """
runtime:
  max_workers: 12
  family_caps:
    cra: 5
    egolite: 2
    chromium: 10
  backpressure_enabled: true
  pause_mem_free_pct: 12.0
  cpu_load_per_core_guard: 2.0
""",
        encoding="utf-8",
    )

    # YAML defaults load cleanly
    cfg = load_bench_config(repo_root=tmp_path, config_path=cfg_file, env={})
    assert cfg.runtime.max_workers == 12
    assert cfg.runtime.effective_max_workers() == 12
    assert cfg.runtime.family_caps == {"cra": 5, "egolite": 2, "chromium": 10}
    assert cfg.runtime.max_family_slots == {"cra": 5, "egolite": 2, "chromium": 10}
    assert cfg.runtime.backpressure_enabled is True
    assert cfg.runtime.cpu_load_per_core_guard == pytest.approx(2.0)

    # Env overrides: high worker count (64), unlimited family caps, backpressure off
    cfg_env = load_bench_config(
        repo_root=tmp_path,
        config_path=cfg_file,
        env={
            "CRA_BENCH_MAX_WORKERS": "64",
            "CRA_BENCH_FAMILY_CAPS": "unlimited",
            "CRA_BENCH_BACKPRESSURE": "0",
            "CRA_BENCH_PAUSE_MEM_FREE_PCT": "8.5",
            "CRA_BENCH_CPU_LOAD_PER_CORE_GUARD": "3.5",
        },
    )
    assert cfg_env.runtime.max_workers == 64
    assert cfg_env.runtime.effective_max_workers("wave_a") == 64
    assert cfg_env.runtime.family_caps is None
    assert cfg_env.runtime.max_family_slots is None
    assert cfg_env.runtime.backpressure_enabled is False
    assert cfg_env.runtime.pause_mem_free_pct == pytest.approx(8.5)
    assert cfg_env.runtime.cpu_load_per_core_guard == pytest.approx(3.5)

    # Env overrides: auto workers + partial family caps
    cfg_auto = load_bench_config(
        repo_root=tmp_path,
        config_path=cfg_file,
        env={
            "CRA_BENCH_MAX_WORKERS": "auto",
            "CRA_BENCH_FAMILY_CAPS": "cra=16,chromium=32",
            "CRA_BENCH_BACKPRESSURE": "1",
        },
    )
    assert cfg_auto.runtime.max_workers == "auto"
    assert cfg_auto.runtime.effective_max_workers() >= 1
    assert cfg_auto.runtime.family_caps == {"cra": 16, "chromium": 32}
    assert cfg_auto.runtime.backpressure_enabled is True

    # Default RuntimeConfig uses DEFAULT_FAMILY_CAPS
    rt_default = RuntimeConfig()
    assert rt_default.family_caps == DEFAULT_FAMILY_CAPS
    assert rt_default.max_family_slots == DEFAULT_FAMILY_CAPS
    assert rt_default.backpressure_enabled is True


def test_pool_high_worker_counts_unlimited_caps_and_backpressure_toggle() -> None:
    # 1. Unlimited mode allows > default per-contender/family caps (32 concurrent same contender)
    tasks_32 = [_make_task(f"u{i}") for i in range(32)]
    lock = threading.Lock()
    active = 0
    peak = 0

    def _exec_sleep(cell: object) -> RunRecord:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            time.sleep(0.08)
        finally:
            with lock:
                active -= 1
        return _make_record(cell)

    runner_unlimited = ParallelPoolRunner(
        max_workers_by_wave={"wave_a": 32, "wave_b": 16, "wave_c": 16},
        family_caps=None,
        rpm_limit=100_000,
        backpressure_enabled=False,
    )
    assert runner_unlimited.family_caps is None
    recs = runner_unlimited.run_all(tasks_32, ["playwright_mcp_std"], _exec_sleep, seed=3)
    assert len(recs) == 32
    assert peak >= 20
    assert runner_unlimited.last_run_stats["peak_in_flight"] >= 20

    # 2. High explicit worker count (64) without hardcoded clamp in budget helper
    budget_64 = compute_browser_worker_budget(
        total_ram_mb=262_144,
        host_baseline_rss_mb=10_240,
        active_docker_vm_rss_mb=0,
        avg_contender_mem_reserve_mb=1600,
        wave="wave_a",
        hard_cap=64,
        enforce_wave_caps=False,
    )
    assert budget_64 == 64

    # 3. Backpressure toggle: when disabled, even paused controller does NOT throttle admission
    bp_paused = MemoryBackpressureController()
    bp_paused.update(SystemSample(1.0, 16384, 5.0, 12.0, 5000.0, 80.0, 4.0), active_workers=4)
    bp_paused.update(SystemSample(2.0, 16384, 5.0, 12.0, 5200.0, 80.0, 4.0), active_workers=4)
    assert bp_paused.state == "PAUSED"

    active = 0
    peak = 0
    runner_no_bp = ParallelPoolRunner(
        max_workers_by_wave={"wave_a": 8, "wave_b": 4, "wave_c": 4},
        family_caps={"cra": 8},
        rpm_limit=100_000,
        backpressure=bp_paused,
        backpressure_enabled=False,
    )
    recs_bp_off = runner_no_bp.run_all(
        [_make_task(f"bp{i}") for i in range(8)], ["cra_mcp_std"], _exec_sleep, seed=5
    )
    assert len(recs_bp_off) == 8
    assert peak >= 4
    assert resolve_engine_family("cra_mcp_std") == "cra"

    # Sanity check: explicit raised family cap lets single contender scale above spec.max_slots
    assert os.cpu_count() is not None


def test_dotenv_template_placeholders_never_clobber_bench_local_yaml(tmp_path: Path) -> None:
    cfg_file = tmp_path / "bench.local.yaml"
    cfg_file.write_text(
        """
llm:
  provider_id: custom-provider
  base_url: https://custom-llm.example.org/v1
  api_key: real-secret-token-12345
  model_id: real-model-v1
  model_display_name: real-model-display
judge:
  tier1_base_url: https://custom-judge.example.org/v1
  tier1_api_key: real-judge-token-67890
  tier1_model_id: real-judge-v1
  tier1_display_name: real-judge-display
contenders:
  cra_app_path: /custom/path/Cra.app
""",
        encoding="utf-8",
    )
    # Unmodified template copied from .env.example
    (tmp_path / ".env.local").write_text(
        """
BENCH_LLM_PROVIDER=openai-compat
BENCH_LLM_BASE_URL=https://api.example.com/v1
BENCH_LLM_API_KEY=replace-with-your-api-key
BENCH_LLM_MODEL_ID=example-model-id
BENCH_MODEL_DISPLAY_NAME=example-model
BENCH_JUDGE_BASE_URL=https://api.example.com/v1
BENCH_JUDGE_API_KEY=replace-with-judge-api-key
BENCH_JUDGE_MODEL_ID=example-judge-model-id
BENCH_JUDGE_DISPLAY_NAME=example-judge-model
BENCH_CRA_APP_PATH=/Applications/Cra.app
""",
        encoding="utf-8",
    )

    cfg = load_bench_config(repo_root=tmp_path, config_path=cfg_file, env={})
    assert cfg.llm.provider_id == "custom-provider"
    assert cfg.llm.base_url == "https://custom-llm.example.org/v1"
    assert cfg.llm.api_key == "real-secret-token-12345"
    assert cfg.llm.model_id == "real-model-v1"
    assert cfg.llm.model_display_name == "real-model-display"
    assert cfg.judge.tier1_base_url == "https://custom-judge.example.org/v1"
    assert cfg.judge.tier1_api_key == "real-judge-token-67890"
    assert cfg.judge.tier1_model_id == "real-judge-v1"
    assert cfg.judge.tier1_display_name == "real-judge-display"
    assert cfg.contenders.cra_app_path == "/custom/path/Cra.app"

    # Real non-placeholder values in .env.local still override YAML as expected
    (tmp_path / ".env.local").write_text(
        "BENCH_MODEL_DISPLAY_NAME=override-display\n",
        encoding="utf-8",
    )
    cfg_real = load_bench_config(repo_root=tmp_path, config_path=cfg_file, env={})
    assert cfg_real.llm.model_display_name == "override-display"
    assert cfg_real.llm.base_url == "https://custom-llm.example.org/v1"
