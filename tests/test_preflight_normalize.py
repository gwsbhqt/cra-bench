"""Tests for TruthExtractionError, volatility-tiered preflight cache, and normalization."""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

import pytest

from cra_bench.harness.external_targets import (
    LiveClusterManager,
    RealV2Session,
    TruthExtractionError as ExtTruthExtractionError,
    WebArenaWaveManager,
)
from cra_bench.scoring.normalize import (
    normalize_shortcut,
    normalize_text,
    normalize_tokens,
)
from cra_bench.scoring.preflight import (
    DYNAMIC_TTL_S,
    STATIC_TTL_S,
    PreflightRunner,
    PreflightTaskResult,
    compute_host_hash,
    resolve_volatility,
    run_preflight,
)
from cra_bench.scoring.verifier import DeterministicVerifier, OutcomeStatus
from suites.l2_live.gt_snapshot import (
    LiveGroundTruthSnapshotter,
    TruthExtractionError,
    extract_dynamic_ground_truth,
    load_live_tasks,
)


# ---------------------------------------------------------------------------
# 1. TruthExtractionError & no silent empty-set pass
# ---------------------------------------------------------------------------


def test_truth_extraction_error_exported_and_consistent() -> None:
    assert ExtTruthExtractionError is TruthExtractionError
    assert issubclass(TruthExtractionError, RuntimeError)


@pytest.mark.parametrize(
    ("task", "html", "fetcher"),
    [
        (
            {"check_spec": {"extractor_id": "html_anchors", "extractor_params": {"expected_tokens": ["Foo"]}}},
            "   ",
            None,
        ),
        (
            {"check_spec": {"extractor_id": "html_anchors", "extractor_params": {"expected_tokens": []}}},
            "<html><body>Hello</body></html>",
            None,
        ),
        (
            {"check_spec": {"extractor_id": "html_anchors", "extractor_params": {"expected_tokens": ["MissingToken"]}}},
            "<html><body>PresentToken</body></html>",
            None,
        ),
        (
            {"check_spec": {"extractor_id": "github_latest_release", "extractor_params": {"repo": "org/repo"}}},
            "<html><body>No release tag link here</body></html>",
            None,
        ),
        (
            {"check_spec": {"extractor_id": "arxiv_recent_top", "extractor_params": {"category": "cs.AI"}}},
            "<html><body>arXiv:2612.12345 without title block</body></html>",
            None,
        ),
        (
            {"check_spec": {"extractor_id": "hackernews_top"}},
            "<html><body>No story rows</body></html>",
            None,
        ),
        (
            {"check_spec": {"extractor_id": "rust_latest_release"}},
            "<html><body>Rust page drifted</body></html>",
            None,
        ),
        (
            {"check_spec": {"extractor_id": "python_downloads_latest"}},
            "<html><body>No download button</body></html>",
            None,
        ),
        (
            {"check_spec": {"extractor_id": "go_latest_release"}},
            "<html><body>No go version</body></html>",
            None,
        ),
        (
            {"check_spec": {"extractor_id": "python_docs_version"}},
            "<html><title>Docs</title></html>",
            None,
        ),
        (
            {"check_spec": {"extractor_id": "pypi_json", "extractor_params": {"package": "demo"}}},
            "<html><body>demo 1.2.3</body></html>",
            lambda _url: (503, "unavailable"),
        ),
        (
            {"check_spec": {"extractor_id": "pypi_json", "extractor_params": {"package": "demo"}}},
            "<html><body>demo 1.2.3</body></html>",
            lambda _url: (200, json.dumps({"info": {}})),
        ),
        (
            {"check_spec": {"extractor_id": "nodejs_lts"}},
            "<html><body>v22.0.0</body></html>",
            lambda _url: (200, json.dumps([{"version": "v23.0.0", "lts": False}])),
        ),
        (
            {"check_spec": {"extractor_id": "nonexistent_extractor"}},
            "<html><body>ok</body></html>",
            None,
        ),
    ],
)
def test_extractors_raise_truth_extraction_error_on_empty_or_drift(
    task: dict[str, Any],
    html: str,
    fetcher: Any,
) -> None:
    with pytest.raises(TruthExtractionError):
        extract_dynamic_ground_truth(task, html, http_fetcher=fetcher)


