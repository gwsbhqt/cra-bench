"""Track A1: Deterministic end-state verifier implementing the 6 iron laws.

Iron Laws enforced:
1. Never truncate ``final_text`` at 2,000 chars (supports >= 200 KB for intact JSON).
2. Semantic normalization for numbers, Markdown decorations, dates, JSON, and lists.
3. Baseline diff & final-state verification (prevents pre-existing or historical-GET phantoms).
4. Exact multi-target set verification (all required targets must be present).
5. Write checks verify HTTP 2xx/3xx status and scoped DOM containers (rejecting HTTP 500/closed pages).
6. Explicit separation of ``INFRA_ERROR`` vs ``AGENT_FAIL`` so infrastructure faults never
   corrupt agent accuracy or efficiency denominators.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any

from cra_bench.scoring.normalize import normalize_shortcut, normalize_text


DEFAULT_MAX_FINAL_TEXT_BYTES = 256 * 1024  # 256 KB (> 200 KB iron law minimum)


class OutcomeStatus(str, Enum):
    PASS = "PASS"
    AGENT_FAIL = "AGENT_FAIL"
    TIMEOUT = "TIMEOUT"
    CHEAT_VIOLATION = "CHEAT_VIOLATION"
    INFRA_ERROR = "INFRA_ERROR"
    TASK_BROKEN = "TASK_BROKEN"
    SKIPPED = "SKIPPED"


INFRA_ERROR_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bHTTP\s*(?:429|502|503|504)\b", re.IGNORECASE),
    re.compile(r"\brate[_\s-]?limit(?:ed| exceeded)?\b", re.IGNORECASE),
    re.compile(r"\b(?:container[_\s-]?crash|docker[_\s-]?error|oom[_\s-]?kill)\b", re.IGNORECASE),
    re.compile(r"\b(?:connection[_\s-]?refused|network[_\s-]?unreachable|dns[_\s-]?failure)\b", re.IGNORECASE),
    re.compile(r"\b(?:sandbox[_\s-]?setup[_\s-]?error|post[_\s-]?read[_\s-]?infra)\b", re.IGNORECASE),
    re.compile(r"\b(?:upstream[_\s-]?api[_\s-]?error|service[_\s-]?unavailable|bad[_\s-]?gateway)\b", re.IGNORECASE),
)

_MARKDOWN_DECORATION_RE = re.compile(r"(?:\*\*|__|~~|`)")
_WHITESPACE_RE = re.compile(r"\s+")

_DATE_FORMATS: tuple[str, ...] = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%m/%d/%Y",
    "%d-%m-%Y",
    "%B %d, %Y",
    "%b %d, %Y",
    "%d %B %Y",
    "%d %b %Y",
    "%Y.%m.%d",
)
# Matches CJK date literals of the form YYYY-MM-DD written with year/month/day characters.
_CN_DATE_RE = re.compile(r"(\d{4})\s*\u5e74\s*(\d{1,2})\s*\u6708\s*(\d{1,2})\s*\u65e5")
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)


@dataclass
class CheckItemResult:
    check_id: str
    check_type: str
    passed: bool
    detail: str
    expected: Any = None
    actual: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "check": self.check_id,
            "ok": self.passed,
            "expected": self.expected,
            "got": self.actual,
            "detail": self.detail,
            "check_id": self.check_id,
            "check_type": self.check_type,
            "passed": self.passed,
            "actual": self.actual,
        }


@dataclass
class VerificationResult:
    passed: bool
    status: OutcomeStatus
    matched_count: int
    total_checks: int
    check_details: list[dict[str, Any]] = field(default_factory=list)
    infra_error: str | None = None
    failure_reasons: list[str] = field(default_factory=list)
    normalized_extracted: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "status": self.status.value,
            "matched_count": self.matched_count,
            "total_checks": self.total_checks,
            "matched_summary": f"{self.matched_count}/{self.total_checks}",
            "check_details": self.check_details,
            "infra_error": self.infra_error,
            "failure_reasons": self.failure_reasons,
            "normalized_extracted": self.normalized_extracted,
        }


def detect_infra_error(run_output: dict[str, Any]) -> str | None:
    """Distinguish genuine infrastructure failures from agent task failures."""
    explicit = run_output.get("infra_error")
    if explicit:
        return str(explicit)

    status_field = str(run_output.get("status", "")).upper()
    if status_field == "INFRA_ERROR":
        return str(run_output.get("error") or "explicit_infra_error")

    for key in ("harness_error", "driver_error", "post_read_error", "error"):
        val = run_output.get(key)
        if not val:
            continue
        text = str(val)
        for pat in INFRA_ERROR_PATTERNS:
            if pat.search(text):
                return f"{key}: {text[:240]}"
    return None


def strip_markdown_and_noise(text: str, *, casefold: bool = False) -> str:
    """Remove Markdown formatting wrappers and apply Unicode NFKC/punctuation normalization."""
    cleaned = _MARKDOWN_DECORATION_RE.sub("", text)
    cleaned = cleaned.strip().strip("\"'")
    return normalize_text(cleaned, casefold=casefold)


def normalize_number(value: Any) -> float | None:
    """Parse numeric values with currency symbols, commas, Markdown, or percent signs."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return None if math.isnan(value) or math.isinf(value) else float(value)
    if not isinstance(value, str):
        return None

    cleaned = strip_markdown_and_noise(value)
    # Try direct numeric parse first after stripping currency/commas
    compact = re.sub(r"[$€£¥,\s]", "", cleaned)
    is_pct = compact.endswith("%")
    if is_pct:
        compact = compact[:-1]
    try:
        num = float(compact)
        return num / 100.0 if is_pct else num
    except ValueError:
        pass

    # Fallback: extract single clear numeric token from short explanatory text
    matches = re.findall(r"[-+]?\d[\d,]*(?:\.\d+)?%?", cleaned)
    if len(matches) == 1:
        token = matches[0].replace(",", "")
        pct = token.endswith("%")
        if pct:
            token = token[:-1]
        try:
            num = float(token)
            return num / 100.0 if pct else num
        except ValueError:
            return None
    return None


