#!/usr/bin/env python3
"""Scan workspace files, reports, and git history for accidental secret or PII leaks.

Design principle: never hardcode personal usernames, internal hostnames, or
private tool names inside this public script. Rely on:
  1. Structural pattern matching (paths, keys, tokens, emails, private IPs).
  2. Runtime environment probing (current OS user, home directory name, host).
  3. Optional external deny-list injection (--extra-deny-file or
     BENCH_SANITIZE_EXTRA_DENY env var).

Exit codes:
  0 - Clean (zero findings)
  1 - One or more findings detected (masked output printed)
  2 - Usage or fatal runtime error
"""

from __future__ import annotations

import argparse
import codecs
import getpass
import gzip
import json
import os
import re
import socket
import subprocess
import sys
import zlib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Sequence

# Directories skipped by default because they hold VCS metadata, dependencies,
# or transient interpreter caches. Note: `runs/` is intentionally NOT skipped so
# generated Markdown/HTML/JSON reports are scanned too.
DEFAULT_SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
    }
)

# Generic account/host tokens that commonly appear in CI containers or docs and
# would create noise if added from runtime probing.
GENERIC_RUNTIME_TOKENS: frozenset[str] = frozenset(
    {
        "root",
        "admin",
        "user",
        "users",
        "runner",
        "ubuntu",
        "debian",
        "alpine",
        "nobody",
        "localhost",
        "home",
        "mac",
        "host",
        "dev",
        "test",
        "builder",
        "docker",
    }
)

ALLOWED_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {
        "example.com",
        "example.org",
        "example.net",
        "example.invalid",
        "users.noreply.github.com",
        "localhost",
        "local.invalid",
        "test.invalid",
        "cra-bench.invalid",
    }
)

# File extensions occasionally appearing after `@` (e.g., `icon@2x.png`).
NON_EMAIL_SUFFIXES: frozenset[str] = frozenset(
    {
        "png",
        "jpg",
        "jpeg",
        "webp",
        "gif",
        "svg",
        "ico",
        "bmp",
        "json",
        "jsonl",
        "yaml",
        "yml",
        "toml",
        "md",
        "txt",
        "py",
        "ts",
        "js",
        "mjs",
        "cjs",
        "sh",
        "css",
        "html",
    }
)

PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "your_",
    "your-",
    "example",
    "placeholder",
    "replace_me",
    "replace-me",
    "changeme",
    "change_me",
    "dummy",
    "fake_",
    "redacted",
    "xxxxxxxx",
    "00000000",
    "11111111",
    "<",
    ">",
    "{",
    "}",
)

# Binary extensions skipped quickly without reading full content.
# Note: `.gz` is intentionally NOT skipped here because archived `.jsonl.gz` and
# `.json.gz` traces are decompressed and scanned transparently (`.tar.gz` is skipped).
BINARY_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".gif",
        ".ico",
        ".pdf",
        ".zip",
        ".tar",
        ".tgz",
        ".xz",
        ".7z",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".mp4",
        ".mov",
        ".webm",
        ".mp3",
        ".wav",
        ".pyc",
        ".pyo",
        ".so",
        ".dylib",
        ".dll",
        ".exe",
        ".sqlite",
        ".sqlite3",
        ".db",
        ".wasm",
    }
)

STREAM_CHUNK_BYTES = 256 * 1024  # 256 KiB bounded streaming read buffer
MAX_LINE_WINDOW_CHARS = 256 * 1024  # Slide window over ultra-long single lines
LINE_WINDOW_OVERLAP_CHARS = 4096  # Overlap to catch matches straddling window boundaries


@dataclass
class WorkspaceScanSummary:
    findings: list[Finding]
    scanned_files: int
    skipped_files: int
    error_files: int
    binary_assets_ignored: int = 0


@dataclass(frozen=True)
class PatternRule:
    name: str
    pattern: re.Pattern[str]
    mask_style: str = "redact"  # redact | path | email | key
    sensitive: bool = True


@dataclass(frozen=True)
class Finding:
    source: str  # "workspace" | "git-diff" | "git-meta"
    location: str  # relative file path or commit sha
    line: int  # 1-indexed line number, 0 for metadata
    rule: str
    masked: str


