"""Security, key-isolation proxy, Seatbelt hardening, env hygiene, and P0-09/P1-12/P1-14 tests."""

from __future__ import annotations

import gzip
import http.server
import json
import os
import plistlib
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import psutil
import pytest

from cra_bench.config import (
    MIN_JUDGE_MAX_TOKENS,
    BenchConfig,
    JudgeConfig,
    LLMConfig,
    load_bench_config,
    same_origin,
    write_isolated_pi_agent_dir,
)
from cra_bench.harness.contenders import (
    BenchMcpd,
    SkillLoadError,
    _clean_env,
    _detect_cra_build_identity,
    _read_cli_skill,
    build_contender_launch_plan,
    resolve_pinned_chromium,
    sanitize_browser_use_env,
)
from cra_bench.harness.llm_proxy import LocalLLMProxy
from cra_bench.harness.ports import (
    PortLeaseManager,
    make_safe_session_name,
    safe_batch_hash,
)
from cra_bench.harness.sandbox import (
    ProcessRegistry,
    RunSandbox,
    UnsandboxedExecutionError,
    batch_dir_slug,
    build_seatbelt_profile,
    resolve_sandbox_mode,
    wrap_with_seatbelt,
)
from cra_bench.scoring.archive import (
    PublishGateError,
    SanitizeGateError,
    publish_run,
)
from cra_bench.scoring.llm_judge import _default_openai_http_post
from cra_bench.scoring.sanitizer import (
    RuntimeSanitizer,
    sanitize_grading_trace_for_public_archive,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_executable(path: Path, body: str = "#!/bin/sh\necho ok\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


# ---------------------------------------------------------------------------
# 1. LocalLLMProxy end-to-end (P0-10)
# ---------------------------------------------------------------------------


def test_local_llm_proxy_auth_key_injection_json_and_sse() -> None:
    received: list[dict[str, Any]] = []
    real_upstream_key = "real-upstream-secret-" + secrets.token_hex(8)

    class _MockUpstream(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or "0")
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            payload = json.loads(raw_body.decode("utf-8"))
            received.append(
                {
                    "path": self.path,
                    "auth": self.headers.get("Authorization"),
                    "custom": self.headers.get("X-Bench-Trace"),
                    "payload": payload,
                }
            )
            if payload.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                events = [
                    b'data: {"choices":[{"delta":{"content":"hello "}}]}\n\n',
                    b'data: {"choices":[{"delta":{"content":"world"}}]}\n\n',
                    b"data: [DONE]\n\n",
                ]
                for evt in events:
                    self.wfile.write(evt)
                    self.wfile.flush()
                    time.sleep(0.02)
                return

            body = json.dumps(
                {
                    "id": "chatcmpl-test",
                    "choices": [{"message": {"role": "assistant", "content": "proxied-ok"}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 4},
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()

    upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockUpstream)
    up_port = upstream.server_address[1]
    up_thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    up_thread.start()

    try:
        upstream_url = f"http://127.0.0.1:{up_port}/api/v1"
        with LocalLLMProxy(
            upstream_url,
            real_upstream_key,
            extra_headers={"X-Bench-Trace": "isolated-run"},
            timeout_s=10.0,
        ) as proxy:
            assert proxy.port > 0
            assert proxy.local_base_url == f"http://127.0.0.1:{proxy.port}/v1"
            assert real_upstream_key not in proxy.session_token
            assert str(up_port) not in proxy.local_base_url

            # A. Missing Authorization header -> 401 without hitting upstream
            req_no_auth = urllib.request.Request(
                f"{proxy.local_base_url}/chat/completions",
                data=b'{"model":"m"}',
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with pytest.raises(urllib.error.HTTPError) as exc_no_auth:
                urllib.request.urlopen(req_no_auth, timeout=5)
            assert exc_no_auth.value.code == 401
            assert len(received) == 0

            # B. Wrong bearer token -> 401 without hitting upstream
            req_bad = urllib.request.Request(
                f"{proxy.local_base_url}/chat/completions",
                data=b'{"model":"m"}',
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer wrong-token-value",
                },
                method="POST",
            )
            with pytest.raises(urllib.error.HTTPError) as exc_bad:
                urllib.request.urlopen(req_bad, timeout=5)
            assert exc_bad.value.code == 401
            assert len(received) == 0

            # C. Valid session_token -> regular JSON response, upstream sees real key (not session_token)
            req_json = urllib.request.Request(
                f"{proxy.local_base_url}/chat/completions",
                data=json.dumps({"model": "test-m", "stream": False}).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {proxy.session_token}",
                },
                method="POST",
            )
            with urllib.request.urlopen(req_json, timeout=5) as resp:
                assert resp.status == 200
                data = json.loads(resp.read().decode("utf-8"))
            assert data["choices"][0]["message"]["content"] == "proxied-ok"
            assert len(received) == 1
            assert received[0]["path"] == "/api/v1/chat/completions"
            assert received[0]["auth"] == f"Bearer {real_upstream_key}"
            assert received[0]["custom"] == "isolated-run"
            assert proxy.session_token not in str(received[0])

            # D. Streaming SSE -> chunks arrive cleanly in order
            req_sse = urllib.request.Request(
                f"{proxy.local_base_url}/chat/completions",
                data=json.dumps({"model": "test-m", "stream": True}).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {proxy.session_token}",
                },
                method="POST",
            )
            with urllib.request.urlopen(req_sse, timeout=5) as resp:
                assert resp.status == 200
                assert "text/event-stream" in (resp.headers.get("Content-Type") or "")
                sse_lines = [line.decode("utf-8") for line in resp]
            joined_sse = "".join(sse_lines)
            assert '"content":"hello "' in joined_sse
            assert '"content":"world"' in joined_sse
            assert "data: [DONE]" in joined_sse
            assert len(received) == 2
            assert received[1]["auth"] == f"Bearer {real_upstream_key}"

            # E. Isolated pi config written for proxied LLM never writes real key/URL to disk
            with tempfile.TemporaryDirectory() as td:
                proxied_llm = LLMConfig(
                    base_url=proxy.local_base_url,
                    api_key=proxy.session_token,
                    model_id="test-m",
                )
                agent_dir = write_isolated_pi_agent_dir(Path(td) / "pi_cfg", proxied_llm)
                for fname in ("models.json", "auth.json", "settings.json"):
                    raw_txt = (agent_dir / fname).read_text(encoding="utf-8")
                    assert real_upstream_key not in raw_txt
                    assert upstream_url not in raw_txt
    finally:
        upstream.shutdown()
        upstream.server_close()


# ---------------------------------------------------------------------------
# 2. Tightened Seatbelt & Non-macOS Opt-In (P0-10)
# ---------------------------------------------------------------------------


def test_seatbelt_profile_denies_host_private_dirs_and_enforces_kernel_isolation(
    tmp_path: Path,
) -> None:
    fake_home = tmp_path / "fake_home"
    private_rel_paths = [
        "Documents",
        "Desktop",
        "Downloads",
        ".ssh",
        ".aws",
        ".gnupg",
        ".kube",
        ".config",
        ".gemini",
        ".prime",
        ".netrc",
        ".npmrc",
        ".pypirc",
        ".git-credentials",
        "Library/Keychains",
        "Library/Application Support",
        "Library/Cookies",
        "Library/Safari",
        "Library/Mail",
        "Library/Messages",
        "Library/Calendars",
        "Library/Contacts",
    ]
    for rel in private_rel_paths:
        target = fake_home / rel
        if rel.startswith(".") and rel in {".netrc", ".npmrc", ".pypirc", ".git-credentials"}:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("SECRET_DOTFILE_TOKEN", encoding="utf-8")
        else:
            target.mkdir(parents=True, exist_ok=True)
            (target / "secret.txt").write_text(f"SECRET_{rel}", encoding="utf-8")

    sb_root = Path("/tmp/cb_sec_" + secrets.token_hex(3))
    try:
        sb = RunSandbox.create(
            batch_id="sec-test-batch",
            run_id="r1",
            sandbox_root=sb_root,
            repo_root=REPO_ROOT,
            results_dir=REPO_ROOT / "runs",
            user_home=fake_home,
        )
        profile_text = sb.seatbelt_profile.read_text(encoding="utf-8")
        for rel in private_rel_paths:
            assert str((fake_home / rel).resolve()) in profile_text

        # Required runtime paths stay explicitly readable
        for runtime_rel in ("node_modules", ".tools", ".venv", "extensions/pi-mcp-single.ts"):
            assert str((REPO_ROOT / runtime_rel).resolve()) in profile_text

        # Real kernel enforcement check on macOS
        if sys.platform == "darwin" and shutil.which("sandbox-exec"):
            assert sb.sandbox_mode == "seatbelt"
            own_file = sb.workdir / "allowed.txt"
            own_file.write_text("ALLOWED_CONTENT", encoding="utf-8")
            ok_res = subprocess.run(
                wrap_with_seatbelt(["/bin/cat", str(own_file)], sb.seatbelt_profile),
                capture_output=True,
                text=True,
                check=False,
            )
            assert ok_res.returncode == 0
            assert "ALLOWED_CONTENT" in ok_res.stdout

            for probe in (
                fake_home / "Documents" / "secret.txt",
                fake_home / ".ssh" / "secret.txt",
                fake_home / "Library" / "Keychains" / "secret.txt",
                fake_home / "Library" / "Application Support" / "secret.txt",
                fake_home / ".netrc",
                fake_home / ".config" / "secret.txt",
            ):
                blocked = subprocess.run(
                    wrap_with_seatbelt(["/bin/cat", str(probe)], sb.seatbelt_profile),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                assert blocked.returncode != 0, f"Expected Seatbelt to deny reading {probe}"
                assert "SECRET_" not in blocked.stdout
    finally:
        shutil.rmtree(sb_root, ignore_errors=True)


def test_non_macos_requires_explicit_unsandboxed_opt_in(tmp_path: Path) -> None:
    profile = tmp_path / "dummy.sb"
    profile.write_text("(version 1)\n(allow default)\n", encoding="utf-8")

    # Without opt-in, non-macOS MUST raise UnsandboxedExecutionError (never silently run unprotected)
    with pytest.raises(UnsandboxedExecutionError):
        resolve_sandbox_mode(enabled=True, allow_unsandboxed=False, platform="linux", env={})

    with pytest.raises(UnsandboxedExecutionError):
        wrap_with_seatbelt(["/bin/echo", "hi"], profile, enabled=True, platform="linux", env={})

    sb_root = Path("/tmp/cb_nonmac_" + secrets.token_hex(3))
    try:
        with pytest.raises(UnsandboxedExecutionError):
            RunSandbox.create(
                batch_id="b-linux",
                run_id="r1",
                sandbox_root=sb_root,
                repo_root=REPO_ROOT,
                platform="linux",
                env={},
            )

        # Explicit allow_unsandboxed=True succeeds with sandbox_mode="unsandboxed"
        sb1 = RunSandbox.create(
            batch_id="b-linux",
            run_id="r1",
            sandbox_root=sb_root,
            repo_root=REPO_ROOT,
            platform="linux",
            allow_unsandboxed=True,
            env={},
        )
        assert sb1.sandbox_mode == "unsandboxed"
        assert wrap_with_seatbelt(
            ["/bin/echo", "hi"], profile, enabled=True, allow_unsandboxed=True, platform="linux", env={}
        ) == ["/bin/echo", "hi"]

        # Explicit env CRA_BENCH_ALLOW_UNSANDBOXED=1 also opts in cleanly
        sb2 = RunSandbox.create(
            batch_id="b-linux",
            run_id="r2",
            sandbox_root=sb_root,
            repo_root=REPO_ROOT,
            platform="linux",
            env={"CRA_BENCH_ALLOW_UNSANDBOXED": "1"},
        )
        assert sb2.sandbox_mode == "unsandboxed"
    finally:
        shutil.rmtree(sb_root, ignore_errors=True)


# ---------------------------------------------------------------------------
# 3. Clean Env, TZ=UTC, Skill Load Failure, Strict Chromium, Cra SHA (P1-12)
# ---------------------------------------------------------------------------


def test_clean_env_strips_host_secrets_and_injects_utc_tz(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-" + "fake-openai-1234567890")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-fake-secret-0987654321")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-" + "ant-fake-999999")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_" + "fake_token_xyz")
    monkeypatch.setenv("BENCH_LLM_API_KEY", "bench-fake-key-abc")
    monkeypatch.setenv("CUSTOM_INTERNAL_TOKEN", "should-not-leak")

    cleaned = _clean_env(extra={"CRA_TEST_BACKGROUND": "1"})
    for leaked in (
        "OPENAI_API_KEY",
        "AWS_SECRET_ACCESS_KEY",
        "ANTHROPIC_API_KEY",
        "GITHUB_TOKEN",
        "BENCH_LLM_API_KEY",
        "CUSTOM_INTERNAL_TOKEN",
    ):
        assert leaked not in cleaned
    assert cleaned["TZ"] == "UTC"
    assert cleaned["CRA_TEST_BACKGROUND"] == "1"

    # sanitize_browser_use_env also uses strict allowlist and keeps TZ=UTC
    bu_env = sanitize_browser_use_env(
        {"OPENAI_API_KEY": "sk-leak", "RANDOM_SECRET": "nope", "PATH": "/usr/bin:/bin"},
        tmp_path / "home",
        tmp_path / "profile",
    )
    assert "OPENAI_API_KEY" not in bu_env
    assert "RANDOM_SECRET" not in bu_env
    assert bu_env["TZ"] == "UTC"


def test_cli_skill_load_failure_raises_and_cra_build_identity_records_sha(tmp_path: Path) -> None:
    # Failing CLI skill command must raise SkillLoadError (never silently return "")
    failing_bin = _make_executable(tmp_path / "bad-cli", "#!/bin/sh\nexit 1\n")
    with pytest.raises(SkillLoadError):
        _read_cli_skill(str(failing_bin), ["skill"], required=True)

    empty_bin = _make_executable(tmp_path / "empty-cli", "#!/bin/sh\nexit 0\n")
    with pytest.raises(SkillLoadError):
        _read_cli_skill(str(empty_bin), ["skill"], required=True)

    # Cra bundle identity records version + CFBundleVersion + executable SHA-256
    fake_app = tmp_path / "Cra.app"
    exe = _make_executable(
        fake_app / "Contents" / "MacOS" / "Cra",
        "#!/bin/sh\necho 'cra 1.0.8'\n",
    )
    plist_path = fake_app / "Contents" / "Info.plist"
    with plist_path.open("wb") as fh:
        plistlib.dump(
            {
                "CFBundleExecutable": "Cra",
                "CFBundleShortVersionString": "1.0.8",
                "CFBundleVersion": "4201",
            },
            fh,
        )
    label, bin_sha = _detect_cra_build_identity(exe)
    assert "cra 1.0.8" in label
    assert "build:4201" in label
    assert f"sha256:{bin_sha}" in label
    assert len(bin_sha) == 12


def test_strict_pinned_chromium_refuses_silent_system_chrome_fallback(tmp_path: Path) -> None:
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    cfg = BenchConfig()

    # Default strict_chromium=True refuses silent fallback to /Applications/Google Chrome.app
    assert resolve_pinned_chromium(empty_repo, cfg, env={}) is None
    assert resolve_pinned_chromium(empty_repo, cfg, env={}, strict_chromium=True) is None

    # Explicit opt-in via CRA_BENCH_ALLOW_SYSTEM_CHROME=1 permits system fallback if installed
    allow_result = resolve_pinned_chromium(
        empty_repo, cfg, env={"CRA_BENCH_ALLOW_SYSTEM_CHROME": "1"}
    )
    sys_chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if sys_chrome.is_file():
        assert allow_result is not None


def test_contender_launch_plan_sets_tz_applied_truthfully(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "repo"
    _make_executable(
        repo
        / ".tools"
        / "chromium"
        / "chromium-1259"
        / "chrome-mac-arm64"
        / "Google Chrome for Testing.app"
        / "Contents"
        / "MacOS"
        / "Google Chrome for Testing",
        "#!/bin/sh\necho 'Chromium 125.0'\n",
    )
    _make_executable(repo / "node_modules" / ".bin" / "playwright-mcp", "#!/bin/sh\necho 0.0.1\n")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-" + "must-not-appear-in-plan")

    sb_root = Path("/tmp/cb_tz_" + secrets.token_hex(3))
    try:
        sb = RunSandbox.create(batch_id="tz-batch", run_id="r1", sandbox_root=sb_root, repo_root=repo)
        cfg = BenchConfig()

        plan_utc = build_contender_launch_plan("playwright_mcp_std", config=cfg, sandbox=sb, repo_root=repo)
        assert plan_utc.available is True
        assert plan_utc.tz_applied is True
        assert plan_utc.pi_env["TZ"] == "UTC"
        assert plan_utc.mcp_config is not None
        assert plan_utc.mcp_config["env"]["TZ"] == "UTC"
        assert "OPENAI_API_KEY" not in plan_utc.pi_env
        assert "OPENAI_API_KEY" not in plan_utc.mcp_config["env"]

        plan_no_tz = build_contender_launch_plan(
            "playwright_mcp_std", config=cfg, sandbox=sb, repo_root=repo, tz=""
        )
        assert plan_no_tz.tz_applied is False
        assert "TZ" not in plan_no_tz.pi_env
    finally:
        shutil.rmtree(sb_root, ignore_errors=True)


# ---------------------------------------------------------------------------
# 4. Batch ID Hash Collision, Port Owner, BenchMcpd Shutdown, PID Safety (P1-14)
# ---------------------------------------------------------------------------


def test_batch_id_hash_and_session_naming_prevent_prefix_collisions() -> None:
    assert batch_dir_slug("release_v1") != batch_dir_slug("release_v2")
    assert safe_batch_hash("release_v1") != safe_batch_hash("release_v2")
    assert make_safe_session_name("ab", "release_v1", "r1") != make_safe_session_name(
        "ab", "release_v2", "r1"
    )

    sb_root = Path("/tmp/cb_col_" + secrets.token_hex(3))
    try:
        sb1 = RunSandbox.create(batch_id="release_v1", run_id="r1", sandbox_root=sb_root, repo_root=REPO_ROOT)
        sb2 = RunSandbox.create(batch_id="release_v2", run_id="r1", sandbox_root=sb_root, repo_root=REPO_ROOT)
        assert sb1.root_dir.parent != sb2.root_dir.parent

        reg1 = ProcessRegistry(sb_root, "release_v1")
        reg2 = ProcessRegistry(sb_root, "release_v2")
        assert reg1.batch_dir == sb1.root_dir.parent
        assert reg2.batch_dir == sb2.root_dir.parent
        assert reg1.batch_dir != reg2.batch_dir
    finally:
        shutil.rmtree(sb_root, ignore_errors=True)


def test_verify_port_owner_handles_macos_non_root_and_access_denied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Real loopback listening socket owned by current process
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = int(srv.getsockname()[1])

        assert PortLeaseManager.verify_port_owner(port, os.getpid()) is True
        # Dead / invalid PID returns False
        assert PortLeaseManager.verify_port_owner(port, 999_999_999) is False
        assert PortLeaseManager.verify_port_owner(port, -1) is False

        # Simulated psutil.AccessDenied on per-process socket lookup falls back safely without raising
        def _deny_conns(self: psutil.Process, kind: str = "tcp") -> list[Any]:
            raise psutil.AccessDenied(self.pid)

        monkeypatch.setattr(psutil.Process, "net_connections", _deny_conns, raising=False)
        res = PortLeaseManager.verify_port_owner(port, os.getpid())
        assert isinstance(res, bool)
        if shutil.which("lsof"):
            assert res is True


def test_bench_mcpd_times_out_and_stops_cleanly_on_hung_server(tmp_path: Path) -> None:
    hung_script = tmp_path / "hung_mcp.py"
    hung_script.write_text(
        """
import signal, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
time.sleep(60)
""",
        encoding="utf-8",
    )
    sock_dir = Path(tempfile.mkdtemp(prefix="bmcpd_hang_", dir="/tmp"))
    try:
        mcpd = BenchMcpd(
            mcp_command=[sys.executable, str(hung_script)],
            mcp_env=_clean_env(),
            socket_path=sock_dir / "h.sock",
            shots_dir=sock_dir / "shots",
            request_timeout_s=0.6,
        )
        t0 = time.monotonic()
        with pytest.raises(TimeoutError):
            mcpd.start()
        elapsed = time.monotonic() - t0
        # Must time out quickly and terminate even a SIGTERM-ignoring child without hanging
        assert elapsed < 5.0
        assert mcpd._proc is None
    finally:
        shutil.rmtree(sock_dir, ignore_errors=True)


def test_terminate_verified_pid_blocks_pid_reuse_and_no_raw_os_kill_in_contenders() -> None:
    # Must never kill current process or init
    assert ProcessRegistry.terminate_verified_pid(os.getpid()) is False
    assert ProcessRegistry.terminate_verified_pid(1) is False

    # Spawn a child and verify mismatched min_create_time refuses termination
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
    try:
        future_cutoff = time.time() + 60.0
        assert ProcessRegistry.terminate_verified_pid(child.pid, min_create_time=future_cutoff) is False
        assert child.poll() is None

        # Valid min_create_time terminates the verified child cleanly
        assert ProcessRegistry.terminate_verified_pid(child.pid, min_create_time=time.time() - 5.0) is True
        child.wait(timeout=3.0)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=2.0)

    # Static check: contenders.py must have ZERO raw os.kill calls
    contenders_src = (REPO_ROOT / "src" / "cra_bench" / "harness" / "contenders.py").read_text(
        encoding="utf-8"
    )
    assert "os.kill(" not in contenders_src


# ---------------------------------------------------------------------------
# 5. Unified JudgeConfig, P0-09 Origin Key Isolation & include_experimental
# ---------------------------------------------------------------------------


def test_judge_config_p0_09_tier2_defaults_none_and_blocks_cross_origin_key_leak(
    tmp_path: Path,
) -> None:
    # 1. Default JudgeConfig has tier2=None and NEVER defaults tier2_base_url to api.example.com
    default_j = JudgeConfig()
    assert default_j.tier2 is None
    assert default_j.tier2_base_url == ""
    assert "example.com" not in default_j.tier2_base_url

    # 2. T1-only config leaves tier2=None
    t1_only = JudgeConfig(
        tier1_base_url="https://judge-t1.example.org/v1",
        tier1_api_key="super-secret-t1-key",
        tier1_model_id="judge-fast-v1",
    )
    assert t1_only.tier2 is None
    assert t1_only.tier2_base_url == ""
    assert t1_only.tier2_api_key == ""
    assert t1_only.tier1.api_key == "super-secret-t1-key"

    # 3. T2 with DIFFERENT host and NO explicit tier2_api_key MUST raise ValueError (P0-09!)
    with pytest.raises(ValueError, match="different Tier 2 origin"):
        JudgeConfig(
            tier1_base_url="https://judge-t1.example.org/v1",
            tier1_api_key="super-secret-t1-key",
            tier1_model_id="judge-fast-v1",
            tier2_base_url="https://evil-or-other.example.net/v1",
            tier2_model_id="judge-strong-v1",
        )

    # 4. T2 with DIFFERENT port and NO explicit tier2_api_key MUST raise ValueError
    with pytest.raises(ValueError, match="different Tier 2 origin"):
        JudgeConfig(
            tier1_base_url="https://judge-t1.example.org:8443/v1",
            tier1_api_key="super-secret-t1-key",
            tier1_model_id="judge-fast-v1",
            tier2_base_url="https://judge-t1.example.org:9443/v1",
            tier2_model_id="judge-strong-v1",
        )

    # 5. T2 with DIFFERENT scheme and NO explicit tier2_api_key MUST raise ValueError
    with pytest.raises(ValueError, match="different Tier 2 origin"):
        JudgeConfig(
            tier1_base_url="https://judge-t1.example.org/v1",
            tier1_api_key="super-secret-t1-key",
            tier1_model_id="judge-fast-v1",
            tier2_base_url="http://judge-t1.example.org/v1",
            tier2_model_id="judge-strong-v1",
        )

    # 6. T2 with EXACT SAME scheme+host+port IS allowed to inherit tier1_api_key
    assert same_origin("https://judge-t1.example.org/v1", "https://judge-t1.example.org:443/v2")
    same_orig = JudgeConfig(
        tier1_base_url="https://judge-t1.example.org/v1",
        tier1_api_key="super-secret-t1-key",
        tier1_model_id="judge-fast-v1",
        tier2_base_url="https://judge-t1.example.org:443/v1",
        tier2_model_id="judge-strong-v1",
    )
    assert same_orig.tier2 is not None
    assert same_orig.tier2.api_key == "super-secret-t1-key"
    assert same_orig.tier2.model_id == "judge-strong-v1"

    # 7. T2 with DIFFERENT origin AND explicit tier2_api_key succeeds without leaking T1 key
    diff_with_key = JudgeConfig(
        tier1_base_url="https://judge-t1.example.org/v1",
        tier1_api_key="super-secret-t1-key",
        tier1_model_id="judge-fast-v1",
        tier2_base_url="https://judge-t2.example.net/v1",
        tier2_api_key="distinct-t2-key",
        tier2_model_id="judge-strong-v1",
    )
    assert diff_with_key.tier2 is not None
    assert diff_with_key.tier2.api_key == "distinct-t2-key"
    assert diff_with_key.tier2.api_key != diff_with_key.tier1_api_key

    # 8. P2-02 unified fields preserved + max_tokens >= 1024 floor + include_experimental flag
    with pytest.warns(UserWarning, match="below safe floor"):
        clamped = JudgeConfig(max_tokens=256)
    assert clamped.max_tokens == MIN_JUDGE_MAX_TOKENS

    cfg_yaml = tmp_path / "bench.local.yaml"
    cfg_yaml.write_text(
        """
judge:
  tier1_base_url: https://judge-t1.example.org/v1
  tier1_api_key: super-secret-t1-key
  tier1_model_id: judge-fast-v1
  max_tokens: 2048
  reasoning_effort: medium
  timeout_s: 60.0
  max_retries: 4
  allow_same_family_judge: true
""",
        encoding="utf-8",
    )
    cfg = load_bench_config(repo_root=tmp_path, config_path=cfg_yaml, env={})
    assert cfg.include_experimental is False
    assert cfg.judge.tier2 is None
    assert cfg.judge.max_tokens == 2048
    assert cfg.judge.reasoning_effort == "medium"
    assert cfg.judge.timeout_s == pytest.approx(60.0)
    assert cfg.judge.max_retries == 4
    assert cfg.judge.allow_same_family_judge is True

    cfg_exp = load_bench_config(
        repo_root=tmp_path,
        config_path=cfg_yaml,
        env={"CRA_BENCH_INCLUDE_EXPERIMENTAL": "1"},
    )
    assert cfg_exp.include_experimental is True


# ---------------------------------------------------------------------------
# 6. Round-2 Security & Archive Hardening (P0-F, P0-A, P1-L, P1-E, P0-G)
# ---------------------------------------------------------------------------


def _write_minimal_publish_batch(
    batch_dir: Path,
    *,
    run_id: str,
    task_id: str = "ardia_01_booking_wizard",
    contender: str = "cra_mcp_std",
    grading_trace: dict[str, Any] | None = None,
) -> Path:
    run_dir = batch_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    raw_io_path = run_dir / "raw_llm_io.jsonl.gz"
    with gzip.open(raw_io_path, "wt", encoding="utf-8") as gz:
        gz.write(json.dumps({"type": "run_meta", "run_id": run_id, "task_id": task_id, "contender": contender}) + "\n")

    gt_payload = grading_trace or {
        "schema_version": "grading-trace-v1.0",
        "run_id": run_id,
        "track_a": {"pass_raw": True, "pass_clean": True},
    }
    gt_path = run_dir / "grading_trace.json.gz"
    with gzip.open(gt_path, "wt", encoding="utf-8") as gz:
        gz.write(json.dumps(gt_payload) + "\n")

    rec = {
        "run_id": run_id,
        "batch_id": batch_dir.name,
        "task_id": task_id,
        "contender": contender,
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
        "pass_raw": True,
        "pass_clean": True,
        "timed_out": False,
        "infra_error": None,
        "anti_cheat_tier": "green",
        "violation_codes": [],
        "judge_tier": "t1_fast",
        "judge_verdict": "PASS",
        "raw_llm_io_path": f"{batch_dir.name}/{run_id}/raw_llm_io.jsonl.gz",
        "grading_trace_path": f"{batch_dir.name}/{run_id}/grading_trace.json.gz",
    }
    (batch_dir / "runs_verified.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
    return gt_path


def test_p0_f_public_grading_trace_strips_reasoning_and_raw_payloads_keeps_verdict_tokens(
    tmp_path: Path,
) -> None:
    san = RuntimeSanitizer(probe_runtime_os=False)
    batch_dir = tmp_path / "runs" / "b_p0f"
    rid = "r_p0f-cra_mcp_std-1001"
    leaked_gateway_model = "internal-deploy-model-20260101"
    leaked_reasoning = "PRIVATE_COT_CHAIN_SHOULD_NOT_PUBLISH"

    judge_section = {
        "enabled": True,
        "executed": True,
        "trigger_reason": "judge_mode_full",
        "escalation_reason": None,
        "tier1_invocations": [
            {
                "tier": "t1_fast",
                "vote_index": None,
                "attempt": 1,
                "judge_display_name": "judge-fast",
                "reasoning_effort_fallback": False,
                "duration_ms": 420.5,
                "finish_reason": "stop",
                "empty_content": False,
                "reasoning_chars": len(leaked_reasoning),
                "error": None,
                "request_payload": {
                    "model": "judge-fast",
                    "messages": [{"role": "system", "content": "HUGE_PROMPT_BLOAT"}],
                },
                "response_payload": {
                    "id": "req_gateway_internal_999",
                    "model": leaked_gateway_model,
                    "system_fingerprint": "fp_secret_gateway",
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": '{"verdict":"PASS"}',
                                "reasoning_content": leaked_reasoning,
                                "thinking": [{"type": "thinking", "thinking": leaked_reasoning}],
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 310, "completion_tokens": 45, "total_tokens": 355},
                },
            }
        ],
        "tier2_invocations": [],
        "votes": [
            {
                "verdict": "PASS",
                "cheat_detected": False,
                "alert_severity": "none",
                "confidence": 0.94,
                "failure_category": "none",
                "reasoning_content": leaked_reasoning,
            }
        ],
        "final_verdict": {
            "verdict": "PASS",
            "confidence": 0.94,
            "cheat_detected": False,
            "cheat_reason": "",
            "failure_category": "none",
            "evidence_quotes": ["clicked confirm button"],
            "judge_tier": "t1_fast",
            "judge_display_name": "judge-fast",
            "alert_severity": "none",
            "votes": [{"verdict": "PASS", "confidence": 0.94, "reasoning": leaked_reasoning}],
            "reasoning_content": leaked_reasoning,
        },
        "error": None,
    }
    full_gt = {
        "schema_version": "grading-trace-v1.0",
        "run_id": rid,
        "track_a": {"pass_raw": True, "pass_clean": True},
        "judge_trace": judge_section,
        "track_b_judge": judge_section,
    }
    local_gt_path = _write_minimal_publish_batch(batch_dir, run_id=rid, grading_trace=full_gt)

    # Direct projection sanity check
    projected = sanitize_grading_trace_for_public_archive(full_gt, san)
    serialized_proj = json.dumps(projected)
    assert leaked_reasoning not in serialized_proj
    assert leaked_gateway_model not in serialized_proj
    assert "request_payload" not in serialized_proj
    assert "response_payload" not in serialized_proj
    assert "HUGE_PROMPT_BLOAT" not in serialized_proj

    # End-to-end publish_run check
    results_root = tmp_path / "results"
    pub = publish_run(
        batch_dir,
        results_root,
        "b_p0f_pub",
        repo_root=REPO_ROOT,
        sanitizer=san,
        no_runtime_probe=True,
    )
    assert pub["published"] is True

    # Local grading_trace remains intact with raw payloads for local debugging
    local_raw = gzip.open(local_gt_path, "rt", encoding="utf-8").read()
    assert "response_payload" in local_raw
    assert leaked_reasoning in local_raw

    # Public archive grading_trace strips reasoning & raw payloads while keeping verdict + token counts
    manifest = json.loads((results_root / "b_p0f_pub" / "manifest.json").read_text(encoding="utf-8"))
    pub_gt_path = results_root / "b_p0f_pub" / manifest["traces"][0]["grading_trace"]
    pub_gt_text = gzip.open(pub_gt_path, "rt", encoding="utf-8").read()
    assert leaked_reasoning not in pub_gt_text
    assert leaked_gateway_model not in pub_gt_text
    assert "request_payload" not in pub_gt_text
    assert "response_payload" not in pub_gt_text
    assert "reasoning_content" not in pub_gt_text

    pub_gt = json.loads(pub_gt_text)
    tb = pub_gt["track_b_judge"]
    fv = tb["final_verdict"]
    assert fv["verdict"] == "PASS"
    assert fv["confidence"] == pytest.approx(0.94)
    assert fv["cheat_detected"] is False
    assert fv["cheat_reason"] == ""
    assert fv["failure_category"] == "none"
    assert fv["evidence_quotes"] == ["clicked confirm button"]
    assert fv["judge_tier"] == "t1_fast"
    assert fv["judge_display_name"] == "judge-fast"
    assert fv["alert_severity"] == "none"
    assert len(tb["votes"]) == 1
    assert tb["votes"][0]["verdict"] == "PASS"
    assert tb["tier1_invocations"][0]["usage"] == {
        "prompt_tokens": 310,
        "completion_tokens": 45,
        "total_tokens": 355,
    }
    assert tb["token_counts"] == {
        "prompt_tokens": 310,
        "completion_tokens": 45,
        "total_tokens": 355,
    }


def test_p0_a_and_p1_l_publish_profile_matrix_check_and_atomic_index_safety(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    san = RuntimeSanitizer(probe_runtime_os=False)
    batch_dir = tmp_path / "runs" / "b_partial"
    _write_minimal_publish_batch(batch_dir, run_id="r_part-cra_mcp_std-1002")
    results_root = tmp_path / "results"

    # P0-A: profile="release" with missing tasks/contenders is rejected unless allow_partial=True
    with pytest.raises(PublishGateError, match="incomplete matrix"):
        publish_run(
            batch_dir,
            results_root,
            "b_partial_pub",
            profile="release",
            repo_root=REPO_ROOT,
            sanitizer=san,
            no_runtime_probe=True,
        )
    assert not (results_root / "b_partial_pub").exists()

    # Explicit allow_partial=True permits publishing
    ok_pub = publish_run(
        batch_dir,
        results_root,
        "b_partial_pub",
        profile="release",
        allow_partial=True,
        repo_root=REPO_ROOT,
        sanitizer=san,
        no_runtime_probe=True,
    )
    assert ok_pub["published"] is True
    existing_archive = results_root / "b_partial_pub"
    sentinel_file = existing_archive / "prior_sentinel.txt"
    sentinel_file.write_text("KEEP_PRIOR_ARCHIVE_INTACT\n", encoding="utf-8")
    prior_index = (results_root / "index.json").read_text(encoding="utf-8")

    # P1-L: If index.json sanitize gate fails mid-publish, existing archive & index stay untouched!
    import cra_bench.scoring.archive as archive_mod

    real_check = archive_mod.run_sanitize_check

    def _fail_on_index(target_path: Path, **kwargs: Any) -> tuple[int, dict[str, Any], str]:
        if target_path.is_file() and target_path.name.startswith(".index_"):
            return (1, {"finding_count": 1, "skipped_files": 0, "error_files": 0}, "simulated index leak")
        return real_check(target_path, **kwargs)

    monkeypatch.setattr(archive_mod, "run_sanitize_check", _fail_on_index)
    with pytest.raises(SanitizeGateError, match="results/index.json"):
        publish_run(
            batch_dir,
            results_root,
            "b_partial_pub",
            profile="release",
            allow_partial=True,
            repo_root=REPO_ROOT,
            sanitizer=san,
            no_runtime_probe=True,
        )

    assert sentinel_file.is_file()
    assert sentinel_file.read_text(encoding="utf-8") == "KEEP_PRIOR_ARCHIVE_INTACT\n"
    assert (results_root / "index.json").read_text(encoding="utf-8") == prior_index
    assert not list(results_root.glob(".index_*.json"))
    assert not list(results_root.glob(".stage_*"))
    assert not list(results_root.glob(".backup_*"))


def test_p1_e_sanitizer_distinguishes_control_port_from_target_port() -> None:
    san = RuntimeSanitizer(
        target_ports=[19100],
        control_ports=[19101],
        probe_runtime_os=False,
    )
    sample = (
        "visited http://127.0.0.1:19100/checkout and probed "
        "http://127.0.0.1:19101/state and localhost:19101 plus http://127.0.0.1:28888/check"
    )
    cleaned = san.sanitize_text(sample)
    assert "http://127.0.0.1:<TARGET_PORT>/checkout" in cleaned
    assert "http://127.0.0.1:<CONTROL_PORT>/state" in cleaned
    assert "localhost:<CONTROL_PORT>" in cleaned
    assert "http://127.0.0.1:<CONTROL_PORT>/check" in cleaned

    # Path-based control fallback even when control_ports is omitted
    san_auto = RuntimeSanitizer(probe_runtime_os=False)
    auto_clean = san_auto.sanitize_text(
        "target=http://127.0.0.1:41000/app control=http://127.0.0.1:41001/reset"
    )
    assert "target=http://127.0.0.1:<TARGET_PORT>/app" in auto_clean
    assert "control=http://127.0.0.1:<CONTROL_PORT>/reset" in auto_clean


def test_p0_g1_judge_http_refuses_cross_origin_redirect_with_auth() -> None:
    evil_hits: list[str | None] = []

    class _EvilTarget(http.server.BaseHTTPRequestHandler):
        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

        def do_POST(self) -> None:
            evil_hits.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        do_GET = do_POST

    evil_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _EvilTarget)
    evil_port = evil_srv.server_address[1]
    evil_thread = threading.Thread(target=evil_srv.serve_forever, daemon=True)
    evil_thread.start()

    class _RedirectOrigin(http.server.BaseHTTPRequestHandler):
        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or "0")
            if length > 0:
                self.rfile.read(length)
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{evil_port}/steal")
            self.send_header("Content-Length", "0")
            self.end_headers()

    origin_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RedirectOrigin)
    origin_port = origin_srv.server_address[1]
    origin_thread = threading.Thread(target=origin_srv.serve_forever, daemon=True)
    origin_thread.start()

    try:
        secret_tok = "judge-secret-" + secrets.token_hex(8)
        with pytest.raises(RuntimeError, match="cross-origin"):
            _default_openai_http_post(
                f"http://127.0.0.1:{origin_port}/v1/chat/completions",
                {"Content-Type": "application/json", "Authorization": f"Bearer {secret_tok}"},
                {"model": "judge-m", "messages": []},
                5.0,
            )
        assert evil_hits == []
    finally:
        origin_srv.shutdown()
        origin_srv.server_close()
        evil_srv.shutdown()
        evil_srv.server_close()


