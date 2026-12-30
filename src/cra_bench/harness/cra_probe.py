"""M0-1 Cra multi-instance concurrent isolation & keepalive stress probe."""

from __future__ import annotations

import http.server
import json
import secrets
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import psutil

from cra_bench.harness.contenders import CraIsolatedInstance, resolve_cra_executable
from cra_bench.harness.sandbox import ProcessRegistry
from cra_bench.models import CraProbeReport, ProbeInstanceResult


class _ProbeHandler(http.server.BaseHTTPRequestHandler):
    markers: dict[str, str] = {}

    def do_GET(self) -> None:
        if self.path.startswith("/inst/"):
            idx = self.path.split("/inst/", 1)[1].split("?", 1)[0]
            marker = self.markers.get(idx, "UNKNOWN")
            body = (
                f"<!doctype html><html><head><title>Probe-{idx}-{marker}</title></head>"
                f"<body><h1 id='m'>{marker}</h1>"
                f"<script>localStorage.setItem('probe_marker', {json.dumps(marker)});</script>"
                f"</body></html>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, *_args: Any) -> None:
        pass


def _extract_mcp_text(resp: dict[str, Any]) -> str:
    result = resp.get("result") or {}
    parts = [
        str(item.get("text", ""))
        for item in result.get("content", [])
        if isinstance(item, dict) and item.get("type") == "text"
    ]
    return "\n".join(parts)


def run_cra_probe(
    *,
    cra_app_path: str | Path = "/Applications/Cra.app",
    instances: int = 4,
    hold_s: float = 18.0,
    sandbox_root: str | Path = "/tmp/cb",
) -> CraProbeReport:
    """Launch N isolated background Cra instances concurrently and verify RSS, zero crosstalk, and >15s keepalive."""
    exe = resolve_cra_executable(cra_app_path)
    if exe is None:
        raise FileNotFoundError(f"Cra executable not found at {cra_app_path}")

    t_total0 = time.monotonic()
    batch_id = f"prb{secrets.token_hex(2)}"
    probe_root = Path(sandbox_root) / batch_id
    probe_root.mkdir(parents=True, exist_ok=True)
    registry = ProcessRegistry(sandbox_root, batch_id)

    markers = {str(i): f"CRA_ISO_{i}_{secrets.token_hex(4)}" for i in range(instances)}
    handler_cls = type("BoundProbeHandler", (_ProbeHandler,), {"markers": markers})
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    port = httpd.server_address[1]
    srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    srv_thread.start()

    inst_objs: list[CraIsolatedInstance] = []
    boot_errors: dict[int, str] = {}
    tool_counts: dict[int, int] = {}
    observed_markers: dict[int, str] = {}
    rss_snapshots: dict[int, float] = {}
    keepalive_ok_map: dict[int, bool] = {}
    keepalive_dur_map: dict[int, float] = {}
    clean_exit_map: dict[int, bool] = {}
    pids_seen: list[int] = []

    try:
        for i in range(instances):
            inst_dir = probe_root / f"i{i}"
            inst_objs.append(
                CraIsolatedInstance(
                    executable=exe,
                    data_dir=inst_dir / "cra",
                    downloads_dir=inst_dir / "dl",
                    allows_repl=False,
                    allows_scripts=True,
                    registry=registry,
                    run_id=f"{batch_id}-i{i}",
                    heartbeat_interval_s=4.0,
                )
            )

        def _boot_and_check(i: int) -> None:
            inst = inst_objs[i]
            try:
                inst.start(boot_timeout_s=30.0)
                if inst.process is not None:
                    pids_seen.append(inst.process.pid)
                client = inst.connect_client(client_name=f"probe-verify-{i}")
                try:
                    tools = client.list_tools()
                    tool_counts[i] = len(tools)
                    url = f"http://127.0.0.1:{port}/inst/{i}"
                    open_resp = client.call_tool("tab_open", {"url": url, "windowless": True})
                    tab_id = None
                    sc = (open_resp.get("result") or {}).get("structuredContent") or {}
                    if isinstance(sc, dict):
                        tab_id = sc.get("tabId") or sc.get("id")
                    if not tab_id:
                        txt = _extract_mcp_text(open_resp)
                        try:
                            parsed_txt = json.loads(txt)
                            tab_id = parsed_txt.get("tabId") or parsed_txt.get("id")
                        except Exception:
                            pass
                    if not tab_id:
                        tabs_resp = client.call_tool("tabs_list", {})
                        tabs_txt = _extract_mcp_text(tabs_resp)
                        observed_markers[i] = tabs_txt
                    else:
                        time.sleep(0.5)
                        read_resp = client.call_tool("page_read", {"tabId": tab_id})
                        observed_markers[i] = _extract_mcp_text(read_resp)
                finally:
                    client.close()
                rss_snapshots[i] = inst.rss_tree_mb()
            except Exception as exc:
                boot_errors[i] = str(exc)

        with ThreadPoolExecutor(max_workers=instances) as pool:
            futs = [pool.submit(_boot_and_check, i) for i in range(instances)]
            for f in futs:
                f.result()

        # Hold past 15s MCPAutoQuit threshold with active keepalive heartbeat
        hold_t0 = time.monotonic()
        peak_combined_rss = sum(inst.rss_tree_mb() for inst in inst_objs)
        while (time.monotonic() - hold_t0) < hold_s:
            time.sleep(min(2.0, max(0.2, hold_s - (time.monotonic() - hold_t0))))
            cur_rss = sum(inst.rss_tree_mb() for inst in inst_objs)
            if cur_rss > peak_combined_rss:
                peak_combined_rss = cur_rss

        # Verify all instances survived keepalive hold without auto-quitting
        for i, inst in enumerate(inst_objs):
            held = round(time.monotonic() - hold_t0, 2)
            keepalive_dur_map[i] = held
            if i in boot_errors or not inst.is_alive():
                keepalive_ok_map[i] = False
                continue
            try:
                c = inst.connect_client(client_name=f"probe-post-hold-{i}")
                try:
                    keepalive_ok_map[i] = c.ping()
                    rss_snapshots[i] = max(rss_snapshots.get(i, 0.0), inst.rss_tree_mb())
                finally:
                    c.close()
            except Exception as exc:
                keepalive_ok_map[i] = False
                boot_errors[i] = f"post-hold connect failed: {exc}"

    finally:
        for i, inst in enumerate(inst_objs):
            clean_exit_map[i] = inst.stop()
        httpd.shutdown()
        httpd.server_close()
        shutil.rmtree(probe_root, ignore_errors=True)

    orphan_count = sum(1 for pid in pids_seen if psutil.pid_exists(pid))

    results: list[ProbeInstanceResult] = []
    for i, inst in enumerate(inst_objs):
        expected = markers[str(i)]
        obs = observed_markers.get(i, "")
        other_markers = [m for k, m in markers.items() if k != str(i)]
        isolated_ok = (
            i not in boot_errors
            and expected in obs
            and not any(other in obs for other in other_markers)
        )
        results.append(
            ProbeInstanceResult(
                instance_index=i,
                pid=pids_seen[i] if i < len(pids_seen) else 0,
                data_dir=str(inst.data_dir),
                socket_path=str(inst.socket_path),
                socket_path_bytes=len(str(inst.socket_path).encode("utf-8")),
                browser_boot_s=inst.boot_s,
                rss_tree_mb=rss_snapshots.get(i, 0.0),
                tool_count=tool_counts.get(i, 0),
                observed_marker=expected if expected in obs else obs[:80],
                expected_marker=expected,
                isolated_ok=isolated_ok,
                survived_keepalive_s=keepalive_dur_map.get(i, 0.0),
                keepalive_ok=keepalive_ok_map.get(i, False),
                clean_exit=clean_exit_map.get(i, False),
                error=boot_errors.get(i),
            )
        )

    ready_results = [r for r in results if r.error is None]
    boot_times = [r.browser_boot_s for r in ready_results] or [0.0]
    per_inst_rss = [r.rss_tree_mb for r in ready_results if r.rss_tree_mb > 0]
    rec_mem = int(max(1024, (max(per_inst_rss) if per_inst_rss else 1600) * 1.35))

    zero_crosstalk = len(ready_results) == instances and all(r.isolated_ok for r in results)
    all_keepalive = len(ready_results) == instances and all(r.keepalive_ok for r in results)
    passed = (
        len(ready_results) == instances
        and zero_crosstalk
        and all_keepalive
        and orphan_count == 0
    )

    return CraProbeReport(
        cra_app_path=str(cra_app_path),
        instances_requested=instances,
        instances_ready=len(ready_results),
        hold_duration_s=hold_s,
        total_wall_s=round(time.monotonic() - t_total0, 2),
        peak_combined_rss_mb=round(peak_combined_rss, 2),
        avg_boot_s=round(sum(boot_times) / len(boot_times), 3),
        max_boot_s=round(max(boot_times), 3),
        zero_crosstalk=zero_crosstalk,
        all_keepalive_survived=all_keepalive,
        orphan_pids_remaining=orphan_count,
        recommended_mem_reserve_mb=rec_mem,
        passed=passed,
        instances=results,
    )
