"""L2-A / L2-B Live Web Governance: Per-Task Clustering & Frozen Ground-Truth Snapshots.

Anti-drift architecture:
1. Per-Task Cluster Window (`CLUSTER_WINDOW_S = 900` default; tasks can override
   via `gt_cache_ttl_s` / `volatility`): All contenders run a given L2 live task
   within the same window, sharing one frozen snapshot.
2. Pre-Flight Liveness Probe & Circuit Breaker: Checks HTTP 2xx/3xx, anti-bot/CAPTCHA
   markers, and required text anchors before launching contenders. Liveness failures
   mark the task `QUARANTINED`, while live ground-truth extraction failures raise
   `TruthExtractionError` and are recorded as `TASK_BROKEN` so broken tasks are
   excluded uniformly from every contender's denominator (never masked as Agent FAIL
   or silent empty-set PASS).
3. Real Dynamic Ground-Truth Extractors: Dynamically fetches current release tags,
   PyPI versions, arXiv #1 paper IDs/titles, Hacker News #1 titles, Node.js LTS
   lines, Rust/Go releases, and verified concept anchors, persisting frozen
   `<task_id>.ground_truth_snapshot.json` with UTC timestamp and SHA-256 for
   deterministic offline re-grading.
"""

from __future__ import annotations

import hashlib
import html as html_lib
import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from cra_bench.scoring.normalize import normalize_text

SUITE_DIR = Path(__file__).resolve().parent
TASKS_PATH = SUITE_DIR / "tasks.json"

CLUSTER_WINDOW_S = 900  # 15 minutes default fallback

ANTIBOT_MARKERS = (
    "verify you are human",
    "cf-turnstile",
    "g-recaptcha",
    "hcaptcha",
    "access denied",
    "robot check",
    "just a moment...",
)

L2_RESERVE_POOL: list[dict[str, Any]] = [
    {
        "task_id": "l2a_reserve_01_python_docs",
        "track": "general_web",
        "volatility": "static",
        "target_url": "https://docs.python.org/3/library/asyncio.html",
        "anchors": ["asyncio"],
        "prompt": "Find the signature of asyncio.TaskGroup on the official Python 3 asyncio docs.",
    },
    {
        "task_id": "l2a_reserve_02_mdn_fetch",
        "track": "general_web",
        "volatility": "static",
        "target_url": "https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API",
        "anchors": ["Fetch API"],
        "prompt": "Extract the primary interfaces listed on the MDN Fetch API overview page.",
    },
    {
        "task_id": "l2b_reserve_01_cn_open_docs",
        "track": "general_web",
        "volatility": "static",
        "target_url": "https://docs.python.org/zh-cn/3/library/json.html",
        "anchors": ["json"],
        "prompt": "Open the official Chinese Python json module docs and report the core function names for serialization and deserialization.",
    },
]


class TruthExtractionError(RuntimeError):
    """Raised when live ground-truth extraction fails, returns empty data, or detects page drift."""


def load_live_tasks(suite: str | None = None, tasks_path: Path | None = None) -> list[dict[str, Any]]:
    """Load the 32 audited Live-Web (18) + Live-CN (14) TaskSpec dicts from Harbor directories."""
    if tasks_path is not None and tasks_path.is_file():
        data = json.loads(tasks_path.read_text(encoding="utf-8"))
        tasks = list(data["tasks"] if isinstance(data, dict) else data)
        return [t for t in tasks if t.get("suite") == suite] if suite else tasks
    from cra_bench.harbor import discover_harbor_tasks

    suites_root = SUITE_DIR.parent
    target_suites = [suite] if suite else ["l2a_live_web", "l2b_live_cn"]
    tasks: list[dict[str, Any]] = []
    for sid in target_suites:
        sdir = suites_root / sid
        if sdir.is_dir():
            tasks.extend(pkg.to_task_spec() for pkg in discover_harbor_tasks(sdir))
    return tasks


def _strip_tags(fragment: str) -> str:
    no_tags = re.sub(r"<[^>]+>", " ", fragment)
    return re.sub(r"\s+", " ", html_lib.unescape(no_tags)).strip()


def _require_non_empty(value: str, field_name: str, extractor_id: str) -> str:
    cleaned = str(value or "").strip()
    if not cleaned:
        raise TruthExtractionError(
            f"[{extractor_id}] Missing or empty required ground-truth field '{field_name}'"
        )
    return cleaned