def normalize_date(value: Any) -> str | None:
    """Normalize common Western and CJK date formats into ISO YYYY-MM-DD."""
    if not isinstance(value, str):
        return None
    cleaned = strip_markdown_and_noise(value)
    cn_match = _CN_DATE_RE.search(cleaned)
    if cn_match:
        y, m, d = (int(cn_match.group(1)), int(cn_match.group(2)), int(cn_match.group(3)))
        try:
            return datetime(y, m, d).strftime("%Y-%m-%d")
        except ValueError:
            return None

    # Strip ordinal suffixes like 1st, 2nd, 3rd, 24th
    no_ord = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", r"\1", cleaned, flags=re.IGNORECASE)
    for candidate in (no_ord, cleaned):
        for fmt in _DATE_FORMATS:
            try:
                return datetime.strptime(candidate, fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue

    # Search embedded ISO or Month-Day-Year pattern inside explanatory sentence
    iso_m = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", cleaned)
    if iso_m:
        return iso_m.group(1)
    mdy_m = re.search(r"\b([A-Za-z]{3,9}\s+\d{1,2},\s+\d{4})\b", no_ord)
    if mdy_m:
        for fmt in ("%B %d, %Y", "%b %d, %Y"):
            try:
                return datetime.strptime(mdy_m.group(1), fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
    slash_m = re.search(r"\b(\d{1,2}/\d{1,2}/\d{4})\b", cleaned)
    if slash_m:
        try:
            return datetime.strptime(slash_m.group(1), "%m/%d/%Y").strftime("%Y-%m-%d")
        except ValueError:
            pass
    return None


def extract_json_from_text(
    text: str,
    max_bytes: int = DEFAULT_MAX_FINAL_TEXT_BYTES,
) -> Any:
    """Parse full JSON payload from ``final_text`` without destructive 2,000-char truncation.

    Supports:
    - Pure JSON string
    - JSON inside ````json ... ```` code blocks (prefers last valid block)
    - JSON object/array embedded anywhere in long text (scans balanced brackets)
    """
    if not isinstance(text, str) or not text.strip():
        return None
    raw_bytes = text.encode("utf-8", errors="replace")
    if len(raw_bytes) > max_bytes:
        # Preserve tail where final JSON answers usually appear, up to max_bytes
        text = raw_bytes[-max_bytes:].decode("utf-8", errors="ignore")

    stripped = text.strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass

    # Prefer the last valid fenced JSON block
    fenced_blocks = _JSON_FENCE_RE.findall(text)
    for block in reversed(fenced_blocks):
        try:
            return json.loads(block.strip())
        except json.JSONDecodeError:
            continue

    # Scan for valid JSON objects/arrays from right to left (final answer bias)
    decoder = json.JSONDecoder()
    candidates: list[Any] = []
    idx = 0
    length = len(text)
    while idx < length:
        ch = text[idx]
        if ch in "{[":
            try:
                obj, end_idx = decoder.raw_decode(text, idx)
                candidates.append(obj)
                idx = end_idx
                continue
            except json.JSONDecodeError:
                pass
        idx += 1

    if candidates:
        return candidates[-1]
    return None


def _semantic_equal(
    actual: Any,
    expected: Any,
    *,
    abs_tol: float = 1e-6,
    rel_tol: float = 1e-4,
    ignore_list_order: bool = False,
    case_sensitive: bool = False,
) -> bool:
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return False
        if set(expected.keys()) != set(actual.keys()):
            return False
        return all(
            _semantic_equal(
                actual[k],
                v,
                abs_tol=abs_tol,
                rel_tol=rel_tol,
                ignore_list_order=ignore_list_order,
                case_sensitive=case_sensitive,
            )
            for k, v in expected.items()
        )

    if isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) != len(expected):
            return False
        if not ignore_list_order:
            return all(
                _semantic_equal(
                    a,
                    e,
                    abs_tol=abs_tol,
                    rel_tol=rel_tol,
                    ignore_list_order=ignore_list_order,
                    case_sensitive=case_sensitive,
                )
                for a, e in zip(actual, expected)
            )
        unmatched = list(actual)
        for e in expected:
            found_idx = -1
            for i, a in enumerate(unmatched):
                if _semantic_equal(
                    a,
                    e,
                    abs_tol=abs_tol,
                    rel_tol=rel_tol,
                    ignore_list_order=ignore_list_order,
                    case_sensitive=case_sensitive,
                ):
                    found_idx = i
                    break
            if found_idx == -1:
                return False
            unmatched.pop(found_idx)
        return True

    if isinstance(expected, bool):
        if isinstance(actual, bool):
            return actual is expected
        if isinstance(actual, str):
            norm = strip_markdown_and_noise(actual).lower()
            return (norm == "true" and expected) or (norm == "false" and not expected)
        return False

    if isinstance(expected, (int, float)):
        a_num = normalize_number(actual)
        if a_num is None:
            return False
        return math.isclose(a_num, float(expected), rel_tol=rel_tol, abs_tol=abs_tol)

    if isinstance(expected, str):
        e_date = normalize_date(expected)
        a_date = normalize_date(actual) if isinstance(actual, str) else None
        if e_date is not None and a_date is not None:
            return e_date == a_date
        if not isinstance(actual, str):
            return False
        a_clean = strip_markdown_and_noise(actual, casefold=not case_sensitive)
        e_clean = strip_markdown_and_noise(expected, casefold=not case_sensitive)
        return a_clean == e_clean

    return actual == expected


def _normalize_url(url: str) -> str:
    cleaned = url.strip()
    cleaned = re.sub(r"#.*$", "", cleaned)
    if cleaned.endswith("/") and cleaned.count("/") > 3:
        cleaned = cleaned[:-1]
    return cleaned


def _extract_state_items(state: Any, key_path: str | None) -> Any:
    cur = state
    if not key_path:
        return cur
    for part in key_path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def _item_key(item: Any) -> str:
    return json.dumps(item, sort_keys=True, ensure_ascii=False, default=str)


def _compute_baseline_delta(initial_val: Any, final_val: Any) -> Any:
    """Compute true net new/changed items between initial_state and final_state."""
    if isinstance(final_val, list):
        init_list = initial_val if isinstance(initial_val, list) else []
        init_counts: dict[str, int] = {}
        for item in init_list:
            k = _item_key(item)
            init_counts[k] = init_counts.get(k, 0) + 1
        delta: list[Any] = []
        for item in final_val:
            k = _item_key(item)
            if init_counts.get(k, 0) > 0:
                init_counts[k] -= 1
            else:
                delta.append(item)
        return delta
    if isinstance(final_val, dict):
        init_dict = initial_val if isinstance(initial_val, dict) else {}
        return {
            k: v
            for k, v in final_val.items()
            if k not in init_dict or init_dict[k] != v
        }
    if final_val == initial_val:
        return None
    return final_val


class DeterministicVerifier:
    """Track A1 deterministic verifier enforcing all 6 iron laws."""

    def __init__(self, max_final_text_bytes: int = DEFAULT_MAX_FINAL_TEXT_BYTES) -> None:
        self.max_final_text_bytes = max(max_final_text_bytes, 200 * 1024)

    def verify(
        self,
        check_spec: dict[str, Any],
        run_output: dict[str, Any],
    ) -> VerificationResult:
        """Evaluate a run's final artifacts against ``check_spec``."""
        if str(run_output.get("status", "")).upper() == "TASK_BROKEN":
            return VerificationResult(
                passed=False,
                status=OutcomeStatus.TASK_BROKEN,
                matched_count=0,
                total_checks=0,
                failure_reasons=[str(run_output.get("error") or "task_broken")],
            )

        if str(run_output.get("status", "")).upper() == "SKIPPED":
            return VerificationResult(
                passed=False,
                status=OutcomeStatus.SKIPPED,
                matched_count=0,
                total_checks=0,
                failure_reasons=["contender_skipped"],
            )

        infra_err = detect_infra_error(run_output)
        if infra_err is not None:
            return VerificationResult(
                passed=False,
                status=OutcomeStatus.INFRA_ERROR,
                matched_count=0,
                total_checks=0,
                infra_error=infra_err,
                failure_reasons=[f"infra_error: {infra_err}"],
            )

        # Normalize single check_spec or composite list of checks
        checks: list[dict[str, Any]]
        if check_spec.get("type") == "composite" and isinstance(check_spec.get("checks"), list):
            checks = check_spec["checks"]
        elif isinstance(check_spec.get("checks"), list) and "type" not in check_spec:
            checks = check_spec["checks"]
        else:
            checks = [check_spec]

        results: list[CheckItemResult] = []
        extracted: dict[str, Any] = {}
        for idx, chk in enumerate(checks):
            chk_id = str(chk.get("id") or f"check_{idx + 1}")
            res = self._run_single_check(chk_id, chk, run_output)
            results.append(res)
            extracted[chk_id] = res.actual

        matched = sum(1 for r in results if r.passed)
        total = len(results)
        all_passed = total > 0 and matched == total
        failure_reasons = [f"{r.check_id}: {r.detail}" for r in results if not r.passed]

        if run_output.get("timed_out"):
            # Iron law: timed-out runs never count as clean pass, even if post-read matched
            return VerificationResult(
                passed=False,
                status=OutcomeStatus.TIMEOUT,
                matched_count=matched,
                total_checks=total,
                check_details=[r.to_dict() for r in results],
                failure_reasons=failure_reasons or ["timed_out"],
                normalized_extracted=extracted,
            )

        return VerificationResult(
            passed=all_passed,
            status=OutcomeStatus.PASS if all_passed else OutcomeStatus.AGENT_FAIL,
            matched_count=matched,
            total_checks=total,
            check_details=[r.to_dict() for r in results],
            failure_reasons=failure_reasons,
            normalized_extracted=extracted,
        )

    def _run_single_check(
        self,
        chk_id: str,
        chk: dict[str, Any],
        run_output: dict[str, Any],
    ) -> CheckItemResult:
        ctype = str(chk.get("type", "normalized_text")).lower()
        final_text = str(run_output.get("final_text") or "")

        if ctype in ("exact_text", "normalized_text"):
            expected = str(chk.get("expected", ""))
            case_sensitive = bool(chk.get("case_sensitive", False))
            actual_clean = strip_markdown_and_noise(final_text, casefold=not case_sensitive)
            exp_clean = strip_markdown_and_noise(expected, casefold=not case_sensitive)
            if not exp_clean:
                return CheckItemResult(
                    check_id=chk_id,
                    check_type=ctype,
                    passed=False,
                    detail="expected text is empty",
                    expected=exp_clean,
                    actual=actual_clean[:200],
                )
            if chk.get("contains", False):
                ok = exp_clean in actual_clean
            else:
                ok = _semantic_equal(actual_clean, exp_clean, case_sensitive=case_sensitive)
            return CheckItemResult(
                check_id=chk_id,
                check_type=ctype,
                passed=ok,
                detail="matched" if ok else f"expected '{exp_clean}', got '{actual_clean[:160]}'",
                expected=exp_clean,
                actual=actual_clean[:200],
            )

        if ctype == "shortcut":
            exp_norm = normalize_shortcut(chk.get("expected", ""))
            act_norm = normalize_shortcut(final_text)
            ok = bool(exp_norm) and act_norm == exp_norm
            return CheckItemResult(
                check_id=chk_id,
                check_type=ctype,
                passed=ok,
                detail="matched" if ok else f"expected shortcut '{exp_norm}', got '{act_norm}'",
                expected=exp_norm,
                actual=act_norm,
            )

        if ctype == "numeric":
            expected_num = normalize_number(chk.get("expected"))
            actual_num = normalize_number(final_text)
            abs_tol = float(chk.get("abs_tol", 1e-4))
            rel_tol = float(chk.get("rel_tol", 1e-4))
            ok = (
                expected_num is not None
                and actual_num is not None
                and math.isclose(actual_num, expected_num, rel_tol=rel_tol, abs_tol=abs_tol)
            )
            return CheckItemResult(
                check_id=chk_id,
                check_type=ctype,
                passed=ok,
                detail="matched" if ok else f"expected numeric {expected_num}, got {actual_num}",
                expected=expected_num,
                actual=actual_num,
            )

        if ctype == "date":
            expected_date = normalize_date(str(chk.get("expected", "")))
            actual_date = normalize_date(final_text)
            ok = expected_date is not None and actual_date == expected_date
            return CheckItemResult(
                check_id=chk_id,
                check_type=ctype,
                passed=ok,
                detail="matched" if ok else f"expected date {expected_date}, got {actual_date}",
                expected=expected_date,
                actual=actual_date,
            )

        if ctype == "json_match":
            expected = chk.get("expected")
            parsed = extract_json_from_text(final_text, max_bytes=self.max_final_text_bytes)
            if parsed is None:
                return CheckItemResult(
                    check_id=chk_id,
                    check_type=ctype,
                    passed=False,
                    detail="failed to parse valid JSON from final_text",
                    expected=expected,
                    actual=None,
                )
            subset = bool(chk.get("subset", False))
            ignore_order = bool(chk.get("ignore_list_order", False))
            if subset and isinstance(expected, dict) and isinstance(parsed, dict):
                ok = all(
                    k in parsed
                    and _semantic_equal(parsed[k], v, ignore_list_order=ignore_order)
                    for k, v in expected.items()
                )
            else:
                ok = _semantic_equal(parsed, expected, ignore_list_order=ignore_order)
            return CheckItemResult(
                check_id=chk_id,
                check_type=ctype,
                passed=ok,
                detail="matched" if ok else "JSON payload mismatch",
                expected=expected,
                actual=parsed,
            )

        if ctype == "set_match":
            # Iron law #4: ALL required targets must be present (no loose >= 2 threshold)
            expected_items = [x for x in list(chk.get("expected", [])) if str(x).strip()]
            if not expected_items:
                return CheckItemResult(
                    check_id=chk_id,
                    check_type=ctype,
                    passed=False,
                    detail="expected item set is empty (refusing silent empty-set pass)",
                    expected=[],
                    actual=[],
                )
            allow_extra = bool(chk.get("allow_extra", False))
            actual_items = run_output.get("extracted_items")
            if actual_items is None:
                parsed = extract_json_from_text(final_text, max_bytes=self.max_final_text_bytes)
                if isinstance(parsed, list):
                    actual_items = parsed
                elif isinstance(parsed, dict) and isinstance(chk.get("field"), str):
                    actual_items = parsed.get(chk["field"], [])
                else:
                    # Parse line-separated items from text
                    raw_lines = [
                        strip_markdown_and_noise(re.sub(r"^[\-\*\d\.\)\s]+", "", line), casefold=True)
                        for line in final_text.splitlines()
                        if line.strip()
                    ]
                    actual_items = [x for x in raw_lines if x]

            if not isinstance(actual_items, list):
                actual_items = []

            norm_exp = [strip_markdown_and_noise(str(x), casefold=True) for x in expected_items]
            norm_act = [strip_markdown_and_noise(str(x), casefold=True) for x in actual_items]
            # Filter out blanks created by punctuation-only items
            exp_set = {x for x in norm_exp if x}
            act_set = {x for x in norm_act if x}
            if not exp_set:
                return CheckItemResult(
                    check_id=chk_id,
                    check_type=ctype,
                    passed=False,
                    detail="normalized expected item set is empty",
                    expected=[],
                    actual=sorted(act_set),
                )
            missing = sorted(exp_set - act_set)
            extra = sorted(act_set - exp_set)
            ok = (len(missing) == 0) and (allow_extra or len(extra) == 0)
            detail = "matched" if ok else f"missing={missing}, extra={extra}"
            return CheckItemResult(
                check_id=chk_id,
                check_type=ctype,
                passed=ok,
                detail=detail,
                expected=sorted(exp_set),
                actual=sorted(act_set),
            )

        if ctype == "backend_diff":
            # Iron law #3 & #5: verify net delta from initial_state to final_state + HTTP 2xx/3xx
            http_status = run_output.get("final_http_status")
            if http_status is not None and int(http_status) >= 400:
                return CheckItemResult(
                    check_id=chk_id,
                    check_type=ctype,
                    passed=False,
                    detail=f"backend write returned error HTTP {http_status}",
                    expected="HTTP 2xx/3xx",
                    actual=http_status,
                )

            key_path = chk.get("key_path")
            initial_val = _extract_state_items(run_output.get("initial_state") or {}, key_path)
            final_val = _extract_state_items(run_output.get("final_state") or {}, key_path)
            delta = _compute_baseline_delta(initial_val, final_val)

            expected_delta = chk.get("expected_delta")
            min_new_items = chk.get("min_new_items")

            if delta is None or (isinstance(delta, (list, dict)) and len(delta) == 0):
                return CheckItemResult(
                    check_id=chk_id,
                    check_type=ctype,
                    passed=False,
                    detail="no net state change vs initial baseline (pre-existing state rejected)",
                    expected=expected_delta if expected_delta is not None else f">= {min_new_items or 1} new items",
                    actual=delta,
                )

            if expected_delta is not None:
                if isinstance(expected_delta, dict) and isinstance(delta, list):
                    # Check that at least one newly added dict matches expected_delta subset
                    ok = any(
                        isinstance(item, dict)
                        and all(
                            k in item and _semantic_equal(item[k], v)
                            for k, v in expected_delta.items()
                        )
                        for item in delta
                    )
                elif isinstance(expected_delta, dict) and isinstance(delta, dict):
                    ok = all(
                        k in delta and _semantic_equal(delta[k], v)
                        for k, v in expected_delta.items()
                    )
                else:
                    ok = _semantic_equal(delta, expected_delta, ignore_list_order=True)
                return CheckItemResult(
                    check_id=chk_id,
                    check_type=ctype,
                    passed=ok,
                    detail="baseline diff matched" if ok else f"delta mismatch: {delta}",
                    expected=expected_delta,
                    actual=delta,
                )

            count = len(delta) if isinstance(delta, (list, dict)) else 1
            req_min = int(min_new_items or 1)
            ok = count >= req_min
            return CheckItemResult(
                check_id=chk_id,
                check_type=ctype,
                passed=ok,
                detail=f"net delta count={count}" if ok else f"expected >= {req_min} net changes, got {count}",
                expected=req_min,
                actual=count,
            )

        if ctype == "dom_scoped":
            # Iron law #5: reject closed/error page and check scoped container only
            active_tabs = run_output.get("active_tabs") or []
            if not active_tabs and run_output.get("page_closed"):
                return CheckItemResult(
                    check_id=chk_id,
                    check_type=ctype,
                    passed=False,
                    detail="final page closed; refusing historical match",
                    expected=chk.get("expected_text"),
                    actual=None,
                )
            http_status = run_output.get("final_http_status")
            if http_status is not None and int(http_status) >= 400:
                return CheckItemResult(
                    check_id=chk_id,
                    check_type=ctype,
                    passed=False,
                    detail=f"final page HTTP status {http_status} >= 400",
                    expected="< 400",
                    actual=http_status,
                )
            container = str(chk.get("container", "main"))
            scoped_dom = run_output.get("scoped_dom") or {}
            container_text = scoped_dom.get(container)
            if container_text is None:
                return CheckItemResult(
                    check_id=chk_id,
                    check_type=ctype,
                    passed=False,
                    detail=f"scoped DOM container '{container}' missing",
                    expected=chk.get("expected_text"),
                    actual=None,
                )
            expected_text = strip_markdown_and_noise(str(chk.get("expected_text", "")), casefold=True)
            actual_text = strip_markdown_and_noise(str(container_text), casefold=True)
            ok = bool(expected_text) and expected_text in actual_text
            return CheckItemResult(
                check_id=chk_id,
                check_type=ctype,
                passed=ok,
                detail="scoped DOM matched" if ok else f"'{expected_text}' not found in '{container}'",
                expected=expected_text,
                actual=actual_text[:200],
            )

        if ctype == "url_match":
            # Iron law #3: only inspect live final active_tabs, never historical GET logs
            active_tabs = run_output.get("active_tabs") or []
            active_urls = [_normalize_url(str(t.get("url", ""))) for t in active_tabs if isinstance(t, dict)]
            if not active_urls and run_output.get("final_url") and not run_output.get("page_closed"):
                active_urls = [_normalize_url(str(run_output["final_url"]))]
            expected_pattern = str(chk.get("expected_url") or chk.get("expected_regex") or "")
            is_regex = "expected_regex" in chk
            if not active_urls:
                return CheckItemResult(
                    check_id=chk_id,
                    check_type=ctype,
                    passed=False,
                    detail="no active final tab URL available",
                    expected=expected_pattern,
                    actual=[],
                )
            if is_regex:
                ok = any(re.search(expected_pattern, u) is not None for u in active_urls)
            else:
                norm_exp = _normalize_url(expected_pattern)
                ok = any(u == norm_exp or u.endswith(norm_exp) for u in active_urls)
            return CheckItemResult(
                check_id=chk_id,
                check_type=ctype,
                passed=ok,
                detail="active URL matched" if ok else f"active URLs {active_urls} did not match {expected_pattern}",
                expected=expected_pattern,
                actual=active_urls,
            )

        if ctype == "file_hash":
            expected_sha = str(chk.get("expected_sha256", "")).lower().strip()
            actual_sha = run_output.get("downloaded_file_sha256")
            if not actual_sha and run_output.get("downloaded_file_path"):
                p = Path(str(run_output["downloaded_file_path"]))
                if p.is_file():
                    actual_sha = hashlib.sha256(p.read_bytes()).hexdigest()
            actual_norm = str(actual_sha or "").lower().strip()
            ok = bool(expected_sha) and actual_norm == expected_sha
            return CheckItemResult(
                check_id=chk_id,
                check_type=ctype,
                passed=ok,
                detail="file SHA-256 matched" if ok else f"expected sha256={expected_sha}, got {actual_norm}",
                expected=expected_sha,
                actual=actual_norm,
            )

        return CheckItemResult(
            check_id=chk_id,
            check_type=ctype,
            passed=False,
            detail=f"unsupported check type: {ctype}",
        )

    def grade_task(
        self,
        task_spec: dict[str, Any],
        *,
        final_text: str = "",
        state_snapshot: dict[str, Any] | None = None,
        trace_events: list[dict[str, Any]] | None = None,
        workdir: Path | None = None,
        download_dir: Path | None = None,
        extra_artifacts: dict[str, Any] | None = None,
    ) -> VerificationResult:
        """Delegate full task grading to the single authoritative :func:`cra_bench.scoring.grader.grade_task`."""
        from cra_bench.scoring.grader import grade_task as _grade_task

        return _grade_task(
            task_spec,
            final_text=final_text,
            state_snapshot=state_snapshot,
            trace_events=trace_events,
            workdir=workdir,
            download_dir=download_dir,
            extra_artifacts=extra_artifacts,
        )