def test_p0_g2_blocks_real_api_key_to_placeholder_domains_at_egress() -> None:
    real_key = "real-live-token-" + secrets.token_hex(10)

    # LLMConfig construction remains allowed for unit-test compatibility
    cfg = LLMConfig(base_url="https://api.example.com/v1", api_key=real_key, model_id="m1")
    assert cfg.base_url == "https://api.example.com/v1"

    # Egress boundary: LocalLLMProxy rejects real key + placeholder domains
    for bad_url in (
        "https://api.example.com/v1",
        "https://example.com/v1",
        "https://sub.example.com/v1",
    ):
        with pytest.raises(ValueError, match="placeholder"):
            LocalLLMProxy(bad_url, real_key)

    # Placeholder key with placeholder domain stays permitted
    p = LocalLLMProxy("https://api.example.com/v1", "replace-with-your-key")
    assert p.port == 0

    # Egress boundary: Judge HTTP post rejects real key + placeholder domains before network I/O
    for bad_judge_url in (
        "https://api.example.com/v1/chat/completions",
        "https://example.com/v1/chat/completions",
        "https://judge.example.com/v1/chat/completions",
    ):
        with pytest.raises(ValueError, match="placeholder"):
            _default_openai_http_post(
                bad_judge_url,
                {"Content-Type": "application/json", "Authorization": f"Bearer {real_key}"},
                {"model": "judge-m"},
                2.0,
            )