def test_capture_and_eval_mark_task_broken_and_refuse_empty_set_pass(tmp_path: Path) -> None:
    def _drift_fetcher(_url: str) -> tuple[int, str]:
        return 200, "<html><body>Rust releases page with layout drift</body></html>"

    mgr = LiveClusterManager(tmp_path / "snaps", http_fetcher=_drift_fetcher)
    task = {
        "task_id": "drift_rust",
        "suite": "l2a_live_web",
        "start_path": "https://example.org/rust",
        "check_spec": {
            "type": "l2_gt_snapshot",
            "url": "https://example.org/rust",
            "extractor_id": "rust_latest_release",
            "required_anchors": ["Rust"],
        },
    }
    snap = mgr.prepare_task_snapshot(task)
    assert snap["status"] == "TASK_BROKEN"
    assert snap["ground_truth"] is None
    assert mgr.is_task_broken(snap) is True
    assert mgr.is_quarantined(snap) is True  # backward-compatible denominator exclusion

    eval_broken = mgr.evaluate_live_answer(task, "Rust 1.99.0", snapshot=snap)
    assert eval_broken["ok"] is False
    assert eval_broken["status"] == "TASK_BROKEN"
    assert eval_broken["excluded_from_denominator"] is True

    # Direct empty must_include snapshot must NEVER pass silently
    empty_gt_snap = {
        "status": "OK",
        "ground_truth": {"must_include": []},
        "ground_truth_sha256": "abc",
    }
    eval_empty = LiveGroundTruthSnapshotter.evaluate_answer_against_snapshot(
        task,
        "anything",
        empty_gt_snap,
    )
    assert eval_empty["ok"] is False
    assert eval_empty["status"] == "TASK_BROKEN"
    assert eval_empty["excluded_from_denominator"] is True

    # freeze_snapshot with empty extracted_truth must mark TASK_BROKEN
    snapper = LiveGroundTruthSnapshotter(
        tmp_path / "snaps2",
        http_fetcher=lambda _u: (200, "<html><body>Hello</body></html>"),
    )
    empty_snap = snapper.freeze_snapshot("empty_gt", "https://example.org/ok", {})
    assert empty_snap["status"] == "TASK_BROKEN"
    assert empty_snap["ground_truth"] is None


def test_verifier_refuses_empty_set_match_and_handles_task_broken() -> None:
    verifier = DeterministicVerifier()
    res_empty = verifier.verify(
        {"type": "set_match", "expected": [], "allow_extra": True},
        {"final_text": "foo\nbar"},
    )
    assert res_empty.passed is False
    assert res_empty.status == OutcomeStatus.AGENT_FAIL
    assert res_empty.check_details[0]["expected"] == []

    res_broken = verifier.verify(
        {"type": "normalized_text", "expected": "hello"},
        {"status": "TASK_BROKEN", "error": "TruthExtractionError: drifted"},
    )
    assert res_broken.passed is False
    assert res_broken.status == OutcomeStatus.TASK_BROKEN