def _is_placeholder(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in PLACEHOLDER_MARKERS)


def build_structural_rules() -> list[PatternRule]:
    """Compile structural regex rules without self-matching literal syntax."""
    return [
        PatternRule(
            name="unix_user_home_path",
            pattern=re.compile(r"/(?:Users|home)/[A-Za-z0-9._-]+"),
            mask_style="path",
        ),
        PatternRule(
            name="windows_user_home_path",
            pattern=re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+"),
            mask_style="path",
        ),
        PatternRule(
            name="windows_user_home_fwd_path",
            pattern=re.compile(r"[A-Za-z]:/Users/[A-Za-z0-9._-]+"),
            mask_style="path",
        ),
        PatternRule(
            name="personal_agent_dir_path",
            pattern=re.compile(
                r"(?:~/\.agents/skills|~/\.gemini/|~/\.pi/|~/\.claude/"
                r"|/\.agents/skills|/\.gemini/|/\.pi/agent|/\.claude/)"
            ),
            mask_style="redact",
        ),
        PatternRule(
            name="openai_like_api_key",
            pattern=re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{16,}"),
            mask_style="key",
        ),
        PatternRule(
            name="github_token",
            pattern=re.compile(
                r"(?<![A-Za-z0-9])(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{22,})"
            ),
            mask_style="key",
        ),
        PatternRule(
            name="aws_access_key",
            pattern=re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])"),
            mask_style="key",
        ),
        PatternRule(
            name="google_api_key",
            pattern=re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}"),
            mask_style="key",
        ),
        PatternRule(
            name="slack_token",
            pattern=re.compile(r"(?<![A-Za-z0-9])xox[baprs]-[0-9A-Za-z-]{10,}"),
            mask_style="key",
        ),
        PatternRule(
            name="private_key_header",
            pattern=re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
            mask_style="redact",
        ),
        PatternRule(
            name="bearer_literal_token",
            pattern=re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]{24,}"),
            mask_style="key",
        ),
        PatternRule(
            name="env_secret_assignment",
            pattern=re.compile(
                r"\b(?:OPENAI_API_KEY|ANTHROPIC_API_KEY|DEEPSEEK_API_KEY|OPENROUTER_API_KEY"
                r"|GEMINI_API_KEY|GOOGLE_API_KEY|AZURE_OPENAI_API_KEY|GITHUB_TOKEN|GH_TOKEN"
                r"|AWS_SECRET_ACCESS_KEY|BENCH_API_KEY|JUDGE_API_KEY|API_KEY|SECRET_KEY"
                r"|ACCESS_TOKEN)\s*[:=]\s*['\"]?([A-Za-z0-9_./+=-]{20,})['\"]?"
            ),
            mask_style="key",
        ),
        PatternRule(
            name="non_example_email",
            pattern=re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})"),
            mask_style="email",
        ),
        PatternRule(
            name="private_ipv4_address",
            pattern=re.compile(
                r"(?<![0-9.])(?:10(?:\.\d{1,3}){3}"
                r"|172\.(?:1[6-9]|2\d|3[0-1])(?:\.\d{1,3}){2}"
                r"|192\.168(?:\.\d{1,3}){2})(?![0-9.])"
            ),
            mask_style="redact",
        ),
        PatternRule(
            name="internal_private_domain",
            pattern=re.compile(
                r"(?:https?://[A-Za-z0-9.-]+\.(?:local|internal|corp|intra|lan|home\.arpa)\b"
                r"|\b[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.(?:internal|corp|intra|lan|home\.arpa)\b)",
                re.IGNORECASE,
            ),
            mask_style="redact",
        ),
    ]