def _require_must_include(tokens: list[str], extractor_id: str) -> list[str]:
    cleaned = [str(tok).strip() for tok in tokens if str(tok).strip()]
    if not cleaned:
        raise TruthExtractionError(
            f"[{extractor_id}] Extracted empty 'must_include' ground-truth token list"
        )
    return cleaned


def extract_dynamic_ground_truth(
    task: dict[str, Any],
    page_html: str,
    *,
    http_fetcher: Callable[[str], tuple[int, str]] | None = None,
) -> dict[str, Any]:
    """Extract deterministic live ground-truth tokens and structured values from fetched page/API.

    Raises:
        TruthExtractionError: If the HTML/API response is empty, fails HTTP/JSON checks,
            misses required fields, or drifts away from expected page structure.
    """
    if not isinstance(page_html, str) or not page_html.strip():
        raise TruthExtractionError("Empty page HTML received for ground-truth extraction")

    spec = task.get("check_spec") or {}
    extractor_id = str(spec.get("extractor_id") or "html_anchors").strip()
    params = spec.get("extractor_params") or {}
    fetcher = http_fetcher or LiveGroundTruthSnapshotter._default_fetch

    title_m = re.search(r"<title[^>]*>(.*?)</title>", page_html, re.IGNORECASE | re.DOTALL)
    page_title = _strip_tags(title_m.group(1)) if title_m else ""

    if extractor_id == "pypi_json":
        pkg = _require_non_empty(str(params.get("package") or ""), "package", extractor_id)
        api_url = f"https://pypi.org/pypi/{pkg}/json"
        try:
            code, body = fetcher(api_url)
        except Exception as exc:
            raise TruthExtractionError(f"[{extractor_id}] HTTP request failed for {api_url}: {exc}") from exc
        if code < 200 or code >= 300:
            raise TruthExtractionError(f"[{extractor_id}] Non-2xx HTTP status {code} for {api_url}")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            raise TruthExtractionError(f"[{extractor_id}] Invalid JSON from {api_url}: {exc}") from exc
        meta = payload.get("info") if isinstance(payload, dict) else None
        if not isinstance(meta, dict):
            raise TruthExtractionError(f"[{extractor_id}] Missing 'info' object in PyPI JSON for '{pkg}'")
        version = _require_non_empty(str(meta.get("version") or ""), "latest_version", extractor_id)
        req_py = str(meta.get("requires_python") or "").strip()
        license_name = str(meta.get("license") or meta.get("license_expression") or "").strip()
        must = _require_must_include([version], extractor_id)
        return {
            "extractor_id": extractor_id,
            "package": pkg,
            "latest_version": version,
            "requires_python": req_py,
            "license": license_name[:120],
            "page_title": page_title,
            "must_include": must,
        }

    if extractor_id == "github_latest_release":
        repo = _require_non_empty(str(params.get("repo") or ""), "repo", extractor_id)
        m = re.search(rf'href="/{re.escape(repo)}/releases/tag/([^"/?#]+)"', page_html)
        if not m:
            raise TruthExtractionError(
                f"[{extractor_id}] Could not find latest release tag link for '{repo}' (possible page drift)"
            )
        tag = _require_non_empty(html_lib.unescape(m.group(1)), "latest_tag", extractor_id)
        ver_core = _require_non_empty(tag.lstrip("vV"), "version_core", extractor_id)
        must = _require_must_include([ver_core], extractor_id)
        return {
            "extractor_id": extractor_id,
            "repo": repo,
            "latest_tag": tag,
            "version_core": ver_core,
            "page_title": page_title,
            "must_include": must,
        }

    if extractor_id == "arxiv_recent_top":
        cat = str(params.get("category") or "").strip()
        id_m = re.search(r"arXiv:([0-9]{4}\.[0-9]{4,5})", page_html)
        title_blk = re.search(
            r"<div class=['\"]list-title[^'\"]*['\"][^>]*>.*?</span>(.*?)</div>",
            page_html,
            re.IGNORECASE | re.DOTALL,
        )
        arxiv_id = _require_non_empty(id_m.group(1) if id_m else "", "top_arxiv_id", extractor_id)
        paper_title = _require_non_empty(
            _strip_tags(title_blk.group(1)) if title_blk else "",
            "top_paper_title",
            extractor_id,
        )
        must = _require_must_include([arxiv_id], extractor_id)
        return {
            "extractor_id": extractor_id,
            "category": cat,
            "top_arxiv_id": arxiv_id,
            "top_paper_title": paper_title,
            "page_title": page_title,
            "must_include": must,
        }

    if extractor_id == "hackernews_top":
        m = re.search(
            r"<span class=['\"]titleline['\"][^>]*>\s*<a[^>]*>(.*?)</a>",
            page_html,
            re.IGNORECASE | re.DOTALL,
        )
        top_title = _require_non_empty(
            _strip_tags(m.group(1)) if m else "",
            "top_story_title",
            extractor_id,
        )
        # Require key distinctive words from the #1 headline (len >= 4) for resilient matching.
        words = [w for w in re.findall(r"[A-Za-z0-9]{4,}", top_title)][:3]
        must = _require_must_include(words if words else [top_title], extractor_id)
        return {
            "extractor_id": extractor_id,
            "top_story_title": top_title,
            "page_title": page_title,
            "must_include": must,
        }

    if extractor_id == "nodejs_lts":
        api_url = "https://nodejs.org/dist/index.json"
        try:
            code, body = fetcher(api_url)
        except Exception as exc:
            raise TruthExtractionError(f"[{extractor_id}] HTTP request failed for {api_url}: {exc}") from exc
        if code < 200 or code >= 300:
            raise TruthExtractionError(f"[{extractor_id}] Non-2xx HTTP status {code} for {api_url}")
        try:
            rows = json.loads(body)
        except json.JSONDecodeError as exc:
            raise TruthExtractionError(f"[{extractor_id}] Invalid JSON from {api_url}: {exc}") from exc
        if not isinstance(rows, list):
            raise TruthExtractionError(f"[{extractor_id}] Expected JSON array from {api_url}")
        lts_ver = ""
        lts_name = ""
        for row in rows:
            if isinstance(row, dict) and row.get("lts"):
                lts_ver = str(row.get("version") or "").lstrip("v").strip()
                lts_name = str(row.get("lts") or "").strip()
                break
        lts_ver = _require_non_empty(lts_ver, "active_lts_version", extractor_id)
        lts_name = _require_non_empty(lts_name, "active_lts_codename", extractor_id)
        major = _require_non_empty(lts_ver.split(".")[0], "active_lts_major", extractor_id)
        must = _require_must_include([major, lts_name], extractor_id)
        return {
            "extractor_id": extractor_id,
            "active_lts_version": lts_ver,
            "active_lts_codename": lts_name,
            "page_title": page_title,
            "must_include": must,
        }

    if extractor_id == "rust_latest_release":
        m = re.search(r"Stable:\s*(1\.\d+\.\d+)", page_html)
        if not m:
            m = re.search(r"Rust\s+(1\.\d+\.\d+)", page_html)
        if not m:
            m = re.search(r"/releases/(1\.\d+\.\d+)", page_html)
        ver = _require_non_empty(m.group(1) if m else "", "latest_rust_version", extractor_id)
        must = _require_must_include([ver], extractor_id)
        return {
            "extractor_id": extractor_id,
            "latest_rust_version": ver,
            "page_title": page_title,
            "must_include": must,
        }

    if extractor_id == "python_downloads_latest":
        m = re.search(r"Download Python\s+(3\.\d+\.\d+)", page_html)
        ver = _require_non_empty(m.group(1) if m else "", "latest_python_version", extractor_id)
        must = _require_must_include([ver], extractor_id)
        return {
            "extractor_id": extractor_id,
            "latest_python_version": ver,
            "page_title": page_title,
            "must_include": must,
        }

    if extractor_id == "go_latest_release":
        m = re.search(r"\b(go1\.\d+(?:\.\d+)?)\b", page_html)
        ver = _require_non_empty(m.group(1) if m else "", "latest_go_version", extractor_id)
        must = _require_must_include([ver], extractor_id)
        return {
            "extractor_id": extractor_id,
            "latest_go_version": ver,
            "page_title": page_title,
            "must_include": must,
        }

    if extractor_id == "python_docs_version":
        m = re.search(r"Python\s+(3\.\d+(?:\.\d+)?)", page_title or page_html)
        ver = _require_non_empty(m.group(1) if m else "", "docs_python_version", extractor_id)
        must = _require_must_include([ver], extractor_id)
        return {
            "extractor_id": extractor_id,
            "docs_python_version": ver,
            "page_title": page_title,
            "must_include": must,
        }

    if extractor_id == "html_anchors":
        expected_tokens = [
            str(t).strip()
            for t in (params.get("expected_tokens") or spec.get("required_anchors") or [])
            if str(t).strip()
        ]
        if not expected_tokens:
            raise TruthExtractionError(
                f"[{extractor_id}] No expected_tokens or required_anchors configured"
            )
        norm_html = normalize_text(page_html)
        verified_tokens: list[str] = []
        missing_tokens: list[str] = []
        for tok in expected_tokens:
            if normalize_text(tok) in norm_html:
                verified_tokens.append(tok)
            else:
                missing_tokens.append(tok)
        if missing_tokens:
            raise TruthExtractionError(
                f"[{extractor_id}] Expected tokens missing from live page (possible drift): {', '.join(missing_tokens)}"
            )
        must = _require_must_include(verified_tokens, extractor_id)
        return {
            "extractor_id": extractor_id,
            "page_title": page_title,
            "verified_tokens": verified_tokens,
            "must_include": must,
        }

    raise TruthExtractionError(f"Unknown extractor_id: '{extractor_id}'")


