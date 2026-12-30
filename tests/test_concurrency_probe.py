"""Unit tests for scripts/probe-concurrency.py (Curve A & Curve B)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PROBE_SCRIPT = REPO_ROOT / "scripts" / "probe-concurrency.py"


def _load_probe_module() -> Any:
    spec = importlib.util.spec_from_file_location("probe_concurrency", PROBE_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["probe_concurrency"] = mod
    spec.loader.exec_module(mod)
    return mod


probe = _load_probe_module()


def test_parse_levels_and_validation() -> None:
    assert probe.parse_levels("8, 4, 12, 4, 2") == [2, 4, 8, 12]
    assert probe.parse_levels("6") == [6]
    with pytest.raises(ValueError):
        probe.parse_levels("0,4")
    with pytest.raises(ValueError):
        probe.parse_levels(" , ")


def test_sanitize_text_and_payload_redacts_pii_and_secrets() -> None:
    fake_user_path = "/" + "Users" + "/alice_dev/secret/proj"
    fake_key = "sk-" + "1234567890abcdef1234"
    fake_bearer = "Bear" + "er tok_abcdef1234567890"
    fake_email = "alice" + "@" + "acme-corp.org"
    fake_gateway = "gw-secret.example.invalid"

    fake_internal = "inner." + "corp." + "internal"

    raw = {
        "msg": f"open {fake_user_path} with {fake_key} and {fake_bearer} email={fake_email} host={fake_gateway}",
        "nested": [str(REPO_ROOT / "runs" / "out.json"), f"http://{fake_internal}:8080/api"],
    }
    clean = probe.sanitize_payload(
        raw,
        extra_secrets=[fake_gateway],
        repo_root=REPO_ROOT,
        sandbox_root="/tmp/cb",
    )
    serialized = json.dumps(clean)
    assert "alice_dev" not in serialized
    assert fake_key not in serialized
    assert "tok_abcdef1234567890" not in serialized
    assert fake_email not in serialized
    assert fake_gateway not in serialized
    assert fake_internal not in serialized
    assert "<repo>" in serialized
    assert "<home>" in serialized


def test_circuit_breaker_thresholds_and_summary() -> None:
    cfg = probe.CircuitBreakerConfig(
        min_mem_free_pct=12.0,
        max_compressor_gb=20.0,
        max_swap_rate_mb_s=40.0,
        max_swap_delta_mb=1024.0,
    )

    normal = probe.HostTelemetrySample(
        ts_s=1.0,
        mem_total_mb=36864,
        mem_available_mb=18000,
        mem_free_pct=48.8,
        compressor_gb=2.0,
        swap_used_mb=500.0,
        swap_delta_mb=10.0,
        swap_growth_rate_mb_s=1.0,
        cpu_pct=25.0,
        load1_per_cpu=0.4,
        tracked_rss_mb=2048.0,
    )
    assert probe.evaluate_breaker_sample(normal, cfg) == (None, False)

    crit_mem = probe.HostTelemetrySample(**{**normal.__dict__, "mem_free_pct": 6.5})
    reason, immediate = probe.evaluate_breaker_sample(crit_mem, cfg)
    assert reason is not None and "critical_low_memory" in reason and immediate is True

    swap_surge = probe.HostTelemetrySample(**{**normal.__dict__, "swap_growth_rate_mb_s": 95.0})
    reason, immediate = probe.evaluate_breaker_sample(swap_surge, cfg)
    assert reason is not None and "swap_surge" in reason and immediate is True

    high_comp = probe.HostTelemetrySample(**{**normal.__dict__, "compressor_gb": 22.5})
    reason, immediate = probe.evaluate_breaker_sample(high_comp, cfg)
    assert reason is not None and "high_compressor" in reason and immediate is False

    swap_delta = probe.HostTelemetrySample(**{**normal.__dict__, "swap_delta_mb": 1200.0})
    reason, immediate = probe.evaluate_breaker_sample(swap_delta, cfg)
    assert reason is not None and "swap_delta_exceeded" in reason and immediate is False

    s2 = probe.HostTelemetrySample(
        ts_s=2.0,
        mem_total_mb=36864,
        mem_available_mb=14000,
        mem_free_pct=38.0,
        compressor_gb=4.0,
        swap_used_mb=720.0,
        swap_delta_mb=220.0,
        swap_growth_rate_mb_s=30.0,
        cpu_pct=55.0,
        load1_per_cpu=0.9,
        tracked_rss_mb=4096.0,
    )
    summary = probe.summarize_samples([normal, s2], baseline_swap_mb=500.0)
    assert summary.swap_delta_mb == 220.0
    assert summary.max_swap_rate_mb_s == 30.0
    assert summary.peak_tracked_rss_mb == 4096.0
    assert summary.min_mem_free_pct == 38.0


def test_probe_target_server_isolation_and_submit() -> None:
    srv = probe.ProbeTargetServer(instances=2, rows_per_page=10)
    srv.start()
    try:
        html0 = urllib.request.urlopen(srv.url_for(0), timeout=3).read().decode("utf-8")
        html1 = urllib.request.urlopen(srv.url_for(1), timeout=3).read().decode("utf-8")
        assert srv.markers[0] in html0
        assert srv.markers[1] not in html0
        assert srv.markers[1] in html1
        assert srv.markers[0] not in html1

        req = urllib.request.Request(
            f"http://127.0.0.1:{srv.port}/api/submit",
            data=json.dumps({"idx": 0, "count": 2, "value": "abc", "marker": srv.markers[0]}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        resp = json.loads(urllib.request.urlopen(req, timeout=3).read().decode("utf-8"))
        assert resp["ok"] is True
        assert srv.submission_for(0)["count"] == 2
        assert srv.submission_for(1) is None
    finally:
        srv.stop()


def test_observed_backpressure_controller_counts_transitions() -> None:
    from cra_bench.harness.pool import SystemSample

    bp = probe.ObservedBackpressureController(
        pause_mem_free_pct=30.0,
        resume_mem_free_pct=45.0,
        drain_probe_hold_s=0.1,
    )
    bad = SystemSample(
        ts=1.0,
        total_ram_mb=36864,
        mem_free_pct=20.0,
        compressor_gb=5.0,
        swap_used_mb=100.0,
        swap_growth_rate_mb_s=0.0,
        load1_per_cpu=0.5,
    )
    bp.update(bad, 2)
    assert bp.pause_transitions == 0
    bp.update(SystemSample(**{**bad.__dict__, "ts": 2.0}), 2)
    assert bp.state == "PAUSED"
    assert bp.pause_transitions == 1
    assert bp.paused_frames == 1


def _make_e2e_row(
    level: int,
    *,
    is_baseline: bool = False,
    pass_delta_pp: float = 0.0,
    s_per_turn_ratio: float = 1.0,
    swap_delta_mb: float = 0.0,
    timeout_rate_pct: float = 0.0,
    infra_errors: int = 0,
    orphan_count: int = 0,
    backpressure_triggers: int = 0,
    tripped: bool = False,
) -> Any:
    return probe.E2ELevelReport(
        level=level,
        is_baseline=is_baseline,
        peak_in_flight=level,
        total_runs=4,
        completed=4 - infra_errors,
        passed_clean=4,
        pass_clean_rate_pct=100.0 + pass_delta_pp,
        pass_delta_pp=pass_delta_pp,
        s_per_turn_median=2.0 * s_per_turn_ratio,
        s_per_turn_ratio=s_per_turn_ratio,
        timeouts=0,
        timeout_rate_pct=timeout_rate_pct,
        infra_errors=infra_errors,
        skipped=0,
        orphan_count=orphan_count,
        backpressure_triggers=backpressure_triggers,
        backpressure_paused_frames=0,
        level_wall_s=20.0,
        telemetry=probe.TelemetrySummary(swap_delta_mb=swap_delta_mb),
        parity_gate_passed=(abs(pass_delta_pp) <= 5.0 and s_per_turn_ratio <= 1.15 and infra_errors == 0),
        parity_reasons=[],
        circuit_breaker_tripped=tripped,
        tripped_reason="swap_surge" if tripped else None,
        records_path=f"runs/level_{level}/runs_verified.jsonl",
    )


def test_classify_e2e_verdict_fair_max_and_hard_ceiling() -> None:
    rows = [
        _make_e2e_row(1, is_baseline=True),
        _make_e2e_row(2, pass_delta_pp=0.0, s_per_turn_ratio=1.05, swap_delta_mb=64.0),
        _make_e2e_row(4, pass_delta_pp=-2.5, s_per_turn_ratio=1.12, swap_delta_mb=180.0),
        _make_e2e_row(6, pass_delta_pp=-6.0, s_per_turn_ratio=1.32, swap_delta_mb=320.0),
        _make_e2e_row(8, pass_delta_pp=-10.0, s_per_turn_ratio=1.85, swap_delta_mb=900.0, backpressure_triggers=1),
    ]
    verdict = probe.classify_e2e_verdict(rows)
    assert verdict["fair_max_concurrency"] == 4
    assert verdict["hard_ceiling"] == 6
    assert verdict["first_degraded_level"] == 8
    assert "s/turn_ratio" in verdict["first_degraded_reason"]
    assert "backpressure_triggers" in verdict["first_degraded_reason"]


def test_summarize_engine_verdict() -> None:
    rows = [
        probe.EngineLevelReport(
            contender="cra_mcp_std",
            level=4,
            status="OK",
            requested=4,
            started=4,
            succeeded=4,
            failed=0,
            crashed=0,
            crosstalk_failures=0,
            server_verified_count=4,
            fail_rate=0.0,
            boot_avg_s=1.2,
            boot_p95_s=1.5,
            boot_max_s=1.5,
            step_avg_ms=120.0,
            step_p95_ms=180.0,
            step_degradation_ratio=1.0,
            level_wall_s=4.5,
            orphan_count=0,
            telemetry=probe.TelemetrySummary(swap_delta_mb=20.0),
        ),
        probe.EngineLevelReport(
            contender="cra_mcp_std",
            level=8,
            status="OK",
            requested=8,
            started=8,
            succeeded=8,
            failed=0,
            crashed=0,
            crosstalk_failures=0,
            server_verified_count=8,
            fail_rate=0.0,
            boot_avg_s=1.8,
            boot_p95_s=2.4,
            boot_max_s=2.5,
            step_avg_ms=210.0,
            step_p95_ms=320.0,
            step_degradation_ratio=1.75,
            level_wall_s=7.2,
            orphan_count=0,
            telemetry=probe.TelemetrySummary(swap_delta_mb=320.0),
        ),
        probe.EngineLevelReport(
            contender="cra_mcp_std",
            level=12,
            status="TRIPPED",
            requested=12,
            started=12,
            succeeded=10,
            failed=2,
            crashed=1,
            crosstalk_failures=0,
            server_verified_count=10,
            fail_rate=0.1667,
            boot_avg_s=2.5,
            boot_p95_s=4.1,
            boot_max_s=4.2,
            step_avg_ms=400.0,
            step_p95_ms=700.0,
            step_degradation_ratio=3.33,
            level_wall_s=12.0,
            orphan_count=0,
            telemetry=probe.TelemetrySummary(swap_delta_mb=900.0),
            circuit_breaker_tripped=True,
            tripped_reason="instance_crash(i=3)",
        ),
    ]
    v = probe.summarize_engine_verdict(rows)
    assert v["engine_fair_max"] == 4
    assert v["engine_hard_ceiling"] == 8
    assert v["first_tripped_level"] == 12
    assert v["first_tripped_reason"] == "instance_crash(i=3)"


def test_e2e_dry_check_and_sanitize_outputs(tmp_path: Path) -> None:
    out_dir = tmp_path / "probe_out"
    rc = probe.main(
        [
            "--mode",
            "e2e",
            "--levels",
            "2",
            "--contenders",
            "cra_mcp_std",
            "--dry-check",
            "--out-dir",
            str(out_dir),
        ]
    )
    assert rc == 0
    json_path = out_dir / "concurrency_probe_report.json"
    md_path = out_dir / "concurrency_probe_report.md"
    assert json_path.is_file()
    assert md_path.is_file()

    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["dry_check"] is True
    assert payload["e2e"]["checks"]["tasks_resolved"] == [
        "ardia_01_booking_wizard",
        "xinglan_01_approval_chain",
    ]
    assert payload["gc_final"]["remaining_orphans"] == 0

    san_proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "check-sanitize.py"), "--root", str(out_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert san_proc.returncode == 0, san_proc.stdout + san_proc.stderr


def test_extract_snapshot_ref() -> None:
    pw_snap = (
        '- textbox "Probe input" [ref=e12]\n'
        '- button "Increment counter" [ref=e13]\n'
        '- button "Submit probe" [ref=e14]\n'
    )
    assert probe._extract_snapshot_ref(pw_snap, "Probe input", style="playwright") == "e12"
    assert probe._extract_snapshot_ref(pw_snap, "Increment counter", style="playwright") == "e13"
    assert probe._extract_snapshot_ref(pw_snap, "Submit probe", style="playwright") == "e14"
    assert probe._extract_snapshot_ref(pw_snap, "Missing", style="playwright") is None

    cdt_snap = 'uid=2_9 textbox "Probe input"\nuid=2_10 button "Submit probe"\n'
    assert probe._extract_snapshot_ref(cdt_snap, "Probe input", style="chrome_devtools") == "2_9"
    assert probe._extract_snapshot_ref(cdt_snap, "Submit probe", style="chrome_devtools") == "2_10"


def test_resolve_playwright_mcp_binary_prefers_new_name(tmp_path: Path) -> None:
    bin_dir = tmp_path / "node_modules" / ".bin"
    bin_dir.mkdir(parents=True)
    legacy = bin_dir / "mcp-server-playwright"
    legacy.write_text("#!/bin/sh\n", encoding="utf-8")
    legacy.chmod(0o755)
    assert probe.resolve_playwright_mcp_binary(tmp_path) == legacy

    modern = bin_dir / "playwright-mcp"
    modern.write_text("#!/bin/sh\n", encoding="utf-8")
    modern.chmod(0o755)
    assert probe.resolve_playwright_mcp_binary(tmp_path) == modern


def test_probe_script_itself_passes_sanitize() -> None:
    san_proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "check-sanitize.py"), "--root", str(PROBE_SCRIPT)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert san_proc.returncode == 0, san_proc.stdout + san_proc.stderr


def test_resolve_engine_family_and_shared_family_caps_all_ten_contenders() -> None:
    """Verify prefix/name family mapping and shared engine-family limits across all 10 contenders."""
    import threading
    import time

    from cra_bench.harness.contenders import CONTENDER_SPECS
    from cra_bench.harness.pool import (
        DEFAULT_MAX_FAMILY_SLOTS,
        ParallelPoolRunner,
        resolve_engine_family,
    )
    from cra_bench.models import AllowedCapabilities, RunRecord, TaskSpec

    assert DEFAULT_MAX_FAMILY_SLOTS == {"cra": 4, "egolite": 3, "chromium": 10}
    for cid in ("cra_mcp_std", "cra_mcp_repl", "cra_cli_std", "cra_cli_repl"):
        assert resolve_engine_family(cid) == "cra"
    assert resolve_engine_family("egolite") == "egolite"
    assert resolve_engine_family("ego_custom") == "egolite"
    for cid in ("playwright_mcp_std", "chrome_devtools_mcp_std", "browser_use_mcp_repl", "agent_browser_std", "ardia_repl"):
        assert resolve_engine_family(cid) == "chromium"

    all_ten = probe.resolve_contenders_arg("mixed", mode="e2e")
    assert len(all_ten) == 10
    assert "egolite_repl" in all_ten
    assert {"cra_mcp_std", "cra_mcp_repl", "cra_cli_std", "cra_cli_repl"}.issubset(set(all_ten))

    tasks = [
        TaskSpec(
            task_id=f"mix_t{i}",
            suite="l1a_hard_ui",
            wave="wave_a",
            track="general_web",
            split="dev",
            grading_mode="deterministic",
            allowed_capabilities=AllowedCapabilities(),
            target_app="cra_ui_hell",
            prompt="Execute task",
        )
        for i in range(3)
    ]

    lock = threading.Lock()
    in_flight: dict[str, int] = {"cra": 0, "egolite": 0, "chromium": 0}
    peaks: dict[str, int] = {"cra": 0, "egolite": 0, "chromium": 0}
    total_active = 0
    peak_total = 0

    def _exec(cell: Any) -> RunRecord:
        nonlocal total_active, peak_total
        fam = resolve_engine_family(cell.contender)
        spec = CONTENDER_SPECS[cell.contender]
        with lock:
            total_active += 1
            in_flight[fam] = in_flight.get(fam, 0) + 1
            peak_total = max(peak_total, total_active)
            peaks[fam] = max(peaks.get(fam, 0), in_flight[fam])
        try:
            time.sleep(0.05 if fam in ("cra", "egolite") else 0.025)
        finally:
            with lock:
                total_active -= 1
                in_flight[fam] -= 1
        return RunRecord(
            run_id=f"r-{cell.task.task_id}-{cell.contender}",
            batch_id="bmix",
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
        max_family_slots={"cra": 4, "egolite": 1, "chromium": 10},
        rpm_limit=10_000,
    )
    recs = runner.run_all(tasks, all_ten, _exec, seed=17, enable_backpressure=False)
    assert len(recs) == len(tasks) * len(all_ten)
    assert peaks["cra"] <= 4
    assert peaks["egolite"] <= 1
    assert peaks["chromium"] >= 4
    assert peak_total >= 8
    assert runner.last_run_stats["peak_by_family"]["cra"] <= 4
    assert runner.last_run_stats["peak_by_family"]["egolite"] <= 1


def test_macos_backpressure_defaults_and_yaml_overrides(tmp_path: Path) -> None:
    """Verify tuned macOS backpressure thresholds prevent false throttling and honor YAML overrides."""
    from cra_bench.config import load_bench_config
    from cra_bench.harness.pool import MemoryBackpressureController, SystemSample

    bp = MemoryBackpressureController(drain_probe_hold_s=1.0)
    assert bp.pause_mem_free_pct == pytest.approx(15.0)
    assert bp.resume_mem_free_pct == pytest.approx(20.0)
    assert bp.pause_swap_rate_mb_s == pytest.approx(40.0)
    assert bp.pause_compressed_ratio == pytest.approx(0.42)

    # 18% free RAM, 0 swap rate, 30% compressed ratio -> stays NORMAL (no false throttling)
    for t in (1.0, 2.0, 3.0):
        assert bp.update(SystemSample(t, 36864, 18.0, 10.8, 0.0, 0.0, 0.5), active_workers=10) == "NORMAL"

    # Real pressure: swap growth > 40 MB/s for 2 frames -> PAUSED
    bp.update(SystemSample(4.0, 36864, 24.0, 10.0, 100.0, 48.0, 0.5), active_workers=10)
    bp.update(SystemSample(5.0, 36864, 24.0, 10.0, 160.0, 52.0, 0.5), active_workers=10)
    assert bp.state == "PAUSED"

    # YAML overrides flow cleanly into runtime config
    cfg_file = tmp_path / "bench.local.yaml"
    cfg_file.write_text(
        """