def build_runtime_rules() -> list[PatternRule]:
    """Build dynamic deny rules from current OS user, home name, and hostname."""
    candidates: list[tuple[str, str]] = []
    try:
        candidates.append(("runtime_username", getpass.getuser()))
    except Exception:
        pass

    for env_key in ("USER", "LOGNAME"):
        val = os.environ.get(env_key, "")
        if val:
            candidates.append(("runtime_username", val))

    try:
        home_name = Path.home().name
        if home_name:
            candidates.append(("runtime_home_name", home_name))
    except Exception:
        pass

    try:
        hostname = socket.gethostname()
        if hostname:
            candidates.append(("runtime_hostname", hostname))
            short = hostname.split(".")[0]
            if short and short != hostname:
                candidates.append(("runtime_hostname", short))
    except Exception:
        pass

    seen: set[str] = set()
    rules: list[PatternRule] = []
    for rule_name, raw in candidates:
        term = raw.strip()
        lowered = term.lower()
        if len(term) < 3 or lowered in GENERIC_RUNTIME_TOKENS or lowered in seen:
            continue
        seen.add(lowered)
        rules.append(
            PatternRule(
                name=rule_name,
                pattern=re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", re.IGNORECASE),
                mask_style="redact",
            )
        )
    return rules


def _compile_extra_term(term: str, rule_name: str) -> PatternRule:
    if term.startswith("re:"):
        raw_re = term[3:]
        if not raw_re:
            raise ValueError(f"Empty regex in {rule_name}")
        return PatternRule(
            name=rule_name,
            pattern=re.compile(raw_re, re.IGNORECASE),
            mask_style="redact",
        )
    return PatternRule(
        name=rule_name,
        pattern=re.compile(re.escape(term), re.IGNORECASE),
        mask_style="redact",
    )


def build_extra_rules(extra_deny_file: Path | None, env_var_value: str | None) -> list[PatternRule]:
    """Load optional private deny terms from file and BENCH_SANITIZE_EXTRA_DENY."""
    rules: list[PatternRule] = []
    if extra_deny_file is not None:
        if not extra_deny_file.is_file():
            raise FileNotFoundError(f"Extra deny file not found: {extra_deny_file}")
        for raw_line in extra_deny_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            rules.append(_compile_extra_term(line, "extra_deny_file"))

    if env_var_value:
        for item in env_var_value.split(","):
            term = item.strip()
            if not term:
                continue
            rules.append(_compile_extra_term(term, "extra_deny_env"))
    return rules


def mask_match(match_text: str, style: str) -> str:
    """Return a redacted representation that never prints secrets verbatim."""
    length = len(match_text)
    if style == "path":
        if match_text.startswith("/Users/"):
            return "/Users/***REDACTED***"
        if match_text.startswith("/home/"):
            return "/home/***REDACTED***"
        if "\\Users\\" in match_text:
            return f"{match_text[:2]}\\Users\\***REDACTED***"
        if "/Users/" in match_text:
            return f"{match_text[:2]}/Users/***REDACTED***"
        return f"***REDACTED(len={length})***"
    if style == "email":
        return "***REDACTED@***"
    if style == "key":
        if match_text.startswith("sk-"):
            return f"sk-***REDACTED(len={length})***"
        if match_text.startswith("Bearer"):
            return f"Bearer ***REDACTED(len={length})***"
        return f"***REDACTED_SECRET(len={length})***"
    return f"***REDACTED(len={length})***"


def _should_skip_match(rule: PatternRule, match: re.Match[str], line: str) -> bool:
    text = match.group(0)
    if rule.name == "non_example_email":
        domain = match.group(1).lower()
        if domain in ALLOWED_EMAIL_DOMAINS:
            return True
        if domain.endswith(".users.noreply.github.com"):
            return True
        tld = domain.rsplit(".", 1)[-1]
        if tld in NON_EMAIL_SUFFIXES:
            return True
        return False

    if rule.name == "bearer_literal_token":
        token_part = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else text
        return _is_placeholder(token_part)

    if rule.name == "env_secret_assignment":
        val = match.group(1)
        if _is_placeholder(val):
            return True
        # Ignore all-lowercase simple word paths/identifiers unless hex/mixed
        if val.islower() and val.isalpha():
            return True
        return False

    if rule.name == "internal_private_domain":
        lowered = text.lower()
        if lowered == "host.docker.internal" or lowered.endswith("://host.docker.internal"):
            return True
        # Allow localhost with explicit scheme edge cases
        if lowered.startswith(("http://localhost", "https://localhost")):
            return True
        return False

    return False


