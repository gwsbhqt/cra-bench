"""Comprehensive tests for all 4 external benchmark suites and unified external_targets.py."""

from __future__ import annotations

import base64
import http.server
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from cra_bench.harness.external_targets import (
    ExternalTargetCoordinator,
    LiveClusterManager,
    RealV2Session,
    WebArenaWaveManager,
)
from cra_bench.models import TaskSpec, repo_root_from_file
from suites.l1b_webarena.adapter import (
    WEBARENA_SKIP_MESSAGE,
    WebArenaWaveBAdapter,
    load_webarena_tasks,
)
from suites.l1c_real_v2.adapter import (
    EVAL_SCRIPTS_DIR,
    EXCLUDED_UPSTREAM_TASKS,
    REAL_V2_APP_URLS,
    REALV2Adapter,
    load_real_v2_tasks,
)
from suites.l2_live.gt_snapshot import (
    CLUSTER_WINDOW_S,
    LiveGroundTruthSnapshotter,
    extract_dynamic_ground_truth,
    load_live_tasks,
)
from suites.registry import validate_task_spec


# ======================================================================
# Helpers: Local mock HTTP servers & fake Cra MCP client
# ======================================================================


class _MockHttpServer:
    def __init__(self, handler_cls: type[http.server.BaseHTTPRequestHandler]) -> None:
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self.port = int(self.server.server_address[1])
        self.url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> "_MockHttpServer":
        self._thread.start()
        return self

    def __exit__(self, *_args: Any) -> None:
        self.server.shutdown()
        self.server.server_close()


class _FakeCraClient:
    def __init__(self, pre_json_text: str) -> None:
        self.pre_json_text = pre_json_text
        self.b64_text = base64.b64encode(pre_json_text.encode("utf-8")).decode("ascii")
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._tab_seq = 0

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = dict(arguments or {})
        self.calls.append((name, args))
        if name == "tab_open":
            self._tab_seq += 1
            return {
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps({"status": "opened", "tabId": f"tab-{self._tab_seq}"}),
                        }
                    ]
                }
            }
        if name == "tab_close":
            return {"result": {"content": [{"type": "text", "text": json.dumps({"closed": True})}]}}
        if name == "page_evaluate":
            expr = str(args.get("expression", ""))
            if "__cbFinishB64 =" in expr:
                meta = json.dumps({"ready": True, "length": len(self.b64_text)})
                return {
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps({"result": {"type": "string", "value": meta}}),
                            }
                        ]
                    }
                }
            if ".slice(" in expr:
                span = expr.split(".slice(", 1)[1].split(")", 1)[0]
                start_s, end_s = [int(x.strip()) for x in span.split(",")]
                chunk = self.b64_text[start_s:end_s]
                return {
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps({"result": {"type": "string", "value": chunk}}),
                            }
                        ]
                    }
                }
        return {"result": {"content": [{"type": "text", "text": "{}"}]}}

    def close(self) -> None:
        pass


class _FakeCraInstance:
    def __init__(self, pre_json_text: str) -> None:
        self.client = _FakeCraClient(pre_json_text)

    def is_alive(self) -> bool:
        return True

    def connect_client(self, client_name: str = "test") -> _FakeCraClient:
        return self.client


# ======================================================================
# 1. REAL Bench v2 Tests (28 tasks + RealV2Session)
# ======================================================================


def test_real_v2_catalog_valid_and_audited() -> None:
    tasks = load_real_v2_tasks()
    assert len(tasks) == 28
    assert sum(1 for t in tasks if t["split"] == "dev") == 20
    assert sum(1 for t in tasks if t["split"] == "public_seeded") == 8

    seen_ids: set[str] = set()
    for t in tasks:
        assert validate_task_spec(t) == []
        spec_obj = TaskSpec.model_validate(t)
        assert spec_obj.suite == "l1c_real_v2"
        assert spec_obj.wave == "wave_a"
        assert spec_obj.task_id not in seen_ids
        seen_ids.add(spec_obj.task_id)

        cs = t["check_spec"]
        assert cs["upstream_task_id"] not in EXCLUDED_UPSTREAM_TASKS
        assert cs["app_slug"] in REAL_V2_APP_URLS
        assert cs["base_url"].startswith("https://")
        script_path = EVAL_SCRIPTS_DIR / t["task_id"] / "tests" / cs["eval_script"]
        assert script_path.is_file()
        assert len(script_path.read_text(encoding="utf-8").splitlines()) >= 15