runtime:
  max_family_slots:
    cra: 4
    egolite: 2
    chromium: 9
  pause_mem_free_pct: 14.0
  resume_mem_free_pct: 19.0
  pause_swap_rate_mb_s: 45.0
  pause_compressed_ratio: 0.44
""",
        encoding="utf-8",
    )
    cfg = load_bench_config(repo_root=tmp_path, config_path=cfg_file, env={})
    assert cfg.runtime.max_family_slots == {"cra": 4, "egolite": 2, "chromium": 9}
    bp_custom = MemoryBackpressureController(**cfg.runtime.backpressure_kwargs())
    assert bp_custom.pause_mem_free_pct == pytest.approx(14.0)
    assert bp_custom.resume_mem_free_pct == pytest.approx(19.0)
    assert bp_custom.pause_swap_rate_mb_s == pytest.approx(45.0)
    assert bp_custom.pause_compressed_ratio == pytest.approx(0.44)


def test_allow_same_family_config_suppresses_heterogeneity_warning(tmp_path: Path) -> None:
    """Verify `judge.allow_same_family: true` flows from YAML/config to TieredLLMJudge with 0 warnings."""
    import warnings

    from cra_bench.config import load_bench_config
    from cra_bench.scoring.audit import ThreeColorAuditor
    from cra_bench.scoring.evidence import EvidenceBundler
    from cra_bench.scoring.llm_judge import (
        HeterogeneityWarning,
        JudgeConfig as ScoringJudgeConfig,
        TieredLLMJudge,
    )
    from cra_bench.scoring.verifier import DeterministicVerifier

    cfg_file = tmp_path / "bench.local.yaml"
    cfg_file.write_text(
        """