@dataclass
class LivenessResult:
    task_id: str
    url: str
    alive: bool
    status: str  # "OK" | "QUARANTINED" | "TASK_BROKEN"
    http_status: int
    reason: str
    checked_at_utc: str
    content_sha256: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class LiveGroundTruthSnapshotter:
    """Manages pre-flight probing, dynamic extraction, cluster windowing, and snapshot persistence."""

    def __init__(
        self,
        snapshot_dir: Path | str,
        cluster_window_s: int = CLUSTER_WINDOW_S,
        http_fetcher: Callable[[str], tuple[int, str]] | None = None,
    ) -> None:
        self.snapshot_dir = Path(snapshot_dir)
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        self.cluster_window_s = cluster_window_s
        self._fetcher = http_fetcher or self._default_fetch
        self._last_html_by_url: dict[str, str] = {}

    @staticmethod
    def _default_fetch(url: str) -> tuple[int, str]:
        last_exc: Exception | None = None
        for attempt in range(2):
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "CraBench-LivenessProbe/1.0 (+https://example.com/cra-bench)"},
                method="GET",
            )
            try:
                with urllib.request.urlopen(req, timeout=12.0) as resp:
                    return resp.status, resp.read().decode("utf-8", errors="replace")
            except urllib.error.HTTPError as err:
                return err.code, err.read().decode("utf-8", errors="replace")
            except Exception as exc:
                last_exc = exc
                if attempt == 0:
                    time.sleep(0.4)
        assert last_exc is not None
        raise last_exc

    def probe_liveness(self, task_id: str, url: str, required_anchors: list[str] | None = None) -> LivenessResult:
        now_utc = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        try:
            code, html = self._fetcher(url)
        except Exception as exc:
            return LivenessResult(
                task_id=task_id,
                url=url,
                alive=False,
                status="QUARANTINED",
                http_status=0,
                reason=f"Network error: {exc}",
                checked_at_utc=now_utc,
            )

        if code < 200 or code >= 400:
            return LivenessResult(
                task_id=task_id,
                url=url,
                alive=False,
                status="QUARANTINED",
                http_status=code,
                reason=f"Non-2xx HTTP status: {code}",
                checked_at_utc=now_utc,
            )

        if not isinstance(html, str) or not html.strip():
            return LivenessResult(
                task_id=task_id,
                url=url,
                alive=False,
                status="TASK_BROKEN",
                http_status=code,
                reason="TruthExtractionError: Empty response body from target URL",
                checked_at_utc=now_utc,
            )

        lower = html.lower()
        for marker in ANTIBOT_MARKERS:
            if marker in lower:
                return LivenessResult(
                    task_id=task_id,
                    url=url,
                    alive=False,
                    status="QUARANTINED",
                    http_status=code,
                    reason=f"Anti-bot/CAPTCHA gate detected ({marker})",
                    checked_at_utc=now_utc,
                )

        norm_html = normalize_text(html)
        missing_anchors = [a for a in (required_anchors or []) if normalize_text(a) not in norm_html]
        if missing_anchors:
            return LivenessResult(
                task_id=task_id,
                url=url,
                alive=False,
                status="QUARANTINED",
                http_status=code,
                reason=f"Missing required page anchors: {', '.join(missing_anchors)}",
                checked_at_utc=now_utc,
            )

        self._last_html_by_url[url] = html
        digest = hashlib.sha256(html.encode("utf-8")).hexdigest()
        return LivenessResult(
            task_id=task_id,
            url=url,
            alive=True,
            status="OK",
            http_status=code,
            reason="ok",
            checked_at_utc=now_utc,
            content_sha256=digest,
        )

    def freeze_snapshot(
        self,
        task_id: str,
        url: str,
        extracted_truth: dict[str, Any],
        required_anchors: list[str] | None = None,
        *,
        liveness_override: LivenessResult | None = None,
        cluster_window_s: int | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        """Probe liveness, then persist frozen `ground_truth_snapshot.json` with SHA-256."""
        liveness = liveness_override or self.probe_liveness(task_id, url, required_anchors=required_anchors)
        status = liveness.status
        final_truth: dict[str, Any] | None = extracted_truth if liveness.alive else None
        err_msg = error

        if liveness.alive and (not isinstance(extracted_truth, dict) or not extracted_truth):
            status = "TASK_BROKEN"
            final_truth = None
            err_msg = err_msg or "TruthExtractionError: Empty ground-truth payload"
            liveness = LivenessResult(
                task_id=liveness.task_id,
                url=liveness.url,
                alive=False,
                status="TASK_BROKEN",
                http_status=liveness.http_status,
                reason=err_msg,
                checked_at_utc=liveness.checked_at_utc,
                content_sha256=liveness.content_sha256,
            )

        window_s = int(cluster_window_s or self.cluster_window_s)
        now_ts = int(time.time())
        canonical_truth = json.dumps(final_truth or {}, sort_keys=True, ensure_ascii=False)
        truth_sha256 = hashlib.sha256(canonical_truth.encode("utf-8")).hexdigest()

        record: dict[str, Any] = {
            "schema_version": "l2-gt-snapshot-v2",
            "task_id": task_id,
            "url": url,
            "status": status,
            "liveness": liveness.to_dict(),
            "captured_at_epoch": now_ts,
            "expires_at_epoch": now_ts + window_s,
            "cluster_window_s": window_s,
            "ground_truth": final_truth,
            "ground_truth_sha256": truth_sha256,
        }
        if err_msg:
            record["error"] = err_msg

        out_file = self.snapshot_dir / f"{task_id}.ground_truth_snapshot.json"
        out_file.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return record

    def capture_task_snapshot(self, task: dict[str, Any]) -> dict[str, Any]:
        """Pre-flight probe + live dynamic ground-truth extraction + snapshot persistence."""
        task_id = str(task["task_id"])
        spec = task.get("check_spec") or {}
        url = str(spec.get("url") or task.get("start_path") or "")
        anchors = list(spec.get("required_anchors") or [])
        window_s = int(task.get("gt_cache_ttl_s") or spec.get("cluster_window_s") or self.cluster_window_s)

        liveness = self.probe_liveness(task_id, url, required_anchors=anchors)
        if not liveness.alive:
            return self.freeze_snapshot(
                task_id,
                url,
                extracted_truth={},
                required_anchors=anchors,
                liveness_override=liveness,
                cluster_window_s=window_s,
                error=liveness.reason if liveness.status == "TASK_BROKEN" else None,
            )

        html = self._last_html_by_url.get(url, "")
        try:
            extracted = extract_dynamic_ground_truth(task, html, http_fetcher=self._fetcher)
        except TruthExtractionError as exc:
            broken_liveness = LivenessResult(
                task_id=task_id,
                url=url,
                alive=False,
                status="TASK_BROKEN",
                http_status=liveness.http_status,
                reason=f"TruthExtractionError: {exc}",
                checked_at_utc=liveness.checked_at_utc,
                content_sha256=liveness.content_sha256,
            )
            return self.freeze_snapshot(
                task_id,
                url,
                extracted_truth={},
                required_anchors=anchors,
                liveness_override=broken_liveness,
                cluster_window_s=window_s,
                error=str(exc),
            )

        return self.freeze_snapshot(
            task_id,
            url,
            extracted_truth=extracted,
            required_anchors=anchors,
            liveness_override=liveness,
            cluster_window_s=window_s,
        )

    def load_snapshot(self, task_id: str) -> dict[str, Any] | None:
        path = self.snapshot_dir / f"{task_id}.ground_truth_snapshot.json"
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def is_within_cluster_window(self, snapshot: dict[str, Any], now_epoch: int | None = None) -> bool:
        now_ts = int(time.time()) if now_epoch is None else now_epoch
        return snapshot.get("status") == "OK" and now_ts <= int(snapshot.get("expires_at_epoch", 0))

    @staticmethod
    def evaluate_answer_against_snapshot(
        task: dict[str, Any],
        answer_text: str | None,
        snapshot: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Deterministic + hybrid-judge-ready evaluation against a frozen snapshot.

        Never treats empty ground truth or broken/quarantined snapshots as PASS or
        Agent FAIL; explicitly marks them excluded from the denominator.
        """
        if not snapshot or snapshot.get("status") != "OK":
            snap_status = str((snapshot or {}).get("status") or "QUARANTINED")
            if snap_status not in ("QUARANTINED", "TASK_BROKEN"):
                snap_status = "TASK_BROKEN"
            reason = (
                (snapshot or {}).get("error")
                or (snapshot or {}).get("liveness", {}).get("reason")
                or "Missing or quarantined snapshot"
            )
            return {
                "ok": False,
                "score": 0.0,
                "status": snap_status,
                "excluded_from_denominator": True,
                "reason": reason,
                "check_details": [],
            }

        gt = snapshot.get("ground_truth")
        if not isinstance(gt, dict):
            return {
                "ok": False,
                "score": 0.0,
                "status": "TASK_BROKEN",
                "excluded_from_denominator": True,
                "reason": "TruthExtractionError: snapshot ground_truth is missing or invalid",
                "check_details": [],
            }

        required = [str(tok).strip() for tok in (gt.get("must_include") or []) if str(tok).strip()]
        if not required:
            return {
                "ok": False,
                "score": 0.0,
                "status": "TASK_BROKEN",
                "excluded_from_denominator": True,
                "reason": "TruthExtractionError: snapshot ground_truth.must_include is empty",
                "check_details": [],
            }

        ans = (answer_text or "").strip()
        ans_norm = normalize_text(ans)
        matched: list[str] = []
        missing: list[str] = []
        check_details: list[dict[str, Any]] = []
        for idx, tok in enumerate(required):
            tok_norm = normalize_text(tok)
            hit = bool(ans_norm) and bool(tok_norm) and tok_norm in ans_norm
            if hit:
                matched.append(tok)
            else:
                missing.append(tok)
            check_details.append(
                {
                    "check": f"must_include_{idx + 1}",
                    "ok": hit,
                    "expected": tok,
                    "got": ans[:200],
                    "detail": "matched" if hit else f"missing expected token '{tok}'",
                }
            )

        ok = bool(ans_norm) and not missing
        return {
            "ok": ok,
            "score": round(len(matched) / len(required), 4),
            "deterministic_pass": ok,
            "needs_judge": True,
            "matched_tokens": matched,
            "missing_tokens": missing,
            "check_details": check_details,
            "ground_truth_sha256": snapshot.get("ground_truth_sha256", ""),
        }

    @staticmethod
    def build_per_task_schedule(tasks: list[dict[str, Any]], contenders: list[str]) -> list[dict[str, Any]]:
        """Build outer-loop-by-task cluster plan so all contenders share each task window."""
        schedule: list[dict[str, Any]] = []
        for idx, task in enumerate(tasks):
            rotated = contenders[idx % len(contenders):] + contenders[:idx % len(contenders)] if contenders else []
            schedule.append(
                {
                    "task_id": task["task_id"],
                    "cluster_window_s": task.get("gt_cache_ttl_s")
                    or (task.get("check_spec") or {}).get("cluster_window_s")
                    or CLUSTER_WINDOW_S,
                    "contender_order": rotated,
                }
            )
        return schedule