def scan_text_line(
    line: str,
    rules: Sequence[PatternRule],
    *,
    source: str,
    location: str,
    line_no: int,
) -> list[Finding]:
    """Check one line against all rules and return masked findings."""
    findings: list[Finding] = []
    for rule in rules:
        for match in rule.pattern.finditer(line):
            if _should_skip_match(rule, match, line):
                continue
            findings.append(
                Finding(
                    source=source,
                    location=location,
                    line=line_no,
                    rule=rule.name,
                    masked=mask_match(match.group(0), rule.mask_style),
                )
            )
    return findings


def is_known_binary_asset(path: Path) -> bool:
    """Return True only for well-known non-text binary asset extensions (never .jsonl.gz / .json.gz)."""
    name_l = path.name.lower()
    if name_l.endswith(".tar.gz"):
        return True
    return path.suffix.lower() in BINARY_EXTENSIONS


def is_probably_binary(path: Path) -> bool:
    """Backwards-compatible helper checking known binary asset extensions."""
    return is_known_binary_asset(path)


def _scan_line_bounded(
    line: str,
    rules: Sequence[PatternRule],
    *,
    source: str,
    location: str,
    line_no: int,
    seen_match_keys: set[tuple[int, str, int]] | None = None,
    base_offset: int = 0,
) -> list[Finding]:
    """Scan a line (or window of an ultra-long line) without duplicating overlap hits."""
    if len(line) <= MAX_LINE_WINDOW_CHARS and seen_match_keys is None:
        return scan_text_line(line, rules, source=source, location=location, line_no=line_no)

    findings: list[Finding] = []
    seen = seen_match_keys if seen_match_keys is not None else set()
    pos = 0
    step = max(1, MAX_LINE_WINDOW_CHARS - LINE_WINDOW_OVERLAP_CHARS)
    n = len(line)
    while pos < n:
        end = min(n, pos + MAX_LINE_WINDOW_CHARS)
        chunk = line[pos:end]
        for rule in rules:
            for match in rule.pattern.finditer(chunk):
                if _should_skip_match(rule, match, chunk):
                    continue
                abs_start = base_offset + pos + match.start()
                key = (line_no, rule.name, abs_start)
                if key in seen:
                    continue
                seen.add(key)
                findings.append(
                    Finding(
                        source=source,
                        location=location,
                        line=line_no,
                        rule=rule.name,
                        masked=mask_match(match.group(0), rule.mask_style),
                    )
                )
        if end >= n:
            break
        pos += step
    return findings


