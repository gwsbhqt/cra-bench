import gzip
import hashlib
import json
import shutil
from base64 import b64encode
from ipaddress import IPv4Address
from pathlib import Path

import pytest

from cra_bench import cli
from cra_bench.config import BenchConfig
from cra_bench.scoring.archive import ArchiveIntegrityError, PublishGateError, SanitizeGateError, publish_run
from cra_bench.site import RunInputSpec, build_site
from cra_bench.site.build import ASSET_FILES, MAX_BUNDLE_BYTES, MAX_MANIFEST_BYTES, MAX_SHARD_BYTES, MAX_SITE_BYTES
from cra_bench.site.catalog import load_task_catalog


@pytest.fixture
def repo(tmp_path):
    root = tmp_path.resolve() / "project"
    source = Path(__file__).resolve().parents[1]
    shutil.copytree(source / "suites", root / "suites", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    target = root / "scripts/check-sanitize.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source / "scripts/check-sanitize.py", target)
    return root


def read_json(path):
    return json.loads(path.read_bytes())


def records(task_ids, contenders=("cra_mcp_std",), *, newer=False):
    for i, task in enumerate(sorted(task_ids)):
        for seat, contender in enumerate(contenders):
            passed = (seat == 0) != newer or i % 4 != 0
            yield {
                "run_id": f"trial-{i}-{seat}", "task_id": task, "contender": contender,
                "task_sha256": hashlib.sha256(task.encode()).hexdigest(),
                "seat_type": "ablation" if seat >= 7 else "main", "repeat_idx": 0,
                "created_at": "2026-01-01T12:00:00Z", "status": "completed",
                "pass_raw": passed, "pass_clean": passed, "agent_wall_s": 10 + seat,
                "browser_boot_s": 1, "input_tokens": 100 + seat, "output_tokens": 20,
                "effective_tokens": 120 + seat, "effective_cost_usd": 0.01 + 0.001 * seat,
                "tool_calls": 2, "tool_errors": 1, "tool_durations_ms": [100, 200],
                "tool_error_messages": ["timeout"], "peak_context_tokens": 256,
            }


def batch(repo, name, rows, **metadata):
    path = repo / "runs" / name
    path.mkdir(parents=True)
    (path / "runs_verified.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    (path / "batch_meta.json").write_text(json.dumps(metadata))
    return path


def trace(path, row, **fields):
    trial = path / row["run_id"]
    trial.mkdir()
    with gzip.open(trial / "grading_trace.json.gz", "wt", encoding="utf-8") as stream:
        json.dump({"run_id": row["run_id"], "task_id": row["task_id"], **fields}, stream)
    with gzip.open(trial / "raw_llm_io.jsonl.gz", "wt", encoding="utf-8") as stream:
        stream.write(json.dumps({"type": "llm_request", "messages": []}) + "\n")


def site(repo, name, *runs, **options):
    out = repo / name
    result = build_site(out, repo_root=repo, runs=runs, config=BenchConfig(), **options)
    return out, read_json(Path(result["manifest_path"])), result


def test_local_batch_and_published_archive_equivalence(repo):
    contenders = ("cra_mcp_std", "playwright_mcp_std")
    trials = list(records(("ardia_01_booking_wizard", "ardia_02_shadow_vault"), contenders))
    local = batch(repo, "local", trials)
    for trial in trials:
        trace(local, trial, track_a={"total_checks": 1, "check_details": [{"check": "fixture", "ok": True}]})
    publish_run(local, repo / "results", "archived", repo_root=repo, allow_partial=True)
    local_out, local_manifest, _ = site(repo, "site-local", "local")
    archive_out, archive_manifest, _ = site(repo, "site-archive")  # Discover the published index.
    left, right = local_manifest["runs"][0], archive_manifest["runs"][0]
    assert left["metadata_sources"]["source_kind"] == "local_batch"
    assert right["metadata_sources"]["source_kind"] == "published_archive"
    for key in ("counts", "headline", "detected_suite"):
        assert left[key] == right[key]
    assert left["detected_suite"] == "custom"
    local_bundle = read_json(local_out / left["bundle_path"])
    archive_bundle = read_json(archive_out / right["bundle_path"])
    for key in ("leaderboards", "breakdowns", "diagnostics", "matrix", "tasks", "pareto"):
        assert local_bundle[key] == archive_bundle[key]
    shard_name = "ardia_01_booking_wizard.json"
    local_shard = read_json(local_out / left["tasks_dir"] / shard_name)
    archive_shard = read_json(archive_out / right["tasks_dir"] / shard_name)
    assert local_shard.pop("run_slug") == left["slug"]
    assert archive_shard.pop("run_slug") == right["slug"]
    assert local_shard == archive_shard
    assert local_shard["trials"][0]["grading_trace_summary"]["availability"] == "present"
    assert local_shard["trials"][0]["track_a"]["check_details"][0]["ok"] is True
    assert local_bundle["matrix"]["cells"][0][0][:3] == [1, 1, 1]
    assert local_bundle["diagnostics"]["token_attribution"]["cra_mcp_std"]["input_tokens_total"] == 200


def test_published_archive_ignores_unverified_sibling_trace(repo):
    row, = records(["ardia_01_booking_wizard"])
    path = batch(repo, "local", [row])
    trace(path, row, track_a={"total_checks": 1})
    publish_run(path, repo / "results", "archived", repo_root=repo, allow_partial=True)
    grading_file, = (repo / "results" / "archived" / "traces").glob("*/grading_trace.json.gz")
    grading_file.with_name("trace.jsonl").write_text(json.dumps({
        "type": "tool_result", "duration_ms": 73, "result_bytes": 42, "ok": False, "error": "Unverified evidence",
    }) + "\n")

    out, manifest, _ = site(repo, "site")
    entry, = manifest["runs"]
    trial, = read_json(out / entry["tasks_dir"] / f"{row['task_id']}.json")["trials"]
    assert trial["grading_trace_summary"]["availability"] == "present"
    assert trial["tool_series_source"] == "record"
    assert trial["tool_durations_ms"] == row["tool_durations_ms"]
    assert trial["tool_output_chars"] == []


def test_historical_limits_take_precedence_over_catalog(repo):
    row, = records(["ardia_01_booking_wizard"])
    catalog_task = load_task_catalog(repo).tasks[row["task_id"]]
    limits = {key: catalog_task[key] + 1 for key in ("timeout_s", "token_budget")}
    path = batch(repo, "historical", [{**row, **limits}])

    out, manifest, _ = site(repo, "site", path)
    entry, = manifest["runs"]
    task, = read_json(out / entry["bundle_path"])["tasks"]
    shard = read_json(out / entry["tasks_dir"] / f"{row['task_id']}.json")
    trial, = shard["trials"]
    for key, value in limits.items():
        assert task[key] == shard["task_meta"][key] == trial["record"][key] == value


def test_missing_usage_and_track2_na_remain_unranked_or_null(repo):
    web_id, debug_id = "ardia_01_booking_wizard", "devlab_01_console_stack"
    web, = records([web_id], ("agent_browser_std",))
    debug, = records([debug_id])
    for key in ("input_tokens", "output_tokens", "effective_tokens"):
        del web[key]
    web.update(turns=1, effective_cost_usd=0.0)
    path = batch(repo, "partial_usage", [web, debug])

    out, manifest, _ = site(repo, "site", path)
    entry, = manifest["runs"]
    bundle = read_json(out / entry["bundle_path"])
    scored, = bundle["leaderboards"]["track1_general_web"]["rows"]
    assert scored["pass_rate"] == 1
    assert scored["usage_missing"] is True
    assert scored["actual_cost_usd_per_pass"] is None
    assert scored["total_cost_usd"] is None
    diagnostics = bundle["diagnostics"]["token_attribution"]["agent_browser_std"]
    assert diagnostics["effective_tokens_total"] is None
    assert diagnostics["effective_cost_usd_total"] is None
    trial, = read_json(out / entry["tasks_dir"] / f"{web_id}.json")["trials"]
    assert trial["record"]["usage_missing"] is True
    assert trial["record"]["effective_cost_usd"] is None
    assert trial["record"]["effective_tokens"] is None
    debug_rows = {row["contender"]: row for row in bundle["leaderboards"]["track2_devtools_debug"]["rows"]}
    assert debug_rows["cra_mcp_std"]["rank"] == 1
    assert debug_rows["agent_browser_std"]["native_debug_supported"] is False
    assert debug_rows["agent_browser_std"]["pass_rate"] is None
    assert debug_rows["agent_browser_std"]["rank"] is None


def test_release_suite_history_and_pareto(repo):
    catalog = load_task_catalog(repo)
    experimental = min(catalog.experimental_ids)
    contenders = ("cra_mcp_std", "playwright_mcp_std")
    baseline = batch(repo, "baseline", records(catalog.baseline_ids | {experimental}, contenders))
    release = batch(repo, "release", records(catalog.release_ids, contenders, newer=True))
    out, manifest, _ = site(
        repo, "site", RunInputSpec(release, timestamp="2026-02-01T00:00:00Z", git_sha="abcdef2"),
        RunInputSpec(baseline, timestamp="2026-01-01T00:00:00Z", git_sha="abcdef1"),
    )
    before, after = manifest["runs"]
    assert [(r["detected_suite"], r["counts"]["tasks"]) for r in (before, after)] == [("v1", 88), ("v2", 118)]
    assert before["flags"]["experimental_filtered_count"] == 2
    assert manifest["default_run"] == after["slug"]
    shared_web = manifest["common_intersection"]["track1_general_web"]
    shared_debug = manifest["common_intersection"]["track2_devtools_debug"]
    assert (shared_web["task_count"], shared_debug["task_count"]) == (58, 30)
    assert set(shared_web["task_ids"]) | set(shared_debug["task_ids"]) == catalog.baseline_ids
    assert shared_web["task_match_basis"] == "sha256_verified"
    change, = manifest["sequential_deltas"]
    assert (change["from_slug"], change["to_slug"]) == (before["slug"], after["slug"])
    assert "suite: v1 -> v2" in change["context_changes"]
    assert "git SHA: abcdef1 -> abcdef2" in change["context_changes"]
    cra, other = change["common_intersection"]["track1_general_web"]
    assert (cra["contender"], cra["rank_delta"], other["rank_delta"]) == ("cra_mcp_std", -1, 1)
    assert cra["pass_rate_delta_pp"] == pytest.approx(-100 * sum(
        i % 4 == 0 for i, task in enumerate(sorted(catalog.release_ids)) if task in shared_web["task_ids"]
    ) / 58, abs=0.005)

    bundle = read_json(out / after["bundle_path"])
    assert {t["apex_category"] for t in bundle["tasks"] if t["suite"] == "l1a_apex"} == {
        "vision_spatial", "high_dom_density", "widget_hell", "multitab_long_horizon",
    }
    seeded, = (b for b in bundle["breakdowns"] if (b["kind"], b["id"]) == ("split", "public_seeded"))
    assert seeded["task_count"] == 25
    apex = [b for b in bundle["breakdowns"] if b["kind"] == "apex_category"]
    assert len(apex) == 4 and sum(b["task_count"] for b in apex) == 30
    first_bundle = read_json(out / before["bundle_path"])
    frontier, = (p for p in first_bundle["pareto"] if (p["board"], p["axis"]) == ("track1_general_web", "time"))
    winner, dominated = frontier["points"]
    assert winner["contender"] == "cra_mcp_std" and winner["on_frontier"] is True
    assert dominated["efficiency_eligible"] is True and dominated["on_frontier"] is False
    assert winner["pass_rate"] > dominated["pass_rate"] and winner["x"] < dominated["x"]


@pytest.mark.parametrize("verdict", [None, "DISPUTED", "BAD_TASK", "JUDGE_ERROR"])
def test_publication_gates_and_preview(repo, verdict):
    row, = records(["ardia_01_booking_wizard"])
    row["judge_verdict"] = verdict
    path = batch(repo, "blocked", [row], p0_circuit_open=verdict is None)
    with pytest.raises(PublishGateError, match="Site publication blocked"):
        site(repo, "site-public", path)
    assert not (repo / "site-public").exists()
    out, manifest, summary = site(repo, "site-preview", path, preview=True)
    assert manifest["mode"] == summary["mode"] == "preview"
    flags = manifest["runs"][0]["flags"]
    if verdict is None:
        assert flags["p0_circuit_open"] is True
    assert flags["blocking_judge_count"] == int(verdict is not None)
    assert '<meta name="robots" content="noindex, nofollow">' in (out / "index.html").read_text()
    assert summary["sanitize_report"]["finding_count"] == 0


def test_sanitizes_selected_evidence_and_omits_raw_fields(repo):
    row, = records(["ardia_01_booking_wizard"])
    secrets = ("sk-" + "fakeTestKey0123456789" * 2, str(IPv4Address(0xC0A80185)),
               "/Us" + "ers/" + "example-tester/private/token.txt")
    row["tool_error_messages"] = ["synthetic error: " + " ".join(secrets)]
    path = batch(repo, "sensitive", [row])
    trace(path, row, track_a={"check_details": [{"check": "fixture", "ok": True, "detail": " ".join(secrets)}],
                              "thinking": "SYNTHETIC_PRIVATE_REASONING"},
          track_b_judge={"blind_bundle": {"prompt": "SYNTHETIC_BLIND_PAYLOAD"}})
    out, manifest, summary = site(repo, "site", path)
    entry, = manifest["runs"]
    shard_path = out / entry["tasks_dir"] / f"{row['task_id']}.json"
    trial, = read_json(shard_path)["trials"]
    assert trial["grading_trace_summary"]["availability"] == "present"
    assert trial["track_a"]["check_details"][0]["ok"] is True
    assert trial["tool_error_messages"][0].startswith("synthetic error:")
    forbidden = (*secrets, "thinking", "blind_bundle", "SYNTHETIC_PRIVATE_REASONING", "SYNTHETIC_BLIND_PAYLOAD")
    for path in (out / "data").rglob("*.json"):
        assert not any(term in path.read_text() for term in forbidden)
    report = summary["sanitize_report"]
    assert report["scanned_files"] == summary["files_written"]
    assert report["findings"] == [] and report["skipped_files"] == report["error_files"] == 0


@pytest.mark.parametrize("header, secret", [
    ("Authorization: Basic ", b64encode(b"fixture-user:fixture-password").decode("ascii")),
    ("Cookie: session=", "secretvalue123"),
])
def test_scrubs_inline_credentials_in_projected_evidence(repo, header, secret):
    row, = records(["ardia_01_booking_wizard"])
    message = f"Request failed; {header}{secret}"
    row["tool_error_messages"] = [message]
    path = batch(repo, "inline_credentials", [row])
    trace(path, row, track_a={"check_details": [{"check": "fixture", "ok": False, "detail": message}]})

    out, manifest, _ = site(repo, "site", path)
    entry, = manifest["runs"]
    shard = out / entry["tasks_dir"] / f"{row['task_id']}.json"
    trial, = read_json(shard)["trials"]
    error, = trial["tool_error_messages"]
    check, = trial["track_a"]["check_details"]
    assert error.startswith("Request failed;")
    assert check["detail"].startswith("Request failed;")
    assert secret not in shard.read_text()


def test_rejects_symlink_and_duplicate_ssot(repo):
    trials = list(records(["ardia_01_booking_wizard"]))
    first = batch(repo, "first", trials)
    second = batch(repo, "second", trials)
    with pytest.raises((ArchiveIntegrityError, ValueError), match="Duplicate SSOT input SHA-256"):
        site(repo, "site", first, second)
    source = second / "runs_verified.jsonl"
    source.unlink()
    source.symlink_to(first / source.name)
    with pytest.raises((ArchiveIntegrityError, ValueError), match="Symlinks are not allowed"):
        site(repo, "site", second)
    assert not (repo / "site").exists()


def test_overwrite_promotes_only_after_sanitize_gate_passes(repo):
    path = batch(repo, "first", records(["ardia_01_booking_wizard"]))
    out, _, _ = site(repo, "site", path)
    old_manifest = (out / "data/manifest.json").read_bytes()
    previous_inode = out.stat().st_ino
    deny_file = repo / "deny.txt"
    deny_file.write_text("<!doctype html>\n")  # A copied asset, not a projected JSON value.
    with pytest.raises(SanitizeGateError, match="Site sanitize gate failed"):
        site(repo, "site", path, overwrite=True, preview=True, extra_deny_file=deny_file)
    assert (out / "data/manifest.json").read_bytes() == old_manifest
    assert out.stat().st_ino == previous_inode
    _, manifest, _ = site(repo, "site", RunInputSpec(path, label="New build"), overwrite=True)
    assert out.stat().st_ino != previous_inode
    assert manifest["runs"][0]["label"] == "New build"
    assert not list(repo.glob(".cra-bench-site-*"))


@pytest.mark.parametrize("relative", ["notes.txt", ".git/HEAD"])
def test_cli_overwrite_refuses_unmanaged_directory(repo, monkeypatch, capsys, relative):
    monkeypatch.setattr(cli, "repo_root_from_file", lambda: repo)
    batch(repo, "batch", records(["ardia_01_booking_wizard"]))
    out = repo / "site"
    existing = out / relative
    existing.parent.mkdir(parents=True)
    existing.write_text("Existing content\n")

    assert cli.main(["build-site", "--run", "batch", "--out-dir", str(out), "--overwrite"]) == 2
    captured = capsys.readouterr()
    assert "not a managed Cra-Bench site directory" in captured.err and not captured.out
    assert existing.read_text() == "Existing content\n"
    assert not (out / "index.html").exists()


def test_synthetic_release_scale_inventory_and_payload_budgets(repo):
    catalog = load_task_catalog(repo)
    contenders = ("cra_mcp_std", "playwright_mcp_std", "chrome_devtools_mcp_std", "browser_use_mcp_repl",
                  "agent_browser_std", "ardia_repl", "egolite_repl", "cra_mcp_repl", "cra_cli_std", "cra_cli_repl")
    path = batch(repo, "synthetic_release", records(catalog.release_ids, contenders))
    out, manifest, summary = site(repo, "site", path)
    entry, = manifest["runs"]
    counts = entry["counts"]
    assert (counts["tasks"], counts["trials"], counts["main_contenders"], counts["ablation_contenders"]) == (118, 1180, 7, 3)
    expected_data = {"data/manifest.json", entry["bundle_path"],
                     *(f"{entry['tasks_dir']}/{task}.json" for task in catalog.release_ids)}
    assert len(expected_data) == 120
    found = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    assert found == {*expected_data, *ASSET_FILES, ".nojekyll"}
    for filename in expected_data:
        limit = (MAX_MANIFEST_BYTES if filename == "data/manifest.json" else
                 MAX_BUNDLE_BYTES if filename == entry["bundle_path"] else MAX_SHARD_BYTES)
        assert 0 < (out / filename).stat().st_size <= limit
    assert summary["total_bytes"] == sum((out / file).stat().st_size for file in found) <= MAX_SITE_BYTES
    assert summary["files_written"] == len(found)


def test_cli_success_and_gate_error(repo, monkeypatch, capsys):
    monkeypatch.setattr(cli, "repo_root_from_file", lambda: repo)
    row, = records(["ardia_01_booking_wizard"])
    # An ID that matches another CLI command still works as a --run argument.
    batch(repo, "l0", [row])
    out = repo / "site"
    args = ["build-site", "--run", "l0", "--out-dir", str(out)]
    assert cli.main(args + ["--label", "1=Top=Label", "--version", "1=demo", "--git-sha", "1=abc123",
                            "--timestamp", "1=2026-01-01T02:03:04Z"]) == 0
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert not captured.err and summary["mode"] == "public"
    entry, = read_json(Path(summary["manifest_path"]))["runs"]
    assert [entry[k] for k in ("label", "version", "git_sha", "timestamp")] == [
        "Top=Label", "demo", "abc123", "2026-01-01T02:03:04Z",
    ]
    assert "noindex" not in (out / "index.html").read_text()
    deny_file = repo / "deny.txt"
    deny_file.write_text("<!doctype html>\n")
    assert cli.main(args + ["--overwrite", "--extra-deny-file", str(deny_file)]) == 1
    captured = capsys.readouterr()
    assert "Site sanitize gate failed" in captured.err and not captured.out
    batch(repo, "blocked", [{**row, "judge_verdict": "DISPUTED"}])
    args[2] = "blocked"
    assert cli.main(args + ["--overwrite"]) == 1
    captured = capsys.readouterr()
    assert "Site publication blocked" in captured.err and not captured.out
    assert cli.main(args + ["--overwrite", "--preview"]) == 0
    assert json.loads(capsys.readouterr().out)["mode"] == "preview"


def test_cli_bad_input_data_and_id(repo, monkeypatch, capsys):
    monkeypatch.setattr(cli, "repo_root_from_file", lambda: repo)
    out = repo / "site"
    args = ["build-site", "--run", "batch", "--out-dir", str(out)]
    assert cli.main(args) == 2
    captured = capsys.readouterr()
    assert "Expected exactly one directory for run ID" in captured.err and not captured.out
    path = batch(repo, "batch", records(["ardia_01_booking_wizard"]))
    (path / "runs_verified.jsonl").write_text("{not-json}\n")
    assert cli.main(args) == 1
    captured = capsys.readouterr()
    assert "build-site:" in captured.err and not captured.out and not out.exists()


@pytest.mark.parametrize(("overrides", "message"), [
    (["--label", "malformed"], "expects N=VALUE"),
    (["--label", "0=caption"], "does not select an explicit --run"),
    (["--version", "2=v2"], "does not select an explicit --run"),
    (["--label", "1=one", "--label", "01=two"], "Duplicate --label"),
    (["--timestamp", "1=2026-02-30T00:00:00Z"], "expects a UTC RFC 3339 timestamp"),
    (["--git-sha", "1=not-hex"], "expects a hexadecimal commit SHA"),
])
def test_cli_invalid_overrides(repo, monkeypatch, capsys, overrides, message):
    monkeypatch.setattr(cli, "repo_root_from_file", lambda: repo)
    out = repo / "site"
    assert cli.main(["build-site", "--run", "example", "--out-dir", str(out), *overrides]) == 2
    captured = capsys.readouterr()
    assert message in captured.err and not captured.out and not out.exists()