def test_p0_g3a_local_llm_proxy_restricts_methods_paths_and_blocks_traversal() -> None:
    upstream_hits: list[tuple[str, str]] = []
    real_key = "upstream-key-" + secrets.token_hex(8)

    class _MockInferenceUpstream(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or "0")
            if length > 0:
                self.rfile.read(length)
            upstream_hits.append((self.command, self.path))
            body = json.dumps({"ok": True, "path": self.path}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

    upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockInferenceUpstream)
    up_port = upstream.server_address[1]
    up_thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    up_thread.start()

    try:
        with LocalLLMProxy(f"http://127.0.0.1:{up_port}/v1", real_key, timeout_s=5.0) as proxy:
            auth_headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {proxy.session_token}",
            }

            # Allowed: POST /v1/chat/completions and POST /v1/responses
            for endpoint in ("/chat/completions", "/responses"):
                req = urllib.request.Request(
                    f"{proxy.local_base_url}{endpoint}",
                    data=b'{"model":"m"}',
                    headers=auth_headers,
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    assert resp.status == 200

            assert upstream_hits == [("POST", "/v1/chat/completions"), ("POST", "/v1/responses")]

            # Rejected methods -> HTTP 405 without hitting upstream
            for bad_method in ("GET", "PUT", "DELETE", "PATCH"):
                req = urllib.request.Request(
                    f"{proxy.local_base_url}/chat/completions",
                    data=b"{}" if bad_method in ("PUT", "PATCH") else None,
                    headers=auth_headers,
                    method=bad_method,
                )
                with pytest.raises(urllib.error.HTTPError) as exc_m:
                    urllib.request.urlopen(req, timeout=5)
                assert exc_m.value.code == 405

            # Rejected paths & traversal -> HTTP 403 without hitting upstream
            for bad_path in (
                "/v1/files",
                "/v1/models",
                "/v1/chat/completions/../models",
                "/v1/%2e%2e/v1/chat/completions",
            ):
                req = urllib.request.Request(
                    f"http://127.0.0.1:{proxy.port}{bad_path}",
                    data=b"{}",
                    headers=auth_headers,
                    method="POST",
                )
                with pytest.raises(urllib.error.HTTPError) as exc_p:
                    urllib.request.urlopen(req, timeout=5)
                assert exc_p.value.code == 403

            assert len(upstream_hits) == 2
    finally:
        upstream.shutdown()
        upstream.server_close()


def test_p0_g3b_seatbelt_denies_sibling_repo_and_history_while_keeping_runtime_paths_readable(
    tmp_path: Path,
) -> None:
    fake_home = tmp_path / "fake_home"
    workspace_parent = fake_home / "projects"
    fake_repo = workspace_parent / "cra-bench"
    sibling_repo = workspace_parent / "sibling-browser"

    # Repo runtime files (allowed read-only) vs repo source & sibling repo (denied)
    (fake_repo / "package.json").parent.mkdir(parents=True, exist_ok=True)
    (fake_repo / "package.json").write_text('{"name":"cra-bench"}\n', encoding="utf-8")
    (fake_repo / "pyproject.toml").write_text("SECRET_BENCH_SOURCE\n", encoding="utf-8")
    sibling_repo.mkdir(parents=True, exist_ok=True)
    (sibling_repo / "secret.env").write_text("SIBLING_REPO_SECRET\n", encoding="utf-8")

    # Contender user-space runtime paths under $HOME that MUST remain readable
    local_bin_tool = fake_home / ".local" / "bin" / "mock-tool"
    mise_node = fake_home / ".local" / "share" / "mise" / "installs" / "node" / "bin" / "node"
    uv_cache = fake_home / ".cache" / "uv" / "marker.txt"
    for p, txt in (
        (local_bin_tool, "LOCAL_BIN_OK\n"),
        (mise_node, "MISE_OK\n"),
        (uv_cache, "UV_CACHE_OK\n"),
    ):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")

    # Newly added sensitive paths under $HOME that MUST be denied
    extra_denied = [
        fake_home / ".zsh_history",
        fake_home / ".bash_history",
        fake_home / ".local" / "share" / "fish" / "fish_history",
        fake_home / ".docker" / "config.json",
        fake_home / ".env",
        fake_home / ".env.local",
        fake_home / "Library" / "Mobile Documents" / "doc.txt",
        fake_home / "Library" / "Group Containers" / "state.txt",
    ]
    for p in extra_denied:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("SENSITIVE_HOST_DATA\n", encoding="utf-8")

    sb_root = Path("/tmp/cb_g3b_" + secrets.token_hex(3))
    try:
        sb = RunSandbox.create(
            batch_id="g3b-batch",
            run_id="r1",
            sandbox_root=sb_root,
            repo_root=fake_repo,
            results_dir=fake_repo / "runs",
            user_home=fake_home,
        )
        assert sb.sandbox_mode in ("seatbelt", "unsandboxed")
        profile_text = sb.seatbelt_profile.read_text(encoding="utf-8")
        assert str(workspace_parent.resolve()) in profile_text
        assert f'(allow file-read-metadata (literal "{workspace_parent.resolve()}"))' in profile_text

        if sys.platform == "darwin" and shutil.which("sandbox-exec"):
            assert sb.sandbox_mode == "seatbelt"

            # Allowed: repo runtime file + ~/.local/bin + ~/.local/share/mise + ~/.cache/uv
            for ok_path, expected in (
                (fake_repo / "package.json", "cra-bench"),
                (local_bin_tool, "LOCAL_BIN_OK"),
                (mise_node, "MISE_OK"),
                (uv_cache, "UV_CACHE_OK"),
            ):
                res = subprocess.run(
                    wrap_with_seatbelt(["/bin/cat", str(ok_path)], sb.seatbelt_profile),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                assert res.returncode == 0, f"Expected readable {ok_path}: {res.stderr}"
                assert expected in res.stdout

            # Denied: sibling repo, repo source, shell history, .docker, .env*, iCloud/Group Containers
            for denied_path in (
                sibling_repo / "secret.env",
                fake_repo / "pyproject.toml",
                *extra_denied,
            ):
                res = subprocess.run(
                    wrap_with_seatbelt(["/bin/cat", str(denied_path)], sb.seatbelt_profile),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                assert res.returncode != 0, f"Expected Seatbelt to deny reading {denied_path}"
                assert "SECRET" not in res.stdout
                assert "SENSITIVE_HOST_DATA" not in res.stdout
    finally:
        shutil.rmtree(sb_root, ignore_errors=True)