def test_external_target_adapters_surface_task_broken_not_agent_fail() -> None:
    class _BrokenRealAdapter:
        def get_app_base_url(self, _slug: str, task: Any = None) -> str:
            return "http://127.0.0.1:1"

        def build_config_url(self, *_a: Any, **_kw: Any) -> str:
            return "http://127.0.0.1:1/config"

        def build_finish_url(self, *_a: Any, **_kw: Any) -> str:
            return "http://127.0.0.1:1/finish"

        def evaluate_finish_payload(self, _task: Any, _payload: Any) -> dict[str, Any]:
            raise RuntimeError("evaluator boom")

    session = RealV2Session(
        {"task_id": "rv2_1", "target_app": "real_v2_demo", "check_spec": {}},
        adapter=_BrokenRealAdapter(),  # type: ignore[arg-type]
    )
    with pytest.raises(TruthExtractionError):
        session.evaluate({})

    class _BrokenWaAdapter:
        def evaluate_submission(self, *_a: Any, **_kw: Any) -> dict[str, Any]:
            raise RuntimeError("wa evaluator boom")

    wa_mgr = WebArenaWaveManager(adapter=_BrokenWaAdapter())  # type: ignore[arg-type]
    wa_res = wa_mgr.evaluate_task({"task_id": "wa_1", "target_app": "webarena_shopping"}, answer_text="x")
    assert wa_res["ok"] is False
    assert wa_res["status"] == "TASK_BROKEN"
    assert wa_res["excluded_from_denominator"] is True


# ---------------------------------------------------------------------------
# 2. Per-task volatility metadata & source-hash-invalidated preflight cache
# ---------------------------------------------------------------------------


def test_l2_live_tasks_have_volatility_and_english_prompts() -> None:
    tasks = load_live_tasks()
    assert len(tasks) == 32
    seen_static = 0
    seen_dynamic = 0
    for task in tasks:
        vol = task.get("volatility")
        assert vol in ("static", "dynamic"), f"{task['task_id']} missing volatility"
        assert resolve_volatility(task) == vol
        if vol == "static":
            assert task["gt_cache_ttl_s"] == STATIC_TTL_S == 21600
            seen_static += 1
        else:
            assert task["gt_cache_ttl_s"] == DYNAMIC_TTL_S == 1200
            seen_dynamic += 1
        # Prompt should be in English (at least half ASCII letters)
        prompt = task["prompt"]
        ascii_letters = sum(1 for ch in prompt if "a" <= ch.lower() <= "z")
        assert ascii_letters >= 40, f"{task['task_id']} prompt does not look English: {prompt}"
    assert seen_static > 0 and seen_dynamic > 0


