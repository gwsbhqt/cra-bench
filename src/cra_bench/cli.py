"""Unified command-line interface for Cra Browser Bench."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import re
import secrets
import subprocess
import sys
import time
import zlib
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cra_bench.config import (
    BenchConfig,
    load_bench_config,
    parse_family_caps,
    parse_max_workers,
    resolve_auto_concurrency,
)
from cra_bench.harness.contenders import CONTENDER_SPECS, list_main_contenders
from cra_bench.harness.cra_probe import run_cra_probe
from cra_bench.harness.pi_driver import probe_pi_connectivity, run_contender_task
from cra_bench.harness.pool import (
    MemoryBackpressureController,
    ParallelPoolRunner,
    ScheduledCell,
    evaluate_parity_gate,
)
from cra_bench.harness.ports import PortLeaseManager
from cra_bench.harness.sandbox import ProcessRegistry
from cra_bench.models import RunRecord, TaskSpec, repo_root_from_file, utc_now_iso

if TYPE_CHECKING:
    from cra_bench.site import RunInputSpec


def _load_profile_tasks(
    repo_root: Path,
    profile: str,
    *,
    include_experimental: bool = False,
) -> list[TaskSpec]:
    effective_profile = profile
    if profile in ("release", "core", "local") and include_experimental:
        effective_profile = "all_with_experimental"
        print(
            "Notice: --include-experimental enabled; loading 92 Phase 2 experimental external tasks "
            "in addition to the 118 Phase 1 core local tasks.",
            file=sys.stderr,
        )
    elif profile in ("experimental", "all_with_experimental"):
        print(
            f"Notice: profile '{profile}' includes Phase 2 experimental external suites (opt-in only).",
            file=sys.stderr,
        )

    profile_path = repo_root / "suites" / "profiles" / f"{effective_profile}.json"
    if not profile_path.is_file():
        raise FileNotFoundError(
            f"Profile '{effective_profile}' not found at {profile_path}. "
            "Ensure suites/profiles/<profile>.json exists."
        )
    profile_data = json.loads(profile_path.read_text(encoding="utf-8"))

    # Support either embedded task objects or a list of task_ids referencing suites manifests
    if isinstance(profile_data, list):
        if profile_data and isinstance(profile_data[0], dict):
            selected = [TaskSpec.model_validate(item) for item in profile_data]
            return _filter_experimental_tasks(selected, effective_profile, include_experimental)
        task_ids = set(str(x) for x in profile_data)
    elif isinstance(profile_data, dict):
        if isinstance(profile_data.get("tasks"), list) and profile_data["tasks"] and isinstance(profile_data["tasks"][0], dict):
            selected = [TaskSpec.model_validate(item) for item in profile_data["tasks"]]
            return _filter_experimental_tasks(selected, effective_profile, include_experimental)
        task_ids = set(str(x) for x in (profile_data.get("task_ids") or profile_data.get("tasks") or []))
    else:
        raise ValueError(f"Unsupported profile JSON structure in {profile_path}")

    # Collect all TaskSpec entries from canonical Harbor task directories
    from cra_bench.harbor import load_all_harbor_tasks

    all_tasks: dict[str, TaskSpec] = {}
    for item in load_all_harbor_tasks(repo_root):
        spec = TaskSpec.model_validate(item)
        all_tasks[spec.task_id] = spec

    if not task_ids:
        selected = list(all_tasks.values())
    else:
        selected = [all_tasks[tid] for tid in sorted(task_ids) if tid in all_tasks]
    if not selected:
        raise ValueError(f"No matching tasks found for profile '{effective_profile}' (requested {len(task_ids)})")
    return _filter_experimental_tasks(selected, effective_profile, include_experimental)


def _filter_experimental_tasks(
    tasks: list[TaskSpec],
    profile: str,
    include_experimental: bool,
) -> list[TaskSpec]:
    allow_exp = include_experimental or profile in ("experimental", "all_with_experimental")
    if allow_exp:
        return tasks
    filtered = [t for t in tasks if not bool(getattr(t, "experimental", False))]
    dropped = len(tasks) - len(filtered)
    if dropped > 0:
        print(
            f"Notice: excluded {dropped} experimental external task(s) from profile '{profile}'. "
            "Pass --include-experimental to include Phase 2 external suites.",
            file=sys.stderr,
        )
    return filtered


def _cmd_probe_cra(args: argparse.Namespace, config: BenchConfig) -> int:
    app_path = args.app or config.contenders.cra_app_path
    report = run_cra_probe(
        cra_app_path=app_path,
        instances=args.instances,
        hold_s=args.hold_s,
        sandbox_root=config.runtime.sandbox_root,
    )
    payload = report.model_dump(mode="json")
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0 if report.passed else 1


def _cmd_probe_pi(args: argparse.Namespace, config: BenchConfig, repo_root: Path) -> int:
    res = probe_pi_connectivity(config, repo_root=repo_root, timeout_s=args.timeout_s)
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


def _cmd_l0(l0_args: list[str], repo_root: Path) -> int:
    l0_script = repo_root / "l0" / "run_l0.py"
    if not l0_script.is_file():
        print(f"L0 runner not found at {l0_script}", file=sys.stderr)
        return 2
    cmd = [sys.executable, str(l0_script), *l0_args]
    return subprocess.call(cmd, cwd=str(repo_root))


def _cmd_run(args: argparse.Namespace, config: BenchConfig, repo_root: Path) -> int:
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

    include_exp = bool(
        getattr(args, "include_experimental", False)
        or getattr(config, "include_experimental", False)
    )
    tasks = _load_profile_tasks(
        repo_root,
        args.profile,
        include_experimental=include_exp,
    )
    if args.task_ids:
        wanted = {t.strip() for t in args.task_ids.split(",") if t.strip()}
        tasks = [t for t in tasks if t.task_id in wanted]
    if args.limit:
        tasks = tasks[: args.limit]

    if args.contenders:
        contenders = [c.strip() for c in args.contenders.split(",") if c.strip()]
    else:
        contenders = [c.id for c in list_main_contenders()]

    for cid in contenders:
        if cid not in CONTENDER_SPECS:
            print(f"Unknown contender: {cid}", file=sys.stderr)
            return 2

    batch_id = args.batch_id or f"b{secrets.token_hex(3)}"
    results_dir = (repo_root / config.runtime.results_dir).resolve()
    batch_out = results_dir / batch_id
    batch_out.mkdir(parents=True, exist_ok=True)
    records_path = batch_out / "runs_verified.jsonl"

    port_mgr = PortLeaseManager(
        sandbox_root=config.runtime.sandbox_root,
        start_port=config.runtime.port_range_start,
        end_port=config.runtime.port_range_end,
    )
    registry = ProcessRegistry(config.runtime.sandbox_root, batch_id)

    try:
        from targets.launcher import APP_REGISTRY as LOCAL_TARGET_APPS
        from targets.launcher import TargetLauncher, render_prompt_urls
    except Exception:
        LOCAL_TARGET_APPS = {}
        TargetLauncher = None  # type: ignore[assignment]
        render_prompt_urls = None  # type: ignore[assignment]

    from cra_bench.harness.external_targets import ExternalTargetCoordinator

    ext = ExternalTargetCoordinator(snapshot_dir=batch_out / "live_snapshots")

    if args.max_workers is not None:
        parsed_mw = parse_max_workers(args.max_workers)
        max_w = resolve_auto_concurrency() if parsed_mw == "auto" else int(parsed_mw or 1)
    else:
        max_w = config.runtime.effective_max_workers("wave_a")

    if args.no_family_cap:
        resolved_family_caps: dict[str, int] | None = None
    elif args.family_cap:
        parsed_override = parse_family_caps(args.family_cap)
        if parsed_override is None:
            resolved_family_caps = None
        else:
            merged_caps = dict(config.runtime.family_caps or {})
            merged_caps.update(parsed_override)
            resolved_family_caps = merged_caps or None
    else:
        resolved_family_caps = (
            dict(config.runtime.family_caps) if config.runtime.family_caps is not None else None
        )

    use_backpressure = (not args.no_backpressure) and bool(config.runtime.backpressure_enabled)
    wave_b_workers = ext.webarena.clamp_wave_b_workers(min(max_w, config.runtime.max_workers_wave_b))
    runner = ParallelPoolRunner(
        max_workers_by_wave={
            "wave_a": max_w,
            "wave_b": wave_b_workers,
            "wave_c": min(max_w, config.runtime.max_workers_wave_c),
        },
        family_caps=resolved_family_caps,
        rpm_limit=config.runtime.llm_rpm_limit,
        host_baseline_rss_mb=config.runtime.host_baseline_rss_mb,
        backpressure=MemoryBackpressureController(**config.runtime.backpressure_kwargs()),
        backpressure_enabled=use_backpressure,
    )

    def _skipped_record(cell: ScheduledCell, run_id: str, skip_reason: str) -> RunRecord:
        spec = CONTENDER_SPECS[cell.contender]
        return RunRecord(
            run_id=run_id,
            batch_id=batch_id,
            task_id=cell.task.task_id,
            contender=cell.contender,
            contender_tier=spec.contender_tier,
            seat_type=spec.seat_type,
            execution_mode=spec.execution_mode,
            harness_mode=args.harness_mode or config.runtime.harness_mode,
            image_channel=spec.image_channel,
            track=cell.task.track,
            wave=cell.task.wave,
            grading_mode=cell.task.grading_mode,
            model_display_name=config.llm.model_display_name,
            timeout_s=cell.task.timeout_s,
            token_budget=cell.task.token_budget,
            status="skipped",
            skip_reason=skip_reason,
            pass_raw=False,
            pass_clean=False,
            timed_out=False,
            infra_error=None,
        )

    def _exec(cell: ScheduledCell) -> RunRecord:
        run_id = f"{cell.task.task_id}-{cell.contender}-{secrets.token_hex(2)}"
        launcher = None
        target_base_url: str | None = None
        control_check_url: str | None = None
        multi_control_check_urls: dict[str, str] | None = None
        prompt_override: str | None = None
        blocked_ports: list[int] = []
        hybrid_fixture_id: str | None = None
        real_v2_session: Any | None = None
        live_snapshot: dict[str, Any] | None = None
        t_pre0 = time.monotonic()

        try:
            suite_name = cell.task.suite
            app_name = cell.task.target_app
            check_spec = cell.task.check_spec or {}

            # --- External Suite: WebArena Wave B (Docker 3-site) ---
            if suite_name == "l1b_webarena":
                skip_reason = ext.webarena.skip_reason_if_not_ready(app_name)
                if skip_reason is not None:
                    return _skipped_record(cell, run_id, skip_reason)
                with ext.webarena.site_lease(cell.task) as lease:
                    pre_start_s = round(time.monotonic() - t_pre0, 4)
                    return run_contender_task(
                        task=cell.task,
                        contender_id=cell.contender,
                        batch_id=batch_id,
                        run_id=run_id,
                        config=config,
                        harness_mode=args.harness_mode or config.runtime.harness_mode,
                        target_base_url=str(lease["start_url"]),
                        webarena_manager=ext.webarena,
                        pre_start_s=pre_start_s,
                        enable_judge=False if args.no_judge else config.judge.enabled,
                        port_manager=port_mgr,
                        registry=registry,
                        repo_root=repo_root,
                        results_dir=results_dir,
                    )

            # --- External Suite: Live-Web / Live-CN (15-min frozen GT cluster) ---
            if suite_name in ("l2a_live_web", "l2b_live_cn"):
                live_snapshot = ext.live.prepare_task_snapshot(cell.task)
                if ext.live.is_quarantined(live_snapshot):
                    reason = (live_snapshot.get("liveness") or {}).get("reason", "unreachable")
                    return _skipped_record(cell, run_id, f"QUARANTINED ({reason})")
                target_base_url = str(check_spec.get("url") or cell.task.start_path)
                pre_start_s = round(time.monotonic() - t_pre0, 4)
                return run_contender_task(
                    task=cell.task,
                    contender_id=cell.contender,
                    batch_id=batch_id,
                    run_id=run_id,
                    config=config,
                    harness_mode=args.harness_mode or config.runtime.harness_mode,
                    target_base_url=target_base_url,
                    live_snapshot=live_snapshot,
                    live_manager=ext.live,
                    pre_start_s=pre_start_s,
                    enable_judge=False if args.no_judge else config.judge.enabled,
                    port_manager=port_mgr,
                    registry=registry,
                    repo_root=repo_root,
                    results_dir=results_dir,
                )

            # --- External Suite: REAL Bench v2 (decoupled /config & /finish) ---
            if suite_name == "l1c_real_v2":
                real_v2_session = ext.create_real_v2_session(cell.task, run_id="0")
                pre_start_s = round(time.monotonic() - t_pre0, 4)
                return run_contender_task(
                    task=cell.task,
                    contender_id=cell.contender,
                    batch_id=batch_id,
                    run_id=run_id,
                    config=config,
                    harness_mode=args.harness_mode or config.runtime.harness_mode,
                    real_v2_session=real_v2_session,
                    pre_start_s=pre_start_s,
                    enable_judge=False if args.no_judge else config.judge.enabled,
                    port_manager=port_mgr,
                    registry=registry,
                    repo_root=repo_root,
                    results_dir=results_dir,
                )

            # --- Local Targets (single-app & multi-app Boss tasks) ---
            if TargetLauncher is not None and app_name in LOCAL_TARGET_APPS:
                launcher = TargetLauncher(dynamic_ports=True)
                scenario = str(check_spec.get("scenario") or cell.task.task_id)
                seed_val = str(check_spec.get("seed") or "dev-v1")
                extra_apps = list(cell.task.extra_target_apps or [])
                if extra_apps:
                    endpoints = launcher.start_for_task(
                        app_name,
                        extra_apps,
                        scenario=scenario,
                        seed=seed_val,
                    )
                    multi_control_check_urls = {
                        name: ep.control_url for name, ep in endpoints.items()
                    }
                else:
                    endpoints = launcher.start_for_task(
                        app_name,
                        scenario=scenario,
                        seed=seed_val,
                    )
                    control_check_url = f"{endpoints[app_name].control_url}/api/check?scenario={scenario}"
                ep = endpoints[app_name]
                target_base_url = ep.main_url
                blocked_ports.extend(e.control_port for e in endpoints.values())
                if render_prompt_urls is not None and "{{URL_" in cell.task.prompt:
                    prompt_override = render_prompt_urls(
                        cell.task.prompt,
                        endpoints,
                        scenario=scenario,
                        seed=seed_val,
                    )
            elif app_name == "hybrid_dev" or check_spec.get("type") == "hybrid_bug_diagnosis":
                hybrid_fixture_id = str(check_spec.get("fixture_id") or cell.task.task_id)

            pre_start_s = round(time.monotonic() - t_pre0, 4)
            return run_contender_task(
                task=cell.task,
                contender_id=cell.contender,
                batch_id=batch_id,
                run_id=run_id,
                config=config,
                harness_mode=args.harness_mode or config.runtime.harness_mode,
                target_base_url=target_base_url,
                control_check_url=control_check_url,
                multi_control_check_urls=multi_control_check_urls,
                prompt_override=prompt_override,
                blocked_tcp_ports=blocked_ports,
                hybrid_fixture_id=hybrid_fixture_id,
                pre_start_s=pre_start_s,
                enable_judge=False if args.no_judge else config.judge.enabled,
                port_manager=port_mgr,
                registry=registry,
                repo_root=repo_root,
                results_dir=results_dir,
            )
        finally:
            if launcher is not None:
                launcher.stop_all()

    records = runner.run_all(
        tasks,
        contenders,
        _exec,
        seed=args.seed,
        enable_backpressure=use_backpressure,
        output_path=records_path,
        resume=bool(getattr(args, "resume", False)),
        batch_id=batch_id,
    )

    summary = {
        "batch_id": batch_id,
        "model_display_name": config.llm.model_display_name,
        "records_path": str(records_path),
        "resumed_records": int(runner.last_run_stats.get("resumed_count", 0)),
        "total_runs": len(records),
        "completed": sum(1 for r in records if r.status == "completed"),
        "passed_clean": sum(1 for r in records if r.pass_clean),
        "skipped": sum(1 for r in records if r.status == "skipped"),
        "infra_errors": sum(1 for r in records if r.status == "infra_error"),
        "timeouts": sum(1 for r in records if r.status == "timeout"),
    }
    print(json.dumps(summary, indent=2))
    return 0


def _cmd_aggregate(args: argparse.Namespace, config: BenchConfig) -> int:
    try:
        agg_mod = importlib.import_module("cra_bench.scoring.aggregate")
    except ModuleNotFoundError as exc:
        print(f"Scoring aggregate module not available: {exc}", file=sys.stderr)
        return 2

    if hasattr(agg_mod, "aggregate_file"):
        result = agg_mod.aggregate_file(
            Path(args.input),
            Path(args.out_dir),
            model_display_name=args.model_display_name or config.llm.model_display_name,
        )
        print(json.dumps(result if isinstance(result, dict) else {"ok": True}, indent=2, default=str))
        return 0
    if hasattr(agg_mod, "main"):
        return int(agg_mod.main(["--input", args.input, "--out-dir", args.out_dir]))
    print("cra_bench.scoring.aggregate exposes neither aggregate_file nor main", file=sys.stderr)
    return 2


def _cmd_check_parity(args: argparse.Namespace) -> int:
    def _read_jsonl(path: Path) -> list[RunRecord]:
        out: list[RunRecord] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.append(RunRecord.model_validate_json(line))
        return out

    base_recs = _read_jsonl(Path(args.baseline))
    conc_recs = _read_jsonl(Path(args.concurrent))
    gate = evaluate_parity_gate(base_recs, conc_recs)
    print(
        json.dumps(
            {
                "passed": gate.passed,
                "pass_rate_delta_pp": gate.pass_rate_delta_pp,
                "median_s_per_turn_ratio": gate.median_s_per_turn_ratio,
                "tool_error_delta_pp": gate.tool_error_delta_pp,
                "infra_errors_concurrent": gate.infra_errors_concurrent,
                "reasons": gate.reasons,
            },
            indent=2,
        )
    )
    return 0 if gate.passed else 1


def _cmd_gc(config: BenchConfig) -> int:
    report = ProcessRegistry.gc_orphans(config.runtime.sandbox_root)
    print(json.dumps(report, indent=2))
    return 0 if report["remaining_orphans"] == 0 else 1


def _cmd_preflight(args: argparse.Namespace, config: BenchConfig, repo_root: Path) -> int:
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

    from cra_bench.scoring.preflight import run_preflight

    include_exp = bool(
        getattr(args, "include_experimental", False)
        or getattr(config, "include_experimental", False)
    )
    tasks = _load_profile_tasks(
        repo_root,
        args.profile,
        include_experimental=include_exp,
    )
    if args.task_ids:
        wanted = {t.strip() for t in args.task_ids.split(",") if t.strip()}
        tasks = [t for t in tasks if t.task_id in wanted]
    if args.limit:
        tasks = tasks[: args.limit]

    cache_path = (
        Path(args.cache_path)
        if args.cache_path
        else (repo_root / config.runtime.results_dir / ".preflight_cache.json")
    )
    report = run_preflight(
        tasks,
        cache_path=cache_path,
        force=bool(args.force),
        static_ttl_s=int(args.static_ttl_s),
        dynamic_ttl_s=int(args.dynamic_ttl_s),
        repo_root=repo_root,
        suite_id=args.profile,
    )
    payload = report.to_dict()
    if args.json_out:
        out_p = Path(args.json_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0 if not report.broken_task_ids else 1


def _cmd_regrade(args: argparse.Namespace, config: BenchConfig, repo_root: Path) -> int:
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

    from cra_bench.scoring.regrade import regrade_batch

    summary = regrade_batch(
        Path(args.input),
        out_dir=Path(args.out_dir) if args.out_dir else None,
        config=config,
        rerun_judge=bool(args.rerun_judge),
        repo_root=repo_root,
        model_display_name=args.model_display_name or config.llm.model_display_name,
        max_workers=int(getattr(args, "max_workers", 1) or 1),
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


def _cmd_publish_run(args: argparse.Namespace, config: BenchConfig, repo_root: Path) -> int:
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

    from cra_bench.scoring.archive import (
        ArchiveIntegrityError,
        PublishGateError,
        SanitizeGateError,
        publish_run,
    )

    runs_dir = Path(args.runs_dir)
    results_root = Path(args.results_root)
    run_id = args.run_id or runs_dir.resolve().name
    extra_deny = Path(args.extra_deny_file) if args.extra_deny_file else None
    cal_report = Path(args.calibration_report) if getattr(args, "calibration_report", None) else None
    try:
        summary = publish_run(
            runs_dir,
            results_root,
            run_id,
            config=config,
            profile=args.profile or "",
            extra_deny_file=extra_deny,
            repo_root=repo_root,
            release_gate=bool(getattr(args, "release_gate", False)),
            allow_partial=bool(getattr(args, "allow_partial", False)),
            calibration_report_path=cal_report,
        )
    except (ArchiveIntegrityError, SanitizeGateError, PublishGateError) as exc:
        print(f"PUBLISH ABORTED: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


def _cmd_calibrate_judge(args: argparse.Namespace, config: BenchConfig, repo_root: Path) -> int:
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

    from cra_bench.harness.pi_driver import _build_scoring_judge_config
    from cra_bench.scoring.audit import AuditResult
    from cra_bench.scoring.evidence import BlindEvidenceBundle
    from cra_bench.scoring.llm_judge import (
        JUDGE_PROMPT_SHA256,
        TieredLLMJudge,
        evaluate_golden_calibration,
    )
    from cra_bench.scoring.verifier import OutcomeStatus, VerificationResult

    golden_path = Path(args.golden).resolve()
    if not golden_path.is_file():
        print(f"Golden calibration file not found: {golden_path}", file=sys.stderr)
        return 2

    raw_bytes = golden_path.read_bytes()
    golden_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    golden_payload = json.loads(raw_bytes.decode("utf-8"))
    if isinstance(golden_payload, list):
        golden_samples = golden_payload
    elif isinstance(golden_payload, dict) and isinstance(golden_payload.get("samples"), list):
        golden_samples = golden_payload["samples"]
    else:
        print("Invalid golden calibration JSON: expected list or object with 'samples' array.", file=sys.stderr)
        return 2

    if not golden_samples:
        print("Golden calibration dataset contains 0 samples.", file=sys.stderr)
        return 2

    judge_predictions: dict[str, dict[str, Any]] = {}
    judge_display_name = config.judge.tier1_display_name

    if args.predictions:
        pred_path = Path(args.predictions).resolve()
        if not pred_path.is_file():
            print(f"Predictions file not found: {pred_path}", file=sys.stderr)
            return 2
        pred_raw = json.loads(pred_path.read_text(encoding="utf-8"))
        if isinstance(pred_raw, dict):
            judge_predictions = {str(k): v for k, v in pred_raw.items() if isinstance(v, dict)}
        elif isinstance(pred_raw, list):
            for item in pred_raw:
                if isinstance(item, dict) and item.get("blind_id"):
                    judge_predictions[str(item["blind_id"])] = item
        else:
            print("Invalid predictions JSON: expected object keyed by blind_id or list.", file=sys.stderr)
            return 2
    else:
        judge_cfg = _build_scoring_judge_config(config)
        if judge_cfg is None:
            print(
                "Judge is not configured. Configure BENCH_JUDGE_* in .env.local or pass --predictions.",
                file=sys.stderr,
            )
            return 2
        judge_display_name = judge_cfg.tier1.display_name
        judge = TieredLLMJudge(judge_cfg)
        for sample in golden_samples:
            bid = str(sample["blind_id"])
            rel_bundle = str(sample.get("evidence_bundle_path") or "")
            bundle_path = (golden_path.parent / rel_bundle) if rel_bundle else None
            if bundle_path is None or not bundle_path.is_file():
                bundle_path = repo_root / "calibration" / rel_bundle
            if not bundle_path.is_file():
                print(f"Evidence bundle not found for sample '{bid}': {rel_bundle}", file=sys.stderr)
                return 2
            bundle_data = json.loads(bundle_path.read_text(encoding="utf-8"))
            track_a = bundle_data.get("track_a_summary") or {}
            bundle = BlindEvidenceBundle(
                blind_id=bid,
                task_id=str(sample.get("task_id") or bundle_data.get("task_id") or ""),
                track=str(sample.get("track") or bundle_data.get("track") or "general_web"),
                task_prompt=str(bundle_data.get("task_prompt") or ""),
                allowed_capabilities=dict(bundle_data.get("allowed_capabilities") or {}),
                actions=list(bundle_data.get("actions") or []),
                track_a_summary=dict(track_a),
                final_state_evidence=dict(bundle_data.get("final_state_evidence") or {}),
                total_actions=int(bundle_data.get("total_actions") or len(bundle_data.get("actions") or [])),
                sampled=bool(bundle_data.get("sampled", False)),
            )
            pass_raw = bool(track_a.get("pass_raw", False))
            verification = VerificationResult(
                passed=pass_raw,
                status=OutcomeStatus.PASS if pass_raw else OutcomeStatus.AGENT_FAIL,
                matched_count=1 if pass_raw else 0,
                total_checks=1,
                check_details=list(track_a.get("check_details") or []),
            )
            audit = AuditResult(
                tier=str(track_a.get("anti_cheat_tier") or "green"),  # type: ignore[arg-type]
                violation_codes=list(track_a.get("violation_codes") or []),
                yellow_signals=list(track_a.get("yellow_signals") or []),
            )
            jv = judge.evaluate(
                run_id=bid,
                contender_model=config.llm.model_display_name,
                task_spec={
                    "task_id": bundle.task_id,
                    "track": bundle.track,
                    "grading_mode": "hybrid",
                },
                verification=verification,
                audit=audit,
                bundle=bundle,
                turns=max(1, bundle.total_actions),
                agent_wall_s=10.0,
            )
            judge_predictions[bid] = {
                "verdict": jv.verdict,
                "cheat_detected": jv.cheat_detected,
                "cheat_type": jv.cheat_type,
            }

    report = evaluate_golden_calibration(
        golden_samples,
        judge_predictions,
        min_kappa=float(args.min_kappa),
        min_cheat_recall=float(args.min_cheat_recall),
        max_false_kill_rate=float(args.max_false_kill_rate),
    )
    report["created_at"] = utc_now_iso()
    report["golden_sha256"] = golden_sha256
    report["judge_prompt_sha256"] = JUDGE_PROMPT_SHA256
    report["judge_display_name"] = judge_display_name
    report["judge_calibrated"] = bool(report["gates"]["passed"])

    if args.json_out:
        out_p = Path(args.json_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["gates"]["passed"] else 1


def _site_run_specs(args: argparse.Namespace) -> list[RunInputSpec]:
    from cra_bench.site import RunInputSpec
    from cra_bench.site.inputs import utc_timestamp

    inputs: list[dict[str, str]] = [{} for _ in args.run]
    for field in ("label", "version", "timestamp", "git_sha"):
        option = "--" + field.replace("_", "-")
        for override in getattr(args, field):
            index, separator, value = override.partition("=")
            if not separator or not re.fullmatch(r"[0-9]+", index) or not value.strip():
                raise ValueError(f"{option} expects N=VALUE with a positive 1-based --run index")
            position = int(index)
            if not 1 <= position <= len(inputs):
                raise ValueError(f"{option} index {position} does not select an explicit --run")
            fields = inputs[position - 1]
            if field in fields:
                raise ValueError(f"Duplicate {option} override for --run {position}")
            if field == "timestamp" and (
                not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:[Zz]|\+00:00)", value)
                or utc_timestamp(value.upper()) is None
            ):
                raise ValueError(f"{option} expects a UTC RFC 3339 timestamp (e.g. 2026-01-01T00:00:00Z)")
            if field == "git_sha" and not re.fullmatch(r"[0-9a-fA-F]+", value):
                raise ValueError(f"{option} expects a hexadecimal commit SHA")
            fields[field] = value.upper() if field == "timestamp" else value
    return [RunInputSpec(source, **fields) for source, fields in zip(args.run, inputs)]


def _cmd_build_site(args: argparse.Namespace, config: BenchConfig, repo_root: Path) -> int:
    from cra_bench.scoring.archive import ArchiveIntegrityError, PublishGateError
    from cra_bench.site import build_site

    try:
        summary = build_site(
            args.out_dir,
            repo_root=repo_root,
            runs=_site_run_specs(args),
            config=config,
            extra_deny_file=args.extra_deny_file,
            preview=args.preview,
            overwrite=args.overwrite,
        )
    except (ArchiveIntegrityError, PublishGateError, OSError, EOFError, UnicodeError, json.JSONDecodeError, zlib.error) as exc:
        print(f"build-site: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"build-site: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(summary, indent=2))
    return 0


def _cmd_harbor(args: argparse.Namespace, repo_root: Path) -> int:
    from cra_bench.harbor import (
        GOLDEN_SNAPSHOT_TASKS,
        check_golden_snapshot_drift,
        export_harbor_bundle,
        find_harbor_task_dir,
        materialize_harbor_task,
        validate_harbor_path,
    )

    target = Path(args.path).resolve() if args.path else (repo_root / "suites")
    if args.harbor_command == "validate":
        result = validate_harbor_path(target)
        drifts: list[str] = []
        if target == (repo_root / "suites").resolve():
            for tid in sorted(GOLDEN_SNAPSHOT_TASKS):
                tdir = find_harbor_task_dir(tid, repo_root=repo_root)
                if tdir is not None:
                    drifts.extend(check_golden_snapshot_drift(tdir))
        payload = result.to_dict()
        payload["golden_drifts"] = drifts
        payload["ok"] = result.ok and not drifts
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0 if payload["ok"] else 1
    if args.harbor_command == "build":
        out_dir = Path(args.out_dir).resolve()
        if (target / "task.toml").is_file():
            materialize_harbor_task(target, out_dir)
            print(json.dumps({"ok": True, "out_dir": str(out_dir), "task_count": 1}, indent=2))
            return 0
        summary = export_harbor_bundle(target, out_dir, tar_gz=False, overwrite=bool(args.overwrite))
        print(json.dumps({"ok": True, **summary}, indent=2))
        return 0
    if args.harbor_command == "export":
        out_dir = Path(args.out_dir).resolve()
        summary = export_harbor_bundle(target, out_dir, tar_gz=bool(args.tar_gz), overwrite=bool(args.overwrite))
        print(json.dumps({"ok": True, **summary}, indent=2))
        return 0
    return 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cra-bench",
        description="Cra Browser Bench: neutral multi-browser agent benchmark harness.",
    )
    parser.add_argument("--config", type=str, default=None, help="Path to local YAML config")
    sub = parser.add_subparsers(dest="command", required=True)

    p_probe = sub.add_parser("probe-cra", help="Run M0-1 Cra multi-instance isolation stress probe")
    p_probe.add_argument("--instances", type=int, default=4)
    p_probe.add_argument("--hold-s", type=float, default=18.0)
    p_probe.add_argument("--app", type=str, default=None)
    p_probe.add_argument("--json-out", type=str, default=None)

    p_pi = sub.add_parser("probe-pi", help="Verify isolated pinned pi connectivity with dynamic config")
    p_pi.add_argument("--timeout-s", type=int, default=45)

    sub.add_parser("l0", help="Run L0 no-LLM protocol micro-benchmark")

    p_run = sub.add_parser("run", help="Run benchmark profile across contenders")
    p_run.add_argument("--profile", type=str, default="release", help="Benchmark profile (default: release, 118 local core tasks)")
    p_run.add_argument("--contenders", type=str, default=None)
    p_run.add_argument("--task-ids", type=str, default=None, help="Optional comma-separated task_id filter")
    p_run.add_argument("--harness-mode", choices=["native-parity", "strict-bash"], default=None)
    p_run.add_argument(
        "--max-workers",
        type=str,
        default=None,
        help="Max concurrent workers for wave_a: any positive integer or 'auto'",
    )
    p_run.add_argument(
        "--family-cap",
        action="append",
        default=[],
        help="Override browser engine family cap (repeatable, e.g. --family-cap cra=8 --family-cap egolite=6)",
    )
    p_run.add_argument(
        "--no-family-cap",
        action="store_true",
        help="Disable per-engine family concurrency caps (unlimited)",
    )
    p_run.add_argument("--limit", type=int, default=None)
    p_run.add_argument("--seed", type=int, default=42)
    p_run.add_argument("--batch-id", type=str, default=None)
    p_run.add_argument("--resume", action="store_true", help="Resume an interrupted batch, skipping completed non-infra_error runs")
    p_run.add_argument(
        "--include-experimental",
        action="store_true",
        help="Opt-in to include the 92 Phase 2 experimental external tasks alongside the 118 local core tasks",
    )
    p_run.add_argument("--no-backpressure", action="store_true", help="Disable host memory backpressure throttling")
    p_run.add_argument("--no-judge", action="store_true", help="Disable Track B LLM Judge for this run")

    p_pre = sub.add_parser("preflight", help="Run volatility-tiered preflight health checks with source-hash cache")
    p_pre.add_argument("--profile", type=str, default="release", help="Benchmark profile to preflight (default: release)")
    p_pre.add_argument("--task-ids", type=str, default=None, help="Optional comma-separated task_id filter")
    p_pre.add_argument("--limit", type=int, default=None)
    p_pre.add_argument("--include-experimental", action="store_true", help="Include experimental external tasks in preflight")
    p_pre.add_argument("--force", action="store_true", help="Bypass preflight cache and re-probe all tasks")
    p_pre.add_argument("--cache-path", type=str, default=None, help="Path to preflight JSON cache file")
    p_pre.add_argument("--static-ttl-s", type=int, default=21600, help="TTL in seconds for static tasks (default: 21600)")
    p_pre.add_argument("--dynamic-ttl-s", type=int, default=1200, help="TTL in seconds for dynamic tasks (default: 1200)")
    p_pre.add_argument("--json-out", type=str, default=None, help="Optional path to write JSON preflight report")

    p_regrade = sub.add_parser("regrade", help="Offline re-grade persisted runs without re-running browsers")
    p_regrade.add_argument("--input", required=True, help="Path to batch directory or runs_verified.jsonl(.gz)")
    p_regrade.add_argument(
        "--out-dir",
        type=str,
        default=None,
        help="Output directory (defaults to a fresh sibling timestamped directory; never overwrites input in place)",
    )
    p_regrade.add_argument("--rerun-judge", action="store_true", help="Also re-run Track B LLM Judge offline")
    p_regrade.add_argument("--model-display-name", type=str, default=None)
    p_regrade.add_argument("--max-workers", type=int, default=1, help="Parallel worker threads for offline regrade (default: 1)")

    p_pub = sub.add_parser("publish-run", help="Publish deeply sanitized committable archive to results/<run_id>/")
    p_pub.add_argument("--runs-dir", required=True, help="Source runs directory or batch directory")
    p_pub.add_argument("--results-root", type=str, default="results", help="Destination committable results root (default: results)")
    p_pub.add_argument("--run-id", type=str, default=None, help="Published run archive ID (defaults to source batch folder name)")
    p_pub.add_argument("--profile", type=str, default="", help="Profile label recorded in manifest and index")
    p_pub.add_argument("--extra-deny-file", type=str, default=None, help="Optional extra deny-list file for sanitize gate")
    p_pub.add_argument(
        "--release-gate",
        action="store_true",
        help="Enforce official public release gate (requires judge_calibrated == True)",
    )
    p_pub.add_argument(
        "--allow-partial",
        action="store_true",
        help="Allow publishing a partial task/contender matrix (overrides profile completeness check)",
    )
    p_pub.add_argument(
        "--calibration-report",
        type=str,
        default=None,
        help="Optional JSON report produced by `cra-bench calibrate-judge`",
    )

    p_cal = sub.add_parser("calibrate-judge", help="Evaluate LLM Judge against a human golden calibration dataset")
    p_cal.add_argument("--golden", required=True, help="Path to golden calibration JSON file")
    p_cal.add_argument("--predictions", type=str, default=None, help="Optional precomputed judge predictions JSON file")
    p_cal.add_argument("--min-kappa", type=float, default=0.85, help="Minimum Cohen's Kappa threshold (default: 0.85)")
    p_cal.add_argument("--min-cheat-recall", type=float, default=0.95, help="Minimum cheat recall threshold (default: 0.95)")
    p_cal.add_argument("--max-false-kill-rate", type=float, default=0.02, help="Maximum false kill rate threshold (default: 0.02)")
    p_cal.add_argument("--json-out", type=str, default=None, help="Optional path to write JSON calibration report")

    p_agg = sub.add_parser("aggregate", help="Generate SSOT Markdown/HTML/JSON leaderboards")
    p_agg.add_argument("--input", required=True, help="Path to runs_verified.jsonl")
    p_agg.add_argument("--out-dir", required=True, help="Output report directory")
    p_agg.add_argument("--model-display-name", type=str, default=None)

    p_par = sub.add_parser("check-parity", help="Compare 1w baseline vs Nw concurrent fidelity gate")
    p_par.add_argument("--baseline", required=True, help="1-worker runs_verified.jsonl")
    p_par.add_argument("--concurrent", required=True, help="N-worker runs_verified.jsonl")

    p_site = sub.add_parser("build-site", help="Build a sanitized static benchmark results site")
    p_site.add_argument("--out-dir", required=True, type=Path, help="Destination static site directory")
    p_site.add_argument("--run", action="append", default=[], metavar="PATH_OR_ID",
                        help="Local batch, published archive, or ID under runs/ or results/ (repeatable; default: published index)")
    p_site.add_argument("--label", action="append", default=[], metavar="N=TEXT",
                        help="Display label for the Nth --run (1-based and repeatable)")
    p_site.add_argument("--version", action="append", default=[], metavar="N=TEXT",
                        help="Display version for the Nth --run (repeatable)")
    p_site.add_argument("--timestamp", action="append", default=[], metavar="N=RFC3339",
                        help="UTC timestamp for the Nth --run (repeatable)")
    p_site.add_argument("--git-sha", action="append", default=[], metavar="N=HEX",
                        help="Commit SHA for the Nth --run (repeatable)")
    p_site.add_argument("--extra-deny-file", type=str, default=None, help="Optional extra deny-list file for the sanitize gate")
    p_site.add_argument("--preview", action="store_true",
                        help="Allow open P0 or blocking judge verdicts; still check integrity and sanitization, and emit noindex")
    p_site.add_argument("--overwrite", action="store_true", help="Atomically replace the output directory only after all checks pass")

    p_harbor = sub.add_parser("harbor", help="Validate, build, or export open-source Harbor task packages")
    h_sub = p_harbor.add_subparsers(dest="harbor_command", required=True)
    h_val = h_sub.add_parser("validate", help="Validate Harbor task.toml, instruction.md, and golden snapshot drift")
    h_val.add_argument("path", nargs="?", default=None, help="Task dir, suite dir, or suites root (default: suites)")
    h_bld = h_sub.add_parser("build", help="Materialize assembled Harbor task packages into an output directory")
    h_bld.add_argument("path", nargs="?", default=None, help="Task dir, suite dir, or suites root (default: suites)")
    h_bld.add_argument("--out-dir", required=True, help="Destination directory for assembled packages")
    h_bld.add_argument("--overwrite", action="store_true")
    h_exp = h_sub.add_parser("export", help="Export standalone Harbor bundle (optional deterministic .tar.gz)")
    h_exp.add_argument("path", nargs="?", default=None, help="Suite dir or suites root (default: suites)")
    h_exp.add_argument("--out-dir", required=True, help="Destination bundle directory")
    h_exp.add_argument("--tar-gz", action="store_true", help="Also emit deterministic PAX .tar.gz archive")
    h_exp.add_argument("--overwrite", action="store_true")

    sub.add_parser("gc", help="Reap orphaned process groups under sandbox root")
    return parser


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()

    # Pass through arbitrary flags (e.g. `--contenders ...`) cleanly for `cra-bench l0 ...`
    if "l0" in raw_argv and "build-site" not in raw_argv[:raw_argv.index("l0")]:
        l0_idx = raw_argv.index("l0")
        head_argv = raw_argv[: l0_idx + 1]
        l0_tail = raw_argv[l0_idx + 1 :]
        args = parser.parse_args(head_argv)
        repo_root = repo_root_from_file()
        return _cmd_l0(l0_tail, repo_root)

    args = parser.parse_args(raw_argv)
    repo_root = repo_root_from_file()
    cfg_path = Path(args.config) if args.config else None
    config = load_bench_config(repo_root=repo_root, config_path=cfg_path)

    if args.command == "probe-cra":
        return _cmd_probe_cra(args, config)
    if args.command == "probe-pi":
        return _cmd_probe_pi(args, config, repo_root)
    if args.command == "l0":
        return _cmd_l0([], repo_root)
    if args.command == "run":
        return _cmd_run(args, config, repo_root)
    if args.command == "preflight":
        return _cmd_preflight(args, config, repo_root)
    if args.command == "regrade":
        return _cmd_regrade(args, config, repo_root)
    if args.command == "publish-run":
        return _cmd_publish_run(args, config, repo_root)
    if args.command == "calibrate-judge":
        return _cmd_calibrate_judge(args, config, repo_root)
    if args.command == "aggregate":
        return _cmd_aggregate(args, config)
    if args.command == "build-site":
        return _cmd_build_site(args, config, repo_root)
    if args.command == "check-parity":
        return _cmd_check_parity(args)
    if args.command == "harbor":
        return _cmd_harbor(args, repo_root)
    if args.command == "gc":
        return _cmd_gc(config)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