def _scan_file_streaming(
    path: Path,
    rel: str,
    rules: Sequence[PatternRule],
) -> tuple[list[Finding], bool, bool, bool]:
    """Stream-scan a plain or .gz file in bounded memory with zero silent skips.

    Returns ``(findings, scanned, skipped, had_error)``.
    Any corrupt ``.gz``, unreadable file, or NUL byte in a text/archive file produces
    an explicit FAIL finding and marks ``had_error=True``.
    """
    is_gz = path.suffix.lower() == ".gz"
    findings: list[Finding] = []
    had_error = False
    nul_reported = False
    line_no = 1

    try:
        fh_ctx = gzip.open(path, "rb") if is_gz else path.open("rb")
    except (gzip.BadGzipFile, zlib.error, EOFError, OSError) as exc:
        rule_name = "corrupt_gzip_file" if is_gz else "unreadable_file"
        findings.append(
            Finding(
                source="workspace",
                location=rel,
                line=0,
                rule=rule_name,
                masked=f"***{type(exc).__name__}***",
            )
        )
        return findings, False, False, True

    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    buf = ""
    line_offset = 0
    line_seen: set[tuple[int, str, int]] = set()

    try:
        with fh_ctx as stream:
            while True:
                try:
                    raw_chunk = stream.read(STREAM_CHUNK_BYTES)
                except (gzip.BadGzipFile, zlib.error, EOFError, OSError) as exc:
                    rule_name = "corrupt_gzip_file" if is_gz else "unreadable_file"
                    findings.append(
                        Finding(
                            source="workspace",
                            location=rel,
                            line=line_no,
                            rule=rule_name,
                            masked=f"***{type(exc).__name__}***",
                        )
                    )
                    had_error = True
                    break

                if not raw_chunk:
                    break

                if b"\x00" in raw_chunk:
                    if not nul_reported:
                        findings.append(
                            Finding(
                                source="workspace",
                                location=rel,
                                line=line_no,
                                rule="nul_byte_in_file",
                                masked="***NUL_BYTE_DETECTED***",
                            )
                        )
                        nul_reported = True
                        had_error = True
                    raw_chunk = raw_chunk.replace(b"\x00", b" ")

                text_chunk = decoder.decode(raw_chunk, final=False)
                buf += text_chunk

                while "\n" in buf:
                    nl_idx = buf.index("\n")
                    line = buf[:nl_idx].rstrip("\r")
                    buf = buf[nl_idx + 1 :]
                    if line:
                        findings.extend(
                            _scan_line_bounded(
                                line,
                                rules,
                                source="workspace",
                                location=rel,
                                line_no=line_no,
                                seen_match_keys=line_seen if line_offset > 0 else None,
                                base_offset=line_offset,
                            )
                        )
                    line_no += 1
                    line_offset = 0
                    line_seen.clear()

                # Bound RAM on huge single-line files (e.g., minified JSON without newlines)
                if len(buf) > MAX_LINE_WINDOW_CHARS:
                    flush_len = len(buf) - LINE_WINDOW_OVERLAP_CHARS
                    window_slice = buf[: len(buf)]
                    findings.extend(
                        _scan_line_bounded(
                            window_slice,
                            rules,
                            source="workspace",
                            location=rel,
                            line_no=line_no,
                            seen_match_keys=line_seen,
                            base_offset=line_offset,
                        )
                    )
                    buf = buf[flush_len:]
                    line_offset += flush_len

            tail = decoder.decode(b"", final=True)
            if tail:
                buf += tail
            if buf:
                line = buf.rstrip("\r")
                if line:
                    findings.extend(
                        _scan_line_bounded(
                            line,
                            rules,
                            source="workspace",
                            location=rel,
                            line_no=line_no,
                            seen_match_keys=line_seen if line_offset > 0 else None,
                            base_offset=line_offset,
                        )
                    )
    except (gzip.BadGzipFile, zlib.error, EOFError, OSError) as exc:
        rule_name = "corrupt_gzip_file" if is_gz else "unreadable_file"
        findings.append(
            Finding(
                source="workspace",
                location=rel,
                line=line_no,
                rule=rule_name,
                masked=f"***{type(exc).__name__}***",
            )
        )
        had_error = True

    return findings, not had_error, False, had_error


def iter_workspace_files(root: Path, skip_dirs: frozenset[str]) -> Iterable[Path]:
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip_dirs)
        base = Path(dirpath)
        for name in sorted(filenames):
            path = base / name
            if path.is_symlink():
                continue
            yield path


def scan_workspace_detailed(
    root: Path,
    rules: Sequence[PatternRule],
    skip_dirs: frozenset[str] = DEFAULT_SKIP_DIRS,
) -> WorkspaceScanSummary:
    """Stream-scan a single file or all files under root with explicit skip/error accounting."""
    findings: list[Finding] = []
    scanned_files = 0
    skipped_files = 0
    error_files = 0
    binary_assets_ignored = 0

    if root.is_file():
        paths: Iterable[Path] = (root,)
        rel_base = root.parent
    else:
        paths = iter_workspace_files(root, skip_dirs)
        rel_base = root

    for path in paths:
        if is_known_binary_asset(path):
            binary_assets_ignored += 1
            continue
        rel = path.relative_to(rel_base).as_posix()
        f_findings, was_scanned, was_skipped, had_error = _scan_file_streaming(path, rel, rules)
        findings.extend(f_findings)
        if was_scanned:
            scanned_files += 1
        if was_skipped:
            skipped_files += 1
        if had_error:
            error_files += 1

    return WorkspaceScanSummary(
        findings=findings,
        scanned_files=scanned_files,
        skipped_files=skipped_files,
        error_files=error_files,
        binary_assets_ignored=binary_assets_ignored,
    )


def scan_workspace(
    root: Path,
    rules: Sequence[PatternRule],
    skip_dirs: frozenset[str] = DEFAULT_SKIP_DIRS,
) -> tuple[list[Finding], int]:
    """Scan a single file or all text/archive files under root (including .gz)."""
    summary = scan_workspace_detailed(root, rules, skip_dirs=skip_dirs)
    return summary.findings, summary.scanned_files