def test_preflight_volatility_ttl_cache_hit_expiry_and_host_hash(tmp_path: Path) -> None:
    src_file = tmp_path / "dummy_verifier.py"
    src_file.write_text("VERSION = 1\n", encoding="utf-8")
    cache_path = tmp_path / "preflight_cache.json"

    static_task = {
        "task_id": "t_static",
        "suite": "l2a_live_web",
        "volatility": "static",
        "start_path": "https://example.org/docs",
        "check_spec": {
            "type": "l2_gt_snapshot",
            "url": "https://example.org/docs",
            "extractor_id": "html_anchors",
            "extractor_params": {"expected_tokens": ["DocAnchor"]},
            "required_anchors": ["DocAnchor"],
        },
    }
    dynamic_task = {
        "task_id": "t_dynamic",
        "suite": "l2a_live_web",
        "volatility": "dynamic",
        "start_path": "https://example.org/rust",
        "check_spec": {
            "type": "l2_gt_snapshot",
            "url": "https://example.org/rust",
            "extractor_id": "rust_latest_release",
            "required_anchors": ["Rust"],
        },
    }
    tasks = [static_task, dynamic_task]

    calls: list[str] = []
    clock = [1000.0]

    def _fetcher(url: str) -> tuple[int, str]:
        calls.append(url)
        if url.endswith("/docs"):
            return 200, "<html><body>DocAnchor stable reference</body></html>"
        return 200, "<html><body>Rust 1.92.0 release</body></html>"

    # Run 1: cold cache -> probes both
    r1 = run_preflight(
        tasks,
        cache_path=cache_path,
        source_files=[src_file],
        http_fetcher=_fetcher,
        time_fn=lambda: clock[0],
        hostname="secret-workstation.local",
    )
    assert r1.total == 2
    assert r1.ok_count == 2
    assert r1.cache_hits == 0
    assert r1.broken_task_ids == []
    assert r1.skipped_task_ids == []
    assert len(calls) == 2

    # Ensure plaintext hostname is NEVER persisted in cache
    raw_cache = cache_path.read_text(encoding="utf-8")
    assert "secret-workstation.local" not in raw_cache
    assert r1.host_hash == compute_host_hash("secret-workstation.local")
    assert len(r1.host_hash) == 12

    # Run 2 at +10m (600s): both static (6h) and dynamic (20m) hit cache
    clock[0] = 1600.0
    r2 = run_preflight(
        tasks,
        cache_path=cache_path,
        source_files=[src_file],
        http_fetcher=_fetcher,
        time_fn=lambda: clock[0],
        hostname="secret-workstation.local",
    )
    assert r2.cache_hits == 2
    assert len(calls) == 2
    # Frozen snapshot is preserved for dynamic task reuse
    dyn_res = next(x for x in r2.results if x.task_id == "t_dynamic")
    assert dyn_res.snapshot is not None
    assert dyn_res.snapshot["ground_truth"]["must_include"] == ["1.92.0"]

    # Run 3 at +25m (1500s): dynamic expired (>1200s), static still cached (<21600s)
    clock[0] = 2500.0
    r3 = run_preflight(
        tasks,
        cache_path=cache_path,
        source_files=[src_file],
        http_fetcher=_fetcher,
        time_fn=lambda: clock[0],
        hostname="secret-workstation.local",
    )
    assert r3.cache_hits == 1
    assert calls[2:] == ["https://example.org/rust"]

    # Run 4: source file hash change auto-invalidates cache even within TTL
    src_file.write_text("VERSION = 2\n", encoding="utf-8")
    clock[0] = 2600.0
    r4 = run_preflight(
        tasks,
        cache_path=cache_path,
        source_files=[src_file],
        http_fetcher=_fetcher,
        time_fn=lambda: clock[0],
        hostname="secret-workstation.local",
    )
    assert r4.cache_invalidated is True
    assert r4.invalidation_reason == "source_sha256_changed"
    assert r4.cache_hits == 0
    assert len(calls) == 5

    # Run 5: force=True bypasses valid cache
    r5 = run_preflight(
        tasks,
        cache_path=cache_path,
        force=True,
        source_files=[src_file],
        http_fetcher=_fetcher,
        time_fn=lambda: clock[0],
        hostname="secret-workstation.local",
    )
    assert r5.cache_invalidated is True
    assert r5.invalidation_reason == "forced"
    assert r5.cache_hits == 0
    assert len(calls) == 7

    # Run 6: host_hash change invalidates cache
    r6 = run_preflight(
        tasks,
        cache_path=cache_path,
        source_files=[src_file],
        http_fetcher=_fetcher,
        time_fn=lambda: clock[0],
        hostname="other-host.local",
    )
    assert r6.cache_invalidated is True
    assert r6.invalidation_reason == "host_hash_changed"
    assert r6.cache_hits == 0


def test_preflight_to_dict_and_broken_task_reporting(tmp_path: Path) -> None:
    src_file = tmp_path / "v.py"
    src_file.write_text("x = 1\n", encoding="utf-8")
    runner = PreflightRunner(
        cache_path=tmp_path / "cache.json",
        source_files=[src_file],
        probe_fn=lambda task: PreflightTaskResult(
            task_id=task["task_id"],
            volatility="static",
            checked_at=10.0,
            ttl_s=STATIC_TTL_S,
            status="task_broken" if task["task_id"] == "bad" else "ok",
            error="boom" if task["task_id"] == "bad" else None,
        ),
        time_fn=lambda: 10.0,
        hostname=socket.gethostname(),
    )
    report = runner.run(
        [
            {"task_id": "good", "suite": "s1", "volatility": "static"},
            {"task_id": "bad", "suite": "s1", "volatility": "static"},
        ]
    )
    data = report.to_dict()
    assert data["total"] == 2
    assert data["ok_count"] == 1
    assert data["broken_task_ids"] == ["bad"]
    assert data["skipped_task_ids"] == []
    assert data["cache_hits"] == 0
    assert len(data["results"]) == 2