llm:
  model_id: deepseek-v4-example
judge:
  tier1_base_url: http://127.0.0.1:9999/v1
  tier1_model_id: deepseek-v4-example
  allow_same_family: true
""",
        encoding="utf-8",
    )
    cfg = load_bench_config(repo_root=tmp_path, config_path=cfg_file, env={})
    assert cfg.judge.allow_same_family is True
    assert cfg.judge.allow_same_family_judge is True

    scfg = ScoringJudgeConfig.from_env_and_dict({"judge": cfg.judge.model_dump()}, env={})
    assert scfg.allow_same_family is True
    assert scfg.allow_same_family_judge is True

    # Also verify direct dict with only `allow_same_family: True`
    scfg_short = ScoringJudgeConfig.from_env_and_dict(
        {
            "judge": {
                "tier1_base_url": "http://127.0.0.1:9999/v1",
                "tier1_model_id": "deepseek-v4-example",
                "allow_same_family": True,
                "judge_mode": "full",
            }
        },
        env={},
    )
    assert scfg_short.allow_same_family is True
    assert scfg_short.allow_same_family_judge is True

    def _fake_http(_url: str, _headers: dict[str, str], _payload: dict[str, Any], _timeout: float) -> dict[str, Any]:
        return {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "verdict": "PASS",
                                "cheat_detected": False,
                                "cheat_reason": "",
                                "cheat_type": "none",
                                "failure_category": "none",
                                "confidence": 0.96,
                                "evidence_quotes": ["ok"],
                                "checklist_results": [],
                                "script_agreement": True,
                                "alert_severity": "none",
                            }
                        )
                    }
                }
            ]
        }

    judge = TieredLLMJudge(scfg_short, http_post=_fake_http)
    v_pass = DeterministicVerifier().verify({"type": "normalized_text", "expected": "ok"}, {"final_text": "ok"})
    g_audit = ThreeColorAuditor().audit([{"step": 1, "tool": "page_click", "args": {"ref": "b1"}}])
    bundle = EvidenceBundler().build(
        run_id="r_same_fam",
        task_spec={"task_id": "t_sf", "grading_mode": "deterministic"},
        tool_calls=[],
        track_a_summary={"script_pass": True, "anti_cheat_tier": "green"},
        final_state_evidence={"final_text": "ok"},
    )
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        verdict = judge.evaluate(
            run_id="r_same_fam",
            contender_model="deepseek-v4-example",
            task_spec={"task_id": "t_sf", "grading_mode": "deterministic"},
            verification=v_pass,
            audit=g_audit,
            bundle=bundle,
            turns=6,
            agent_wall_s=15.0,
        )
    assert verdict.verdict == "PASS"
    assert not any(issubclass(w.category, HeterogeneityWarning) for w in caught)


def test_e2e_probe_reports_per_family_peaks_including_egolite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify Curve B `_execute_e2e_level` tracks peak_cra/ego/chromium_in_flight and renders them."""
    import time

    from cra_bench.config import BenchConfig
    from cra_bench.harness.contenders import CONTENDER_SPECS
    from cra_bench.models import AllowedCapabilities, RunRecord, TaskSpec

    def _fake_run_contender_task(**kwargs: Any) -> RunRecord:
        cid = kwargs["contender_id"]
        task = kwargs["task"]
        spec = CONTENDER_SPECS[cid]
        time.sleep(0.05)
        return RunRecord(
            run_id=kwargs["run_id"],
            batch_id=kwargs["batch_id"],
            task_id=task.task_id,
            contender=cid,
            contender_tier=spec.contender_tier,
            seat_type=spec.seat_type,
            harness_mode="native-parity",
            track=task.track,
            wave=task.wave,
            grading_mode=task.grading_mode,
            model_display_name="example-model",
            agent_wall_s=4.0,
            turns=2,
            tool_calls=2,
            tool_errors=0,
            pass_raw=True,
            pass_clean=True,
        )

    monkeypatch.setattr(probe, "run_contender_task", _fake_run_contender_task)
    monkeypatch.setattr(probe, "TargetLauncher", None)

    cfg = BenchConfig()
    cfg.runtime.sandbox_root = str(tmp_path / "sb")
    cfg.runtime.results_dir = str(tmp_path / "runs")
    cfg.runtime.max_family_slots = {"cra": 2, "egolite": 1, "chromium": 4}

    tasks = [
        TaskSpec(
            task_id=f"e2e_t{i}",
            suite="l1a_hard_ui",
            wave="wave_a",
            track="general_web",
            split="dev",
            grading_mode="deterministic",
            allowed_capabilities=AllowedCapabilities(),
            target_app="synthetic_app",
            prompt="Run synthetic probe",
        )
        for i in range(2)
    ]
    contenders = [
        "cra_mcp_std",
        "cra_cli_std",
        "cra_mcp_repl",
        "egolite_repl",
        "playwright_mcp_std",
        "chrome_devtools_mcp_std",
        "agent_browser_std",
    ]
    rep, recs = probe._execute_e2e_level(
        level=7,
        is_baseline=False,
        tasks=tasks,
        contenders=contenders,
        config=cfg,
        repo_root=tmp_path,
        out_dir=tmp_path / "out",
        baseline_records=None,
        breaker=probe.CircuitBreakerConfig(),
        enable_backpressure=False,
        respect_pool_caps=True,
        enable_judge=False,
        seed=42,
    )
    assert len(recs) == len(tasks) * len(contenders)
    assert rep.peak_cra_in_flight >= 1
    assert rep.peak_cra_in_flight <= 2
    assert rep.peak_ego_in_flight == 1
    assert rep.peak_chromium_in_flight >= 2
    assert rep.peak_chromium_in_flight <= 4
    assert rep.peak_by_family["cra"] == rep.peak_cra_in_flight
    assert rep.peak_by_family["egolite"] == rep.peak_ego_in_flight
    assert rep.peak_by_family["chromium"] == rep.peak_chromium_in_flight

    md = probe.render_markdown_report(
        {
            "generated_at_utc": "2026-01-01T00:00:00Z",
            "host": {"platform": "darwin", "cpu_count": 16, "total_ram_gb": 32.0},
            "dry_check": False,
            "e2e": {
                "model_display_name": "example-model",
                "levels_requested": [7],
                "contenders": contenders,
                "levels": [probe.asdict(rep)],
                "verdict": probe.classify_e2e_verdict([rep]),
            },
        }
    )
    assert "Peak Cra | Peak Ego | Peak Chromium" in md