def _is_git_repo(root: Path) -> bool:
    res = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--is-inside-work-tree"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        check=False,
    )
    return res.returncode == 0 and res.stdout.strip() == "true"


def scan_git_history(root: Path, rules: Sequence[PatternRule]) -> tuple[list[Finding], int]:
    """Scan all reachable git commits (author/committer metadata and full patches)."""
    if not _is_git_repo(root):
        raise RuntimeError(f"Not a git repository: {root}")

    findings: list[Finding] = []
    commit_count = 0

    meta_proc = subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "log",
            "--all",
            "--format=%H%x1f%an%x1f%ae%x1f%cn%x1f%ce",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        check=False,
    )
    if meta_proc.returncode != 0:
        raise RuntimeError(f"git log metadata scan failed: {meta_proc.stderr.strip()}")

    for raw in meta_proc.stdout.splitlines():
        if not raw.strip():
            continue
        parts = raw.split("\x1f")
        if len(parts) != 5:
            continue
        sha, an, ae, cn, ce = parts
        commit_count += 1
        short_sha = sha[:12]
        for label, value in (
            ("author_name", an),
            ("author_email", ae),
            ("committer_name", cn),
            ("committer_email", ce),
        ):
            findings.extend(
                scan_text_line(
                    value,
                    rules,
                    source="git-meta",
                    location=f"{short_sha}:{label}",
                    line_no=0,
                )
            )

    # Stream patches line-by-line so large repositories stay bounded in memory.
    marker_prefix = "@@@CB_COMMIT:"
    patch_proc = subprocess.Popen(
        [
            "git",
            "-C",
            str(root),
            "log",
            "--all",
            "-p",
            "--no-color",
            "-U0",
            f"--format={marker_prefix}%H",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
    )
    assert patch_proc.stdout is not None
    current_commit = "unknown"
    current_file = "<commit>"
    patch_line = 0
    for line in patch_proc.stdout:
        line = line.rstrip("\r\n")
        if line.startswith(marker_prefix):
            current_commit = line[len(marker_prefix) :][:12]
            current_file = "<commit>"
            patch_line = 0
            continue
        if line.startswith("diff --git "):
            current_file = line.split(" b/", 1)[-1] if " b/" in line else line
            patch_line = 0
            findings.extend(
                scan_text_line(
                    current_file,
                    rules,
                    source="git-diff",
                    location=f"{current_commit}:{current_file}",
                    line_no=0,
                )
            )
            continue
        if line.startswith("@@ "):
            m = re.search(r"\+(\d+)", line)
            patch_line = int(m.group(1)) - 1 if m else 0
            continue
        if line.startswith(("+++ ", "--- ", "index ", "new file ", "deleted file ", "old mode ", "new mode ")):
            continue
        if line.startswith("+"):
            patch_line += 1
            findings.extend(
                scan_text_line(
                    line[1:],
                    rules,
                    source="git-diff",
                    location=f"{current_commit}:{current_file}",
                    line_no=patch_line,
                )
            )
        elif line.startswith("-"):
            findings.extend(
                scan_text_line(
                    line[1:],
                    rules,
                    source="git-diff",
                    location=f"{current_commit}:{current_file}",
                    line_no=max(patch_line, 0),
                )
            )
        elif line.startswith("commit ") or line.startswith("Author:") or line.startswith("Date:"):
            continue
        else:
            # Commit message lines fall here
            if line:
                findings.extend(
                    scan_text_line(
                        line,
                        rules,
                        source="git-diff",
                        location=f"{current_commit}:<message>",
                        line_no=0,
                    )
                )

    stderr_out = patch_proc.stderr.read() if patch_proc.stderr else ""
    rc = patch_proc.wait()
    if rc != 0:
        raise RuntimeError(f"git log patch scan failed: {stderr_out.strip()}")

    return findings, commit_count


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Check workspace files, generated reports, and git history for sensitive leaks."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("."),
        help="Target directory to scan (default: current directory).",
    )
    parser.add_argument(
        "--check-git-history",
        action="store_true",
        help="Also scan git commit metadata (author/committer) and full commit diffs.",
    )
    parser.add_argument(
        "--extra-deny-file",
        type=Path,
        default=None,
        help="Optional gitignored text file containing extra private deny terms (one per line; prefix 're:' for regex).",
    )
    parser.add_argument(
        "--json-report",
        type=Path,
        default=None,
        help="Optional path to write structured JSON scan report (masked values only).",
    )
    parser.add_argument(
        "--skip-dir",
        action="append",
        default=[],
        help="Additional directory basename to skip (repeatable).",
    )
    parser.add_argument(
        "--no-runtime-probe",
        action="store_true",
        help="Disable dynamic OS user, home-dir, and hostname probing (for controlled unit tests).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    root = args.root.resolve()
    if not root.exists():
        print(f"ERROR: Root path does not exist: {root}", file=sys.stderr)
        return 2
    if args.check_git_history and not root.is_dir():
        print("ERROR: --check-git-history requires --root to be a directory.", file=sys.stderr)
        return 2

    try:
        rules = build_structural_rules()
        runtime_rule_count = 0
        if not args.no_runtime_probe:
            runtime_rules = build_runtime_rules()
            runtime_rule_count = len(runtime_rules)
            rules.extend(runtime_rules)
        extra_rules = build_extra_rules(
            args.extra_deny_file,
            os.environ.get("BENCH_SANITIZE_EXTRA_DENY"),
        )
        rules.extend(extra_rules)
    except Exception as exc:
        print(f"ERROR: Failed to initialize sanitize rules: {exc}", file=sys.stderr)
        return 2

    skip_dirs = DEFAULT_SKIP_DIRS | frozenset(args.skip_dir)

    all_findings: list[Finding] = []
    scanned_files = 0
    skipped_files = 0
    error_files = 0
    binary_assets_ignored = 0
    scanned_commits = 0

    try:
        ws_summary = scan_workspace_detailed(root, rules, skip_dirs=skip_dirs)
        all_findings.extend(ws_summary.findings)
        scanned_files = ws_summary.scanned_files
        skipped_files = ws_summary.skipped_files
        error_files = ws_summary.error_files
        binary_assets_ignored = ws_summary.binary_assets_ignored
        if args.check_git_history:
            git_findings, scanned_commits = scan_git_history(root, rules)
            all_findings.extend(git_findings)
    except Exception as exc:
        print(f"ERROR: Scan failed: {exc}", file=sys.stderr)
        return 2

    rule_counts: dict[str, int] = {}
    for item in all_findings:
        rule_counts[item.rule] = rule_counts.get(item.rule, 0) + 1

    gate_passed = len(all_findings) == 0 and skipped_files == 0 and error_files == 0

    report = {
        "status": "PASS" if gate_passed else "FAIL",
        "scanned_files": scanned_files,
        "skipped_files": skipped_files,
        "error_files": error_files,
        "failed_files": error_files,
        "binary_assets_ignored": binary_assets_ignored,
        "checked_git_history": bool(args.check_git_history),
        "scanned_commits": scanned_commits,
        "runtime_rules_loaded": runtime_rule_count,
        "extra_rules_loaded": len(extra_rules),
        "finding_count": len(all_findings),
        "findings_count": len(all_findings),
        "rule_counts": rule_counts,
        "findings": [asdict(f) for f in all_findings],
    }

    if args.json_report is not None:
        args.json_report.parent.mkdir(parents=True, exist_ok=True)
        args.json_report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    summary_tail = (
        f"scanned_files={scanned_files} skipped_files={skipped_files} "
        f"error_files={error_files} findings_count={len(all_findings)}"
    )

    if not gate_passed:
        print(
            f"SANITIZE FAIL: {len(all_findings)} finding(s) ({summary_tail})"
            + (f" across {scanned_commits} commit(s)" if args.check_git_history else "")
        )
        for item in all_findings:
            loc = f"{item.location}:{item.line}" if item.line > 0 else item.location
            print(f"  [{item.source}] {loc} ({item.rule}) -> {item.masked}")
        return 1

    print(
        f"SANITIZE PASS: 0 findings ({summary_tail})"
        + (f" across {scanned_commits} commit(s)" if args.check_git_history else "")
        + f" (runtime_rules={runtime_rule_count}, extra_rules={len(extra_rules)})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