# ---------------------------------------------------------------------------
# 3. Unified text / shortcut normalization & check_details passthrough
# ---------------------------------------------------------------------------


def test_normalize_text_tokens_and_shortcuts() -> None:
    # Full-width ASCII, CJK punctuation, curly quotes, em-dash, whitespace, casefold
    raw = "\u3000Ｈｅｌｌｏ，\u201cＷｏｒｌｄ\u201d\u2014\uff12\uff10\uff12\uff16\u3002  "
    assert normalize_text(raw) == 'hello,"world"-2026.'

    # Tokens keep dotted versions/identifiers and extensions
    toks = normalize_tokens("Use Python ３．１３．４ with asyncio.run() and App.vue!")
    assert "3.13.4" in toks
    assert "asyncio.run" in toks
    assert "app.vue" in toks

    # Shortcut canonicalization & modifier sorting
    assert normalize_shortcut("⌘⇧K") == "cmd+shift+k"
    assert normalize_shortcut("Command + Shift + k") == "cmd+shift+k"
    assert normalize_shortcut("Shift+Cmd+K") == "cmd+shift+k"
    assert normalize_shortcut("⌃⌥Del") == "alt+ctrl+delete"
    assert normalize_shortcut("Option+Control+Shift+Command+p") == "alt+cmd+ctrl+shift+p"
    assert normalize_shortcut("Ctrl-Esc") == "ctrl+escape"


def test_verifier_normalization_and_check_details_expected_got() -> None:
    verifier = DeterministicVerifier()
    res = verifier.verify(
        {
            "type": "composite",
            "checks": [
                {"id": "c_text", "type": "normalized_text", "expected": "Hello, World!"},
                {"id": "c_sc", "type": "shortcut", "expected": "Command+Shift+K"},
                {"id": "c_num", "type": "numeric", "expected": 1234.5},
            ],
        },
        {"final_text": "Ｈｅｌｌｏ，　Ｗｏｒｌｄ！"},
    )
    assert len(res.check_details) == 3
    for detail in res.check_details:
        for key in ("check", "ok", "expected", "got", "detail"):
            assert key in detail

    by_id = {d["check"]: d for d in res.check_details}
    assert by_id["c_text"]["ok"] is True
    assert by_id["c_text"]["expected"] == "hello, world!"
    assert by_id["c_sc"]["ok"] is False
    assert by_id["c_sc"]["expected"] == "cmd+shift+k"

    sc_res = verifier.verify(
        {"id": "sc1", "type": "shortcut", "expected": "⇧+⌘+P"},
        {"final_text": "Command + Shift + p"},
    )
    assert sc_res.passed is True
    assert sc_res.check_details[0]["check"] == "sc1"
    assert sc_res.check_details[0]["ok"] is True
    assert sc_res.check_details[0]["expected"] == "cmd+shift+p"
    assert sc_res.check_details[0]["got"] == "cmd+shift+p"


def test_live_eval_normalizes_text_and_emits_check_details() -> None:
    snap = {
        "status": "OK",
        "ground_truth": {"must_include": ["3.13.4", "BaseModel"]},
        "ground_truth_sha256": "deadbeef",
    }
    res = LiveGroundTruthSnapshotter.evaluate_answer_against_snapshot(
        {"task_id": "t1"},
        "Version is ３．１３．４ and class is ＢａｓｅＭｏｄｅｌ。",
        snap,
    )
    assert res["ok"] is True
    assert res["score"] == 1.0
    assert len(res["check_details"]) == 2
    assert res["check_details"][0]["expected"] == "3.13.4"
    assert res["check_details"][0]["ok"] is True
    assert "got" in res["check_details"][0]
    assert "detail" in res["check_details"][0]
