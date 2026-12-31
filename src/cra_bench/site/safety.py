"""Fail-closed sanitization and staged site inventory checks."""

from __future__ import annotations

import re
from dataclasses import replace
from importlib import resources
from pathlib import Path

from cra_bench.scoring.archive import SanitizeGateError, run_sanitize_check
from cra_bench.scoring.sanitizer import RuntimeSanitizer

from .catalog import resource_file

_INLINE_CREDENTIAL = re.compile(
    r"\b(?:Proxy-Authorization|Authorization|Set-Cookie|Cookie|X-Api-Key)[\"']?\s*:"
    r"\s*[^\r\n]*(?:(?:\r\n|\r|\n)[ \t]+[^\r\n]*)*"
    r"|\bBasic\s+[A-Za-z0-9+/=]{8,}",
    re.IGNORECASE,
)


def scrub_inline_credentials(text: str) -> str:
    return _INLINE_CREDENTIAL.sub("<REDACTED_CREDENTIAL>", text)


def scrub_site_strings(value):
    if isinstance(value, (str, Path)):
        return scrub_inline_credentials(str(value))
    if isinstance(value, dict):
        return {scrub_inline_credentials(str(key)): scrub_site_strings(item) for key, item in value.items()}
    if isinstance(value, list):
        return [scrub_site_strings(item) for item in value]
    if isinstance(value, tuple):
        return tuple(scrub_site_strings(item) for item in value)
    return value


def sanitize_site_obj(value, sanitizer):
    return scrub_site_strings(sanitizer.sanitize_obj(scrub_site_strings(value)))


def sanitize_site_text(text, sanitizer):
    return scrub_inline_credentials(sanitizer.sanitize_text(scrub_inline_credentials(text)))


def make_sanitizer(config, repo_root: Path, run_dirs: list[Path], extra_deny_file: Path | None):
    terms = []
    if extra_deny_file is not None:
        terms = [line for raw in extra_deny_file.read_text(encoding="utf-8").splitlines()
                 if (line := raw.strip()) and not line.startswith("#")]
    sanitizer = RuntimeSanitizer.from_config(config, repo_root=repo_root, extra_deny_terms=terms, probe_runtime_os=True)
    return replace(sanitizer, run_dirs=run_dirs)


def _verify_inventory(stage: Path, expected: set[str]):
    dirs = {parent.as_posix() for filename in expected for parent in Path(filename).parents if parent != Path(".")}
    found = set()
    for path in stage.rglob("*"):
        relative = path.relative_to(stage).as_posix()
        if path.is_symlink():
            raise SanitizeGateError("Symlinks are not allowed in staged site output")
        if path.is_dir() and relative in dirs:
            continue
        if not path.is_file() or relative not in expected:
            raise SanitizeGateError("Unexpected path in staged site output")
        found.add(relative)
    if found != expected:
        raise SanitizeGateError("Staged site output is missing expected files")


def check_stage(stage: Path, expected: set[str], repo_root: Path, extra_deny_file: Path | None):
    _verify_inventory(stage, expected)
    checker = resource_file("check-sanitize.py", repo_root / "scripts/check-sanitize.py")
    with resources.as_file(checker) as checker_path:
        rc, report, _ = run_sanitize_check(stage, repo_root=repo_root, extra_deny_file=extra_deny_file, checker_path=checker_path)
    counters = ("finding_count", "skipped_files", "error_files", "binary_assets_ignored")
    if (rc != 0 or report.get("findings") != []
            or any(type(report.get(key)) is not int or report[key] != 0 for key in counters)
            or type(report.get("scanned_files")) is not int or report["scanned_files"] != len(expected)):
        status = ", ".join(f"{key}={report.get(key)!r}" for key in (*counters, "scanned_files"))
        raise SanitizeGateError(f"Site sanitize gate failed: exit_code={rc}, expected_files={len(expected)}, {status}")
    _verify_inventory(stage, expected)
    return report
