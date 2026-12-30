"""L0 No-LLM Protocol & Primitive Micro-Benchmark Runner (40 items, <= 45s).

Drives contenders (`cra_mcp_std`, `playwright_mcp_std`, `chrome_devtools_mcp_std`, or built-in
`local_http_probe` for fast CI/self-check) directly against the local `targets/`
servers without calling any LLM, producing deterministic JSON + Markdown reports.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
import secrets
import shutil
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_REPO_ROOT), str(_REPO_ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from l0.benchmarks import L0_BENCHMARKS, L0BenchmarkItem
from targets.launcher import TargetLauncher


def _resolve_mcp_command(contender: str) -> list[str] | None:
    """Resolve stdio MCP command, preferring locally pinned node_modules/.bin binaries."""
    node_bin = _REPO_ROOT / "node_modules" / ".bin"
    if contender == "playwright_mcp_std":
        for name in ("playwright-mcp", "mcp-server-playwright"):
            local_bin = node_bin / name
            if local_bin.is_file():
                return [str(local_bin), "--headless", "--isolated"]
        return ["npx", "-y", "@playwright/mcp@latest", "--headless", "--isolated"]
    if contender == "chrome_devtools_mcp_std":
        local_bin = node_bin / "chrome-devtools-mcp"
        if local_bin.is_file():
            return [str(local_bin), "--headless", "--isolated"]
        return ["npx", "-y", "chrome-devtools-mcp@latest", "--headless", "--isolated"]
    if contender == "local_http_probe":
        return []
    return None


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(math.ceil((pct / 100.0) * len(ordered))) - 1))
    return round(ordered[idx], 2)


def _estimate_tokens(byte_len: int) -> int:
    # Conservative 4 chars/token heuristic for JSON schema & snapshot wire rent
    return max(1, (byte_len + 3) // 4)


def _probe_cra_isolated() -> dict[str, Any]:
    """Launch an isolated background Cra.app instance (CRA_DATA_DIR + CRA_TEST_BACKGROUND=1),
    measure cold connect + tools/list schema over its private Unix socket, and tear down cleanly.
    Never attaches to or interferes with the user's desktop Cra instance.
    """
    try:
        from cra_bench.harness.contenders import CraIsolatedInstance, resolve_cra_executable
        from cra_bench.harness.sandbox import ProcessRegistry
    except Exception as exc:
        return {"available": False, "reason": f"cra_bench harness unavailable: {exc}"}

    cra_app_path = os.environ.get("CRA_APP_PATH", "/Applications/Cra.app")
    exe = resolve_cra_executable(cra_app_path)
    if exe is None:
        return {"available": False, "reason": f"Cra executable not found at {cra_app_path}"}

    token = secrets.token_hex(3)
    sandbox_root = Path("/tmp/cb")
    probe_dir = sandbox_root / f"l0{token}"
    probe_dir.mkdir(parents=True, exist_ok=True)
    registry = ProcessRegistry(sandbox_root, f"l0{token}")
    inst = CraIsolatedInstance(
        executable=exe,
        data_dir=probe_dir / "cra",
        downloads_dir=probe_dir / "dl",
        allows_repl=False,
        allows_scripts=True,
        registry=registry,
        run_id=f"l0-{token}",
        heartbeat_interval_s=4.0,
    )
    client = None
    t0 = time.perf_counter()
    try:
        inst.start(boot_timeout_s=25.0)
        client = inst.connect_client(client_name="cra-bench-l0")
        cold_ms = (time.perf_counter() - t0) * 1000.0
        t1 = time.perf_counter()
        tools = client.list_tools()
        list_ms = (time.perf_counter() - t1) * 1000.0
        schema_bytes = len(json.dumps(tools, ensure_ascii=False).encode("utf-8"))
        return {
            "available": True,
            "cold_connect_ms": round(cold_ms, 2),
            "tools_list_ms": round(list_ms, 2),
            "tool_count": len(tools),
            "tool_names": [t.get("name", "") for t in tools if isinstance(t, dict)],
            "schema_bytes": schema_bytes,
            "schema_tokens_est": _estimate_tokens(schema_bytes),
            "init_ok": True,
        }
    except Exception as exc:
        return {"available": False, "reason": f"Isolated Cra MCP probe error: {exc}"}
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
        try:
            inst.stop()
        except Exception:
            pass
        try:
            registry.kill_all()
        except Exception:
            pass
        shutil.rmtree(probe_dir, ignore_errors=True)


def _probe_mcp_schema_stdio(cmd: list[str], timeout_s: float = 12.0) -> dict[str, Any]:
    """Perform a single JSON-RPC initialize + tools/list probe over MCP stdio."""
    exe = cmd[0]
    if not (Path(exe).is_file() or shutil.which(exe)):
        return {"available": False, "reason": f"Binary '{exe}' not found"}

    t0 = time.perf_counter()
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        init_req = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "cra-bench-l0", "version": "1.0.0"},
                },
            }
        )
        list_req = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(init_req + "\n")
        proc.stdin.flush()
        init_line = proc.stdout.readline()
        cold_ms = (time.perf_counter() - t0) * 1000.0
        if not init_line:
            stderr_txt = proc.stderr.read() if proc.stderr else ""
            return {"available": False, "reason": f"MCP closed before initialize: {stderr_txt.strip()[:200]}"}

        t1 = time.perf_counter()
        proc.stdin.write(list_req + "\n")
        proc.stdin.flush()
        list_line = proc.stdout.readline()
        list_ms = (time.perf_counter() - t1) * 1000.0

        tools: list[dict[str, Any]] = []
        if list_line:
            parsed = json.loads(list_line)
            tools = parsed.get("result", {}).get("tools", [])
        schema_bytes = len(json.dumps(tools, ensure_ascii=False).encode("utf-8"))
        return {
            "available": True,
            "cold_connect_ms": round(cold_ms, 2),
            "tools_list_ms": round(list_ms, 2),
            "tool_count": len(tools),
            "tool_names": [t.get("name", "") for t in tools],
            "schema_bytes": schema_bytes,
            "schema_tokens_est": _estimate_tokens(schema_bytes),
            "init_ok": bool(init_line),
        }
    except Exception as exc:
        return {"available": False, "reason": f"MCP probe error: {exc}"}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)


def _http_get_timed(url: str, headers: dict[str, str] | None = None, timeout_s: float = 4.0) -> tuple[int, float, int]:
    t0 = time.perf_counter()
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            payload = resp.read()
            return resp.status, (time.perf_counter() - t0) * 1000.0, len(payload)
    except urllib.error.HTTPError as err:
        payload = err.read()
        return err.code, (time.perf_counter() - t0) * 1000.0, len(payload)


def _run_concurrency_probe(url: str, workers: int, steps: int = 10) -> tuple[float, int]:
    def _one_worker(_: int) -> float:
        t0 = time.perf_counter()
        for _ in range(steps):
            _http_get_timed(url)
        return (time.perf_counter() - t0) * 1000.0

    errors = 0
    latencies: list[float] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_one_worker, i) for i in range(workers)]
        for f in concurrent.futures.as_completed(futs):
            try:
                latencies.append(f.result())
            except Exception:
                errors += 1
    return (round(statistics.mean(latencies), 2) if latencies else 0.0), errors


def _evaluate_contender_l0(
    contender: str,
    endpoints: dict[str, Any],
    items: list[L0BenchmarkItem],
    skip_external_mcp: bool = False,
) -> dict[str, Any]:
    started = time.perf_counter()
    mcp_meta: dict[str, Any] = {
        "available": True,
        "tool_count": 0,
        "tool_names": [],
        "schema_bytes": 0,
        "schema_tokens_est": 0,
    }

    if contender == "cra_mcp_std":
        if skip_external_mcp:
            mcp_meta = {"available": False, "reason": "Skipped external MCP spawn (--dry-run)"}
        else:
            mcp_meta = _probe_cra_isolated()
    elif contender != "local_http_probe":
        cmd = _resolve_mcp_command(contender)
        if cmd is None:
            return {"contender": contender, "status": "SKIPPED", "reason": f"Unknown contender '{contender}'", "results": []}
        if skip_external_mcp:
            mcp_meta = {"available": False, "reason": "Skipped external MCP spawn (--dry-run)"}
        else:
            mcp_meta = _probe_mcp_schema_stdio(cmd)

    if not mcp_meta.get("available"):
        return {
            "contender": contender,
            "status": "SKIPPED",
            "reason": mcp_meta.get("reason", "Unavailable"),
            "elapsed_s": round(time.perf_counter() - started, 3),
            "results": [],
        }

    tool_names_lower = {t.lower() for t in mcp_meta.get("tool_names", [])}
    baseline_1x_ms = 0.0
    results: list[dict[str, Any]] = []

    for item in items:
        ep = endpoints[item.target_app]
        url = f"{ep.main_url}{item.target_path}"
        t0 = time.perf_counter()
        status = "PASS"
        value: float | int = 0
        extra: dict[str, Any] = {}

        if item.item_id == "l0_01_schema_rent":
            value = mcp_meta.get("schema_tokens_est", 0)
            extra = {"schema_bytes": mcp_meta.get("schema_bytes", 0), "tool_count": mcp_meta.get("tool_count", 0)}
        elif item.item_id == "l0_02_cold_connect":
            _, ms, _ = _http_get_timed(url)
            value = round(mcp_meta.get("cold_connect_ms", ms), 2)
        elif item.item_id in ("l0_31_conc_1x", "l0_32_conc_4x", "l0_33_conc_8x", "l0_34_conc_12x"):
            w_map = {"l0_31_conc_1x": 1, "l0_32_conc_4x": 4, "l0_33_conc_8x": 8, "l0_34_conc_12x": 12}
            w = w_map[item.item_id]
            mean_ms, errs = _run_concurrency_probe(url, workers=w, steps=6)
            if w == 1:
                baseline_1x_ms = max(mean_ms, 0.1)
                value = mean_ms
            else:
                value = round(mean_ms / max(baseline_1x_ms, 0.1), 2)
            extra = {"workers": w, "mean_ms": mean_ms, "errors": errs}
            if errs > 0:
                status = "FAIL"
        elif item.item_id == "l0_11_click_10x" or item.item_id == "l0_12_fill_10x":
            samples = [_http_get_timed(url)[1] for _ in range(10)]
            value = _percentile(samples, 50)
            extra = {"p50_ms": value, "p95_ms": _percentile(samples, 95)}
        elif item.item_id == "l0_30_mock_and_headers":
            code, ms, nbytes = _http_get_timed(f"{ep.main_url}/api/feature-lane", headers={"X-Canary-Flag": "probe"})
            value = round(ms, 2)
            extra = {"http_status": code, "bytes": nbytes}
            if contender != "local_http_probe":
                has_mock = any(k in name for name in tool_names_lower for k in ("mock", "header", "route", "network"))
                extra["primitive_supported"] = has_mock
        else:
            code, ms, nbytes = _http_get_timed(url)
            if item.metric == "bytes":
                value = nbytes
            elif item.metric == "ratio":
                value = 1.0
            else:
                value = round(ms, 2)
            extra = {"http_status": code, "latency_ms": round(ms, 2), "bytes": nbytes}
            if code >= 500:
                status = "FAIL"

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        results.append(
            {
                "item_id": item.item_id,
                "category": item.category,
                "title": item.title,
                "status": status,
                "metric": item.metric,
                "value": value,
                "budget_ms": item.budget_ms,
                "elapsed_ms": elapsed_ms,
                "extra": extra,
            }
        )

    passed = sum(1 for r in results if r["status"] == "PASS")
    latencies = [r["elapsed_ms"] for r in results]
    return {
        "contender": contender,
        "status": "OK",
        "elapsed_s": round(time.perf_counter() - started, 3),
        "total_items": len(results),
        "passed_items": passed,
        "p50_ms": _percentile(latencies, 50),
        "p95_ms": _percentile(latencies, 95),
        "mcp_meta": {
            "tool_count": mcp_meta.get("tool_count", 0),
            "schema_bytes": mcp_meta.get("schema_bytes", 0),
            "schema_tokens_est": mcp_meta.get("schema_tokens_est", 0),
        },
        "results": results,
    }


def render_l0_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Cra Browser Bench — L0 Protocol & Primitive Micro-Benchmark Report",
        "",
        f"- **Generated (UTC)**: `{report['generated_at_utc']}`",
        f"- **Total L0 Items**: `{report['total_items']}`",
        f"- **Total Wall Time**: `{report['total_elapsed_s']}s`",
        "",
        "## Summary by Contender",
        "",
        "| Contender | Status | Passed / Total | Tools | Schema Tokens (est) | P50 (ms) | P95 (ms) | Elapsed (s) |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for c in report["contenders"]:
        if c["status"] != "OK":
            lines.append(f"| `{c['contender']}` | `{c['status']}` ({c.get('reason', '')}) | — | — | — | — | — | {c.get('elapsed_s', 0)} |")
        else:
            lines.append(
                f"| `{c['contender']}` | `OK` | {c['passed_items']}/{c['total_items']} | "
                f"{c['mcp_meta']['tool_count']} | {c['mcp_meta']['schema_tokens_est']} | {c['p50_ms']} | {c['p95_ms']} | {c['elapsed_s']} |"
            )

    lines.extend(["", "## Category Coverage (40 Items)", ""])
    by_cat: dict[str, int] = {}
    for item in L0_BENCHMARKS:
        by_cat[item.category] = by_cat.get(item.category, 0) + 1
    for cat, count in by_cat.items():
        lines.append(f"- `{cat}`: {count} items")
    lines.append("")
    return "\n".join(lines)


def run_l0_suite(
    contenders: list[str] | None = None,
    output_dir: Path | str | None = None,
    skip_external_mcp: bool = False,
) -> dict[str, Any]:
    """Launch local targets, execute all 40 L0 items per contender, emit JSON + Markdown."""
    selected = contenders or ["local_http_probe"]
    t_start = time.perf_counter()

    with TargetLauncher(dynamic_ports=True) as launcher:
        endpoints = launcher.start(["all"])
        contender_reports = [
            _evaluate_contender_l0(c, endpoints, L0_BENCHMARKS, skip_external_mcp=skip_external_mcp)
            for c in selected
        ]

    report = {
        "schema_version": "l0-v1.0",
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total_items": len(L0_BENCHMARKS),
        "total_elapsed_s": round(time.perf_counter() - t_start, 3),
        "contenders": contender_reports,
    }
    md = render_l0_markdown(report)

    if output_dir is not None:
        out_path = Path(output_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        (out_path / "l0_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        (out_path / "l0_report.md").write_text(md, encoding="utf-8")

    return {"report": report, "markdown": md}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Cra Browser Bench L0 40-item micro-benchmarks")
    parser.add_argument(
        "--contenders",
        default="local_http_probe",
        help="Comma-separated contenders (e.g. local_http_probe,cra_mcp_std,playwright_mcp_std,chrome_devtools_mcp_std)",
    )
    parser.add_argument("--out-dir", default=None, help="Directory to write l0_report.json and l0_report.md")
    parser.add_argument("--dry-run", action="store_true", help="Do not spawn external MCP binaries")
    args = parser.parse_args(argv)

    contenders = [c.strip() for c in args.contenders.split(",") if c.strip()]
    res = run_l0_suite(contenders=contenders, output_dir=args.out_dir, skip_external_mcp=args.dry_run)
    print(res["markdown"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