def test_real_v2_all_28_eval_scripts_reject_empty_state() -> None:
    adapter = REALV2Adapter()
    tasks = load_real_v2_tasks()
    empty_variants = [
        {},
        {"differences": {}, "initialfinaldiff": {}, "actionhistory": [{"type": "config"}]},
    ]
    for task in tasks:
        for payload in empty_variants:
            res = adapter.evaluate_finish_payload(task, payload)
            assert res["ok"] is False, f"{task['task_id']} false-passed on empty state"
            assert res["score"] == 0.0


def test_real_v2_positive_deterministic_eval_scripts() -> None:
    adapter = REALV2Adapter()
    by_id = {t["task_id"]: t for t in load_real_v2_tasks()}

    # NetworkIn: follow microsoft + another company
    net_payload = {
        "actionhistory": [{"type": "config"}, {"type": "followCompany"}, {"type": "followCompany"}],
        "initialfinaldiff": {
            "added": {
                "followedCompanies": {"microsoft": True, "google": True},
            }
        },
        "differences": {"followedCompanies": {"added": {"microsoft": True, "google": True}}},
    }
    res_net = adapter.evaluate_finish_payload(by_id["l1c_real_13_networkin"], net_payload)
    assert res_net["ok"] is True and res_net["score"] == 1.0

    # Omnizon: order cooking pot (catalog id 212)
    omni_payload = {
        "actionhistory": [{"type": "config"}, {"type": "order"}],
        "initialfinaldiff": {
            "added": {
                "order": {
                    "orders": {
                        "0": {
                            "items": [{"id": "212", "quantity": 1, "name": "Stainless Cooking Pot"}]
                        }
                    }
                }
            }
        },
        "differences": {"orders": {"added": {"0": {"items": [{"id": "212"}]}}}},
    }
    res_omni = adapter.evaluate_finish_payload(by_id["l1c_real_01_omnizon"], omni_payload)
    assert res_omni["ok"] is True and res_omni["score"] == 1.0

    # DashDish: order noodles with totalAmount < 26
    dash_payload = {
        "actionhistory": [{"type": "config"}, {"type": "placeOrder"}],
        "initialfinaldiff": {
            "added": {
                "cart": {
                    "foodOrders": {
                        "0": {
                            "cartItems": [{"name": "Spicy Garlic Noodles", "price": 14.5}],
                            "checkoutDetails": {"charges": {"totalAmount": 21.75}},
                        }
                    }
                }
            }
        },
        "differences": {},
    }
    res_dash = adapter.evaluate_finish_payload(by_id["l1c_real_04_dashdish"], dash_payload)
    assert res_dash["ok"] is True and res_dash["score"] == 1.0


def test_real_v2_session_cra_prepare_and_chunked_finish_read() -> None:
    by_id = {t["task_id"]: t for t in load_real_v2_tasks()}
    task = by_id["l1c_real_13_networkin"]

    # Build >20KB payload to verify lossless chunked read (>16KB chunk boundary)
    big_payload = {
        "actionhistory": [{"type": "config"}, {"type": "follow"}, {"type": "follow"}],
        "padding": "x" * 24000,
        "initialfinaldiff": {
            "added": {"followedCompanies": {"microsoft": True, "openai": True}}
        },
        "differences": {"followedCompanies": {"added": {"microsoft": True, "openai": True}}},
    }
    fake_cra = _FakeCraInstance(json.dumps(big_payload))
    session = RealV2Session(task, run_id="test-run-1")

    assert "/config?run_id=test-run-1&task_id=v2.networkin-1&latency=0" in session.config_url
    assert session.finish_url.endswith("/finish")

    prep = session.prepare_browser(cra_instance=fake_cra, wait_s=0.01)
    assert prep["ok"] is True
    assert prep["channel"] == "cra_mcp"

    res = session.read_and_evaluate(cra_instance=fake_cra, allow_http_fallback=False)
    assert res["ok"] is True
    assert res["pass_raw"] is True
    assert res["channel"] == "cra_mcp"
    assert res["action_count"] == 3


