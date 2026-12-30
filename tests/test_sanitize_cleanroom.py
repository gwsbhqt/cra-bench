"""Tests for scripts/check-sanitize.py and scripts/export-cleanroom.py.

Note: all synthetic sensitive payloads (paths, keys, emails, private IPs, and
custom deny terms) are assembled dynamically at runtime so this test file itself
remains clean when scanned by check-sanitize.py.
"""

from __future__ import annotations

import getpass
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
CHECKER = REPO_ROOT / "scripts" / "check-sanitize.py"
EXPORTER = REPO_ROOT / "scripts" / "export-cleanroom.py"


def _run_checker(
    root: Path,
    *extra_args: str,
    env_override: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("BENCH_SANITIZE_EXTRA_DENY", None)
    if env_override:
        env.update(env_override)
    return subprocess.run(
        [sys.executable, str(CHECKER), "--root", str(root), *extra_args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        check=False,
    )


def _init_git_repo(
    repo: Path,
    *,
    user_name: str = "Bench Tester",
    user_email: str = "tester@example.com",
) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, stdout=subprocess.DEVNULL)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", user_name], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", user_email], check=True)


def _commit_all(
    repo: Path,
    message: str,
    *,
    user_name: str = "Bench Tester",
    user_email: str = "tester@example.com",
) -> None:
    env = os.environ.copy()
    env.update(
        {
            "GIT_AUTHOR_NAME": user_name,
            "GIT_AUTHOR_EMAIL": user_email,
            "GIT_COMMITTER_NAME": user_name,
            "GIT_COMMITTER_EMAIL": user_email,
        }
    )
    subprocess.run(["git", "-C", str(repo), "add", "--all"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "--no-gpg-sign", "-m", message],
        check=True,
        env=env,
        stdout=subprocess.DEVNULL,
    )


def test_clean_workspace_and_history_pass(tmp_path: Path) -> None:
    repo = tmp_path / "clean_repo"
    _init_git_repo(repo, user_email="12345+neutral@users.noreply.github.com")
    (repo / "README.md").write_text(
        "Neutral open-source benchmark.\n"
        "Endpoint placeholder: https://api.example.com/v1\n"
        "Local loopback: http://127.0.0.1:8080\n"
        "Asset icon@2x.png and scoped pkg @playwright/mcp\n"
        "Docker bridge: host.docker.internal\n",
        encoding="utf-8",
    )
    (repo / "runs").mkdir()
    (repo / "runs" / "summary.md").write_text(
        "Model: example-flash-v1\nPass rate: 80%\nContact: docs@example.org\n",
        encoding="utf-8",
    )
    _commit_all(repo, "Initial clean commit", user_email="12345+neutral@users.noreply.github.com")

    report_path = tmp_path / "clean_report.json"
    res = _run_checker(
        repo,
        "--check-git-history",
        "--no-runtime-probe",
        "--json-report",
        str(report_path),
    )
    assert res.returncode == 0, res.stdout + res.stderr
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["status"] == "PASS"
    assert report["finding_count"] == 0
    assert report["scanned_commits"] == 1


