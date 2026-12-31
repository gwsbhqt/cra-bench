"""Tests for open-source Harbor task package format, assembly, drift guard, and verifier."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

from cra_bench.harbor import (
    GOLDEN_SNAPSHOT_TASKS,
    HARBOR_VERSION,
    assemble_harbor_task,
    check_golden_snapshot_drift,
    discover_harbor_tasks,
    export_harbor_bundle,
    find_harbor_task_dir,
    load_all_harbor_tasks,
    parse_harbor_task,
    render_task_toml,
    validate_harbor_path,
)
from cra_bench.harbor.verifier import run_verifier

REPO_ROOT = Path(__file__).resolve().parents[1]
SUITES_DIR = REPO_ROOT / "suites"


def test_all_210_harbor_tasks_validate_cleanly() -> None:
    result = validate_harbor_path(SUITES_DIR)
    assert result.ok, f"Harbor validation errors: {result.to_dict()}"
    assert result.task_count == 210
    assert result.warnings == []

    tasks = load_all_harbor_tasks(REPO_ROOT)
    assert len(tasks) == 210
    assert len({t["task_id"] for t in tasks}) == 210

    pkgs = discover_harbor_tasks(SUITES_DIR)
    assert all(p.version == HARBOR_VERSION for p in pkgs)


def test_golden_snapshots_match_templates_byte_for_byte() -> None:
    assert len(GOLDEN_SNAPSHOT_TASKS) == 3
    drifts: list[str] = []
    for tid in sorted(GOLDEN_SNAPSHOT_TASKS):
        tdir = find_harbor_task_dir(tid, repo_root=REPO_ROOT)
        assert tdir is not None, f"Golden snapshot missing: {tid}"
        drifts.extend(check_golden_snapshot_drift(tdir))
    assert drifts == []


def test_real_time_assembly_task_override_precedence() -> None:
    pkgs = discover_harbor_tasks(SUITES_DIR / "l1c_real_v2")
    assert len(pkgs) == 28
    sample = pkgs[0]
    assembled = assemble_harbor_task(sample)
    by_path = assembled.by_path()
    eval_script = sample.cra_meta["check_spec"]["eval_script"]
    assert f"tests/{eval_script}" in by_path
    assert by_path[f"tests/{eval_script}"].source == "task"
    assert by_path["tests/test.sh"].source == "assembled"
    assert by_path["environment/setup.sh"].source == "assembled"
    assert by_path["tests/verify.py"].source == "assembled"


def test_toml_roundtrip_preserves_nulls_and_nested_lists(tmp_path: Path) -> None:
    spec = next(t for t in load_all_harbor_tasks(REPO_ROOT) if t["task_id"] == "l1b_wa_04_shopping")
    assert spec["check_spec"]["expected_records"] == [{"status": "canceled", "arrival_date": None}]
    tdir = tmp_path / "l1b_wa_04_shopping"
    tdir.mkdir()
    (tdir / "task.toml").write_text(render_task_toml(spec), encoding="utf-8")
    (tdir / "instruction.md").write_text(spec["prompt"] + "\n", encoding="utf-8")
    assert parse_harbor_task(tdir).to_task_spec() == spec


def test_unified_verifier_and_test_sh_emit_standard_rewards(tmp_path: Path) -> None:
    task_dir = find_harbor_task_dir("ardia_01_booking_wizard", repo_root=REPO_ROOT)
    assert task_dir is not None
    spec = parse_harbor_task(task_dir).to_task_spec()
    inp = tmp_path / "input.json"
    inp.write_text(json.dumps({"task_spec": spec, "state_snapshot": {}}), encoding="utf-8")

    logs_a = tmp_path / "logs_a"
    passed, payload = run_verifier(inp, logs_dir=logs_a)
    assert passed is False
    assert payload["score"] == 0.0
    assert (logs_a / "reward.txt").read_text(encoding="utf-8").strip() == "0"
    assert json.loads((logs_a / "reward.json").read_text(encoding="utf-8"))["task_id"] == "ardia_01_booking_wizard"

    logs_b = tmp_path / "logs_b"
    env = dict(os.environ)
    env["HARBOR_INPUT_JSON"] = str(inp)
    env["HARBOR_LOGS_DIR"] = str(logs_b)
    env["HARBOR_PYTHON_BIN"] = os.environ.get("HARBOR_PYTHON_BIN", str(REPO_ROOT / ".venv" / "bin" / "python"))
    proc = subprocess.run(["bash", str(task_dir / "tests" / "test.sh")], env=env, capture_output=True, text=True)
    assert proc.returncode == 1
    assert (logs_b / "reward.txt").read_text(encoding="utf-8").strip() == "0"
    assert json.loads((logs_b / "reward.json").read_text(encoding="utf-8"))["verifier_protocol"] == "cra_bench_harbor_v1"


def test_deterministic_tar_gz_bundle_export(tmp_path: Path) -> None:
    r1 = export_harbor_bundle(SUITES_DIR / "l1a_ardia_anchor", tmp_path / "b1", tar_gz=True)
    r2 = export_harbor_bundle(SUITES_DIR / "l1a_ardia_anchor", tmp_path / "b2", tar_gz=True)
    assert r1["task_count"] == 8
    h1 = hashlib.sha256(Path(str(r1["tar_gz"])).read_bytes()).hexdigest()
    h2 = hashlib.sha256(Path(str(r2["tar_gz"])).read_bytes()).hexdigest()
    assert h1 == h2