def test_real_v2_session_http_direct_fallback() -> None:
    class _FinishHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args: Any) -> None:
            pass

        def do_GET(self) -> None:
            if self.path.startswith("/finish"):
                body = json.dumps(
                    {
                        "actionhistory": [{"type": "config"}, {"type": "follow"}],
                        "initialfinaldiff": {"added": {"followedCompanies": {"microsoft": True, "acme": True}}},
                        "differences": {"followedCompanies": {"added": {"microsoft": True, "acme": True}}},
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")

    by_id = {t["task_id"]: t for t in load_real_v2_tasks()}
    with _MockHttpServer(_FinishHandler) as srv:
        adapter = REALV2Adapter(base_override=srv.url)
        session = RealV2Session(by_id["l1c_real_13_networkin"], run_id="0", adapter=adapter)
        res = session.read_and_evaluate(allow_http_fallback=True)
        assert res["ok"] is True
        assert res["channel"] == "http_direct"


# ======================================================================
# 2. WebArena Wave B Tests (32 tasks + Docker Compose + Manager)
# ======================================================================


def test_webarena_catalog_and_docker_assets() -> None:
    tasks = load_webarena_tasks()
    assert len(tasks) == 32
    assert sum(1 for t in tasks if t["split"] == "dev") == 24
    assert sum(1 for t in tasks if t["split"] == "public_seeded") == 8
    assert sum(1 for t in tasks if t["target_app"] == "webarena_shopping") == 12
    assert sum(1 for t in tasks if t["target_app"] == "webarena_admin") == 10
    assert sum(1 for t in tasks if t["target_app"] == "webarena_reddit") == 10
    assert sum(1 for t in tasks if t["check_spec"].get("mutates_state")) >= 4

    for t in tasks:
        assert validate_task_spec(t) == []
        spec_obj = TaskSpec.model_validate(t)
        assert spec_obj.suite == "l1b_webarena"
        assert spec_obj.wave == "wave_b"

    root = repo_root_from_file()
    compose = (root / "docker" / "docker-compose.webarena.yml").read_text(encoding="utf-8")
    for token in (
        "am1n3e/webarena-verified-shopping:latest",
        "am1n3e/webarena-verified-shopping_admin:latest",
        "am1n3e/webarena-verified-reddit:latest",
        "WA_SHOPPING_PORT",
        "WA_SHOPPING_ADMIN_PORT",
        "WA_REDDIT_PORT",
        ":8877",
        "healthcheck:",
    ):
        assert token in compose

    for script_name in ("healthcheck-webarena.sh", "reset-webarena-site.sh"):
        sp = root / "docker" / script_name
        assert sp.is_file()
        assert os.access(sp, os.X_OK)
    assert (root / "docker" / "README.md").is_file()


def test_webarena_manager_skip_clamp_and_write_reset(monkeypatch: pytest.MonkeyPatch) -> None:
    # Clamp Wave B concurrency into 4-6 safe range
    assert WebArenaWaveManager.clamp_wave_b_workers(None) == 4
    assert WebArenaWaveManager.clamp_wave_b_workers(12) == 6
    assert WebArenaWaveManager.clamp_wave_b_workers(5) == 5
    assert WebArenaWaveManager.clamp_wave_b_workers(2) == 2

    # Unreachable ports -> transparent SKIPPED message
    monkeypatch.setenv("WEBARENA_SHOPPING_URL", "http://127.0.0.1:59991")
    monkeypatch.setenv("WEBARENA_ADMIN_URL", "http://127.0.0.1:59992")
    monkeypatch.setenv("WEBARENA_REDDIT_URL", "http://127.0.0.1:59993")
    monkeypatch.setenv("WEBARENA_SHOPPING_CTRL_URL", "http://127.0.0.1:59994")
    monkeypatch.setenv("WEBARENA_ADMIN_CTRL_URL", "http://127.0.0.1:59995")
    monkeypatch.setenv("WEBARENA_REDDIT_CTRL_URL", "http://127.0.0.1:59996")
    mgr = WebArenaWaveManager(WebArenaWaveBAdapter(timeout_s=0.3))
    reason = mgr.skip_reason_if_not_ready()
    assert reason == WEBARENA_SKIP_MESSAGE

    # Mock site + env-ctrl server to test site_lease mutex & POST /init reset
    events: list[str] = []

    class _EnvCtrlHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args: Any) -> None:
            pass

        def do_GET(self) -> None:
            if self.path == "/status":
                body = json.dumps({"success": True}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")

        def do_POST(self) -> None:
            if self.path == "/init":
                events.append("POST /init")
                body = json.dumps({"success": True}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

    with _MockHttpServer(_EnvCtrlHandler) as srv:
        monkeypatch.setenv("WEBARENA_REDDIT_URL", srv.url)
        monkeypatch.setenv("WEBARENA_REDDIT_CTRL_URL", srv.url)
        status = mgr.check_readiness(required_sites=["webarena_reddit"])
        assert status.ready is True
        assert status.env_ctrl_ready["webarena_reddit"] is True

        tasks = load_webarena_tasks()
        read_task = next(t for t in tasks if t["target_app"] == "webarena_reddit" and not t["check_spec"]["mutates_state"])
        write_task = next(t for t in tasks if t["target_app"] == "webarena_reddit" and t["check_spec"]["mutates_state"])

        with mgr.site_lease(read_task) as lease:
            assert lease["mutates_state"] is False
        assert events == []

        with mgr.site_lease(write_task, wait_ready_s=5.0) as lease:
            assert lease["mutates_state"] is True
            assert lease["reset_before"]["ok"] is True
        assert events == ["POST /init", "POST /init"]


def test_webarena_deterministic_evaluators() -> None:
    mgr = WebArenaWaveManager()
    assert mgr.evaluate_task(
        {"check_spec": {"eval_type": "numeric_tolerance", "expected_value": 68.51, "tolerance": 0.01}},
        answer_text="Total spent was $68.51.",
    )["ok"] is True
    assert mgr.evaluate_task(
        {"check_spec": {"eval_type": "token_groups", "required_groups": [["Catso"], ["Anglebert", "Anglebert Dinkherhump"]]}},
        answer_text="Reviewers: Catso and Anglebert.",
    )["ok"] is True
    assert mgr.evaluate_task(
        {"check_spec": {"eval_type": "json_records", "expected_records": [{"min": 0.01, "max": 298.0}]}},
        answer_text='{"min": 0.01, "max": 298.0}',
    )["ok"] is True
    assert mgr.evaluate_task(
        {"check_spec": {"eval_type": "state_predicate", "expected_fields": {"verified": True}}},
        state_snapshot={"verified": True},
    )["ok"] is True


# ======================================================================
# 3. Live-Web (18) + Live-CN (14) Tests + LiveClusterManager
# ======================================================================


def test_live_catalog_counts_and_schema() -> None:
    all_live = load_live_tasks()
    web = load_live_tasks("l2a_live_web")
    cn = load_live_tasks("l2b_live_cn")
    assert len(all_live) == 32
    assert len(web) == 18
    assert len(cn) == 14
    assert sum(1 for t in web if t["split"] == "dev") == 14
    assert sum(1 for t in web if t["split"] == "public_seeded") == 4
    assert sum(1 for t in cn if t["split"] == "dev") == 10
    assert sum(1 for t in cn if t["split"] == "public_seeded") == 4

    urls: set[str] = set()
    for t in all_live:
        assert validate_task_spec(t) == []
        spec_obj = TaskSpec.model_validate(t)
        assert spec_obj.wave == "wave_a"
        assert spec_obj.volatility in ("static", "dynamic")
        expected_ttl = 21600 if spec_obj.volatility == "static" else 1200
        assert spec_obj.gt_cache_ttl_s == expected_ttl
        u = t["check_spec"]["url"]
        assert u.startswith("https://")
        assert u not in urls, f"Duplicate Live URL: {u}"
        urls.add(u)


def test_live_cluster_manager_quarantine_and_snapshot(tmp_path: Path) -> None:
    pages: dict[str, tuple[int, str]] = {
        "https://example.org/ok": (
            200,
            "<html><head><title>Rust Releases</title></head><body>Stable: 1.92.0</body></html>",
        ),
        "https://example.org/cf": (
            200,
            "<html><head><title>Just a moment...</title></head><body>cf-turnstile</body></html>",
        ),
        "https://example.org/403": (403, "Forbidden"),
        "https://example.org/missing": (200, "<html><body>unrelated page</body></html>"),
    }

    def fake_fetch(url: str) -> tuple[int, str]:
        return pages[url]

    mgr = LiveClusterManager(tmp_path / "snaps", cluster_window_s=900, http_fetcher=fake_fetch)

    ok_task = {
        "task_id": "t_ok",
        "suite": "l2a_live_web",
        "start_path": "https://example.org/ok",
        "check_spec": {
            "url": "https://example.org/ok",
            "extractor_id": "rust_latest_release",
            "required_anchors": ["Rust", "1."],
        },
    }
    snap_ok = mgr.prepare_task_snapshot(ok_task)
    assert snap_ok["status"] == "OK"
    assert snap_ok["ground_truth"]["latest_rust_version"] == "1.92.0"
    assert snap_ok["ground_truth"]["must_include"] == ["1.92.0"]
    assert (tmp_path / "snaps" / "t_ok.ground_truth_snapshot.json").is_file()

    # Re-evaluating offline against frozen snapshot
    ev_pass = mgr.evaluate_live_answer(ok_task, "The latest stable Rust version is 1.92.0.")
    assert ev_pass["ok"] is True and ev_pass["score"] == 1.0 and ev_pass["needs_judge"] is True
    ev_fail = mgr.evaluate_live_answer(ok_task, "The latest version is 1.70.0.")
    assert ev_fail["ok"] is False and ev_fail["score"] == 0.0

    # Quarantine circuit breaker on Cloudflare, 403, and missing anchor
    for tid, url in (("t_cf", "https://example.org/cf"), ("t_403", "https://example.org/403"), ("t_miss", "https://example.org/missing")):
        bad_task = {
            "task_id": tid,
            "suite": "l2a_live_web",
            "start_path": url,
            "check_spec": {"url": url, "extractor_id": "html_anchors", "required_anchors": ["ExpectedAnchor"]},
        }
        snap_bad = mgr.prepare_task_snapshot(bad_task)
        assert mgr.is_quarantined(snap_bad) is True
        assert snap_bad["status"] == "QUARANTINED"
        assert snap_bad["ground_truth"] is None

    # 15-min cluster schedule rotates contender order per task
    plans = mgr.plan_clusters([ok_task, {**ok_task, "task_id": "t_ok_2"}], ["cra_mcp_std", "playwright_mcp_std", "agent_browser_std"])
    assert len(plans) == 2
    assert plans[0].contender_order == ["cra_mcp_std", "playwright_mcp_std", "agent_browser_std"]
    assert plans[1].contender_order == ["playwright_mcp_std", "agent_browser_std", "cra_mcp_std"]


def test_live_dynamic_extractors_offline() -> None:
    # GitHub release
    gh = extract_dynamic_ground_truth(
        {"check_spec": {"extractor_id": "github_latest_release", "extractor_params": {"repo": "rust-lang/rust"}}},
        '<a href="/rust-lang/rust/releases/tag/1.99.0">1.99.0</a>',
    )
    assert gh["must_include"] == ["1.99.0"]

    # arXiv recent
    ax = extract_dynamic_ground_truth(
        {"check_spec": {"extractor_id": "arxiv_recent_top", "extractor_params": {"category": "cs.AI"}}},
        "<dt><a title='Abstract'>arXiv:2612.12345</a></dt><dd><div class='list-title'><span>Title:</span> Test Paper</div></dd>",
    )
    assert ax["top_arxiv_id"] == "2612.12345"
    assert ax["must_include"] == ["2612.12345"]

    # Go releases
    go = extract_dynamic_ground_truth(
        {"check_spec": {"extractor_id": "go_latest_release"}},
        "<h2>go1.25.2 (released 2025-10-01)</h2>",
    )
    assert go["must_include"] == ["go1.25.2"]

    # Python downloads
    py = extract_dynamic_ground_truth(
        {"check_spec": {"extractor_id": "python_downloads_latest"}},
        "<a class='button'>Download Python 3.13.4</a>",
    )
    assert py["must_include"] == ["3.13.4"]

    # Python docs version
    py_zh = extract_dynamic_ground_truth(
        {"check_spec": {"extractor_id": "python_docs_version"}},
        "<title>Python 3.13.4 文档</title>",
    )
    assert py_zh["must_include"] == ["3.13.4"]

    # ExternalTargetCoordinator facade
    assert ExternalTargetCoordinator.is_external_task({"suite": "l1c_real_v2"}) is True
    assert ExternalTargetCoordinator.is_external_task({"suite": "l1b_webarena"}) is True
    assert ExternalTargetCoordinator.is_external_task({"suite": "l2a_live_web"}) is True
    assert ExternalTargetCoordinator.is_external_task({"suite": "l2b_live_cn"}) is True
    assert ExternalTargetCoordinator.is_external_task({"suite": "l1a_cra_ui_hell"}) is False


def test_external_suites_demoted_to_experimental_in_locked_catalog() -> None:
    from suites.registry import EXPERIMENTAL_EXTERNAL_SUITES, load_all_tasks, load_profile_tasks

    all_tasks = load_all_tasks()
    ext_tasks = [t for t in all_tasks if t["suite"] in EXPERIMENTAL_EXTERNAL_SUITES]
    assert len(ext_tasks) == 92
    assert all(t["experimental"] is True for t in ext_tasks)

    release_ids = {t["task_id"] for t in load_profile_tasks("release")}
    assert len(release_ids) == 118
    assert release_ids.isdisjoint({t["task_id"] for t in ext_tasks})

    exp_ids = {t["task_id"] for t in load_profile_tasks("experimental")}
    assert exp_ids == {t["task_id"] for t in ext_tasks}
    assert len(load_profile_tasks("all_with_experimental")) == 210