@pytest.mark.parametrize(
    ("rule_expected", "payload_fn"),
    [
        ("unix_user_home_path", lambda: "/" + "Users" + "/" + "synthetic_person/project"),
        ("unix_user_home_path", lambda: "/" + "home" + "/" + "synthetic_person/work"),
        ("windows_user_home_path", lambda: "C:" + "\\" + "Users" + "\\" + "synthetic_person" + "\\" + "docs"),
        ("personal_agent_dir_path", lambda: "~/" + ".agents" + "/" + "skills/demo"),
        ("personal_agent_dir_path", lambda: "~/" + ".gemini" + "/" + "config.json"),
        ("personal_agent_dir_path", lambda: "~/" + ".pi" + "/" + "agent/settings.json"),
        ("personal_agent_dir_path", lambda: "~/" + ".claude" + "/" + "CLAUDE.md"),
        ("openai_like_api_key", lambda: "sk" + "-" + "AbCdEfGhIjKlMnOpQrStUvWx1234"),
        ("github_token", lambda: "ghp" + "_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"),
        ("github_token", lambda: "github" + "_pat_" + "11ABCDEFG0123456789abcdefghijk"),
        ("aws_access_key", lambda: "AKIA" + "0123456789ABCDEF"),
        ("private_key_header", lambda: "-----BEGIN " + "RSA PRIVATE" + " KEY-----"),
        ("bearer_literal_token", lambda: "Bearer " + "Zx9Yw8Vu7Ts6Rq5Po4Nm3Lk2Ji1"),
        ("env_secret_assignment", lambda: "API" + "_KEY=" + "9a8b7c6d5e4f3a2b1c0d9e8f7a6b"),
        ("non_example_email", lambda: "alice" + "@" + "contoso-private.org"),
        ("private_ipv4_address", lambda: "192" + ".168" + ".42" + ".17"),
        ("internal_private_domain", lambda: "https://" + "gateway" + "." + "internal/v1"),
    ],
)
def test_structural_rules_detect_and_mask_secrets(
    tmp_path: Path,
    rule_expected: str,
    payload_fn,
) -> None:
    payload = payload_fn()
    target = tmp_path / "dirty"
    target.mkdir()
    (target / "sample.txt").write_text(f"value = {payload}\n", encoding="utf-8")

    report_path = tmp_path / "report.json"
    res = _run_checker(target, "--no-runtime-probe", "--json-report", str(report_path))
    assert res.returncode == 1, f"Expected failure for {rule_expected}, got {res.returncode}: {res.stdout}"
    # Verify raw secret/path is NEVER leaked in stdout or JSON report
    assert payload not in res.stdout
    raw_report = report_path.read_text(encoding="utf-8")
    assert payload not in raw_report

    report = json.loads(raw_report)
    rules = {f["rule"] for f in report["findings"]}
    assert rule_expected in rules
    assert all(f["line"] == 1 for f in report["findings"])


def test_runtime_probe_catches_current_user_without_echoing_it(tmp_path: Path) -> None:
    username = getpass.getuser()
    if len(username) < 3 or username.lower() in {"root", "admin", "user", "runner", "ubuntu"}:
        pytest.skip("Current OS username is generic/too short for runtime probe test")

    target = tmp_path / "runtime_leak"
    target.mkdir()
    (target / "notes.md").write_text(f"Owner handle: {username}\n", encoding="utf-8")

    report_path = tmp_path / "rt_report.json"
    res = _run_checker(target, "--json-report", str(report_path))
    assert res.returncode == 1
    assert username not in res.stdout
    raw_report = report_path.read_text(encoding="utf-8")
    assert username not in raw_report
    report = json.loads(raw_report)
    assert any(f["rule"] == "runtime_username" for f in report["findings"])


def test_extra_deny_file_and_env_var_and_reports_dir(tmp_path: Path) -> None:
    secret_codename = "zephyr" + "proxy" + "99"
    regex_term = "codename" + "_[0-9]{4}"

    deny_file = tmp_path / "private_deny.txt"
    deny_file.write_text(
        f"# Private comment line\n\n{secret_codename}\nre:{regex_term}\n",
        encoding="utf-8",
    )

    target = tmp_path / "report_scan"
    (target / "runs").mkdir(parents=True)
    (target / "runs" / "eval.html").write_text(
        f"<p>Router used: {secret_codename}</p>\n", encoding="utf-8"
    )
    (target / "runs" / "eval.json").write_text(
        json.dumps({"tag": "codename" + "_2048"}), encoding="utf-8"
    )

    res = _run_checker(
        target,
        "--no-runtime-probe",
        "--extra-deny-file",
        str(deny_file),
    )
    assert res.returncode == 1
    assert secret_codename not in res.stdout
    assert "extra_deny_file" in res.stdout

    env_term = "internal" + "router" + "xyz"
    (target / "runs" / "eval.md").write_text(f"notes: {env_term}\n", encoding="utf-8")
    res_env = _run_checker(
        target,
        "--no-runtime-probe",
        env_override={"BENCH_SANITIZE_EXTRA_DENY": f"unused_token, {env_term}"},
    )
    assert res_env.returncode == 1
    assert env_term not in res_env.stdout
    assert "extra_deny_env" in res_env.stdout


def test_git_history_catches_deleted_secret_and_unsafe_email(tmp_path: Path) -> None:
    repo = tmp_path / "hist_repo"
    bad_email = "dev" + "@" + "private-corp.org"
    fake_key = "sk" + "-" + "SecretHistoryKey1234567890"
    _init_git_repo(repo, user_name="Dev One", user_email=bad_email)

    secret_file = repo / "config.txt"
    secret_file.write_text(f"key={fake_key}\n", encoding="utf-8")
    _commit_all(repo, "Add config", user_name="Dev One", user_email=bad_email)

    # Remove secret in a second commit; workspace is now clean, history is NOT.
    secret_file.write_text("key=<placeholder>\n", encoding="utf-8")
    _commit_all(repo, "Remove secret", user_name="Dev One", user_email="123+dev@users.noreply.github.com")

    ws_only = _run_checker(repo, "--no-runtime-probe")
    assert ws_only.returncode == 0

    with_hist = _run_checker(repo, "--no-runtime-probe", "--check-git-history")
    assert with_hist.returncode == 1
    assert fake_key not in with_hist.stdout
    assert bad_email not in with_hist.stdout
    assert "openai_like_api_key" in with_hist.stdout
    assert "non_example_email" in with_hist.stdout


def test_export_cleanroom_excludes_sensitive_files_and_verifies_new_repo(tmp_path: Path) -> None:
    src = tmp_path / "src_repo"
    dst = tmp_path / "cleanroom_repo"
    report_path = tmp_path / "export_report.json"

    _init_git_repo(src, user_email="999+orig@users.noreply.github.com")
    # Tracked legitimate files + templates + executable script
    (src / "README.md").write_text("# Clean Project\n", encoding="utf-8")
    (src / ".env.example").write_text("API_KEY=your_key_here\n", encoding="utf-8")
    (src / "bench.local.yaml.example").write_text("base_url: https://api.example.com/v1\n", encoding="utf-8")
    script = src / "scripts" / "hello.sh"
    script.parent.mkdir(parents=True)
    script.write_text("#!/usr/bin/env bash\necho ok\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)

    # Even if accidentally tracked, these must be stripped by cleanroom denylist
    (src / ".env.local").write_text("API_KEY=placeholder\n", encoding="utf-8")
    (src / "bench.local.yaml").write_text("base_url: https://api.example.com/v1\n", encoding="utf-8")
    (src / "custom.local.json").write_text("{}\n", encoding="utf-8")
    (src / "runs").mkdir()
    (src / "runs" / "output.json").write_text("{}\n", encoding="utf-8")
    (src / ".DS_Store").write_text("meta\n", encoding="utf-8")
    (src / "__pycache__").mkdir()
    (src / "__pycache__" / "mod.pyc").write_bytes(b"\x00\x01")
    _commit_all(src, "Initial source commit", user_email="999+orig@users.noreply.github.com")

    # Add untracked private files/dirs that must never be copied
    (src / "untracked_secret.txt").write_text("sk" + "-" + "UntrackedSecret1234567890", encoding="utf-8")
    (src / ".venv").mkdir()
    (src / ".venv" / "pyvenv.cfg").write_text("home = /nonexistent\n", encoding="utf-8")
    (src / "node_modules").mkdir()
    (src / "node_modules" / "pkg.js").write_text("module.exports = {}\n", encoding="utf-8")

    proc = subprocess.run(
        [
            sys.executable,
            str(EXPORTER),
            "--src",
            str(src),
            "--dst",
            str(dst),
            "--git-user",
            "Cleanroom Maintainer",
            "--git-email",
            "424242+maintainer@users.noreply.github.com",
            "--json-report",
            str(report_path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert dst.is_dir()

    # Included files exist (including *.example templates and executable bit)
    assert (dst / "README.md").is_file()
    assert (dst / ".env.example").is_file()
    assert (dst / "bench.local.yaml.example").is_file()
    assert (dst / "scripts" / "hello.sh").is_file()
    assert os.access(dst / "scripts" / "hello.sh", os.X_OK)

    # Excluded files/dirs do NOT exist
    for forbidden in (
        ".env.local",
        "bench.local.yaml",
        "custom.local.json",
        "runs",
        ".DS_Store",
        "__pycache__",
        "untracked_secret.txt",
        ".venv",
        "node_modules",
    ):
        assert not (dst / forbidden).exists(), f"Forbidden path leaked: {forbidden}"

    # Verify fresh single-commit git history with noreply identity
    log = subprocess.run(
        ["git", "-C", str(dst), "log", "--format=%an|%ae"],
        stdout=subprocess.PIPE,
        text=True,
        check=True,
    ).stdout.strip().splitlines()
    assert log == ["Cleanroom Maintainer|424242+maintainer@users.noreply.github.com"]

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["verified"] is True
    assert report["workspace_sanitize"]["finding_count"] == 0
    assert report["history_sanitize"]["finding_count"] == 0
    assert report["excluded_tracked_count"] >= 6


def test_export_cleanroom_aborts_and_deletes_dst_on_leak(tmp_path: Path) -> None:
    src = tmp_path / "leaky_src"
    dst = tmp_path / "aborted_dst"
    fake_token = "sk" + "-" + "LeakyTrackedToken1234567890"
    _init_git_repo(src, user_email="123+orig@users.noreply.github.com")
    (src / "leaky.py").write_text(f"TOKEN = '{fake_token}'\n", encoding="utf-8")
    _commit_all(src, "Commit leak", user_email="123+orig@users.noreply.github.com")

    proc = subprocess.run(
        [
            sys.executable,
            str(EXPORTER),
            "--src",
            str(src),
            "--dst",
            str(dst),
            "--git-user",
            "Cleanroom",
            "--git-email",
            "123+clean@users.noreply.github.com",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    assert not dst.exists(), "Destination directory must be deleted when sanitize fails"
    assert fake_token not in proc.stdout
    assert fake_token not in proc.stderr


def test_export_cleanroom_aborts_on_extra_deny_file_hit(tmp_path: Path) -> None:
    src = tmp_path / "priv_src"
    dst = tmp_path / "priv_dst"
    priv_word = "cobalt" + "gateway" + "77"
    deny_file = tmp_path / "deny.txt"
    deny_file.write_text(priv_word + "\n", encoding="utf-8")

    _init_git_repo(src, user_email="123+orig@users.noreply.github.com")
    (src / "app.py").write_text(f"host = '{priv_word}'\n", encoding="utf-8")
    _commit_all(src, "Add private term", user_email="123+orig@users.noreply.github.com")

    proc = subprocess.run(
        [
            sys.executable,
            str(EXPORTER),
            "--src",
            str(src),
            "--dst",
            str(dst),
            "--git-user",
            "Cleanroom",
            "--git-email",
            "123+clean@users.noreply.github.com",
            "--extra-deny-file",
            str(deny_file),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    assert not dst.exists()
    assert priv_word not in proc.stderr


def test_export_cleanroom_rejects_unsafe_git_email(tmp_path: Path) -> None:
    src = tmp_path / "src_email"
    dst = tmp_path / "dst_email"
    _init_git_repo(src, user_email="123+orig@users.noreply.github.com")
    (src / "README.md").write_text("ok\n", encoding="utf-8")
    _commit_all(src, "init", user_email="123+orig@users.noreply.github.com")

    proc = subprocess.run(
        [
            sys.executable,
            str(EXPORTER),
            "--src",
            str(src),
            "--dst",
            str(dst),
            "--git-user",
            "Unsafe",
            "--git-email",
            "person" + "@" + "realcompany.org",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert proc.returncode == 2
    assert not dst.exists()


def test_own_scripts_docs_and_test_are_clean() -> None:
    for rel in ("scripts", "docs", "tests/test_sanitize_cleanroom.py"):
        target = REPO_ROOT / rel
        res = _run_checker(target)
        assert res.returncode == 0, f"Sanitize check failed on {rel}:\n{res.stdout}\n{res.stderr}"
