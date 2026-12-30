#!/usr/bin/env python3
"""Export a cleanroom, single-commit repository with strict whitelist & sanitize gates.

Workflow:
  1. Validate arguments (source must be a git repo; destination must not be a
     non-empty directory; git email must be a safe noreply/example identity).
  2. Enumerate files strictly via `git ls-files -z` (never touches `.git/` or
     untracked files).
  3. Apply a secondary hard denylist excluding local secrets, env files,
     virtualenvs, node_modules, runs, caches, and private keys while keeping
     neutral `*.example` templates.
  4. Copy whitelisted files into `--dst`, then run `check-sanitize.py` across
     the entire copied tree. On ANY finding, delete `--dst` and abort.
  5. Initialize a brand-new git repository in `--dst` with the safe noreply
     author/committer identity and create a single clean initial commit.
  6. Re-run `check-sanitize.py --check-git-history` on `--dst`. On ANY finding,
     delete `--dst` and abort.
  7. Print (and optionally save) a structured verification report.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Sequence

EXCLUDED_DIR_PARTS: frozenset[str] = frozenset(
    {
        ".git",
        ".tools",
        ".venv",
        "venv",
        "node_modules",
        "runs",
        "reviews",
        ".cache",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
    }
)

EXCLUDED_BASENAMES: frozenset[str] = frozenset(
    {
        ".DS_Store",
        ".env",
        ".env.local",
        "bench.local.yaml",
        "bench.local.yml",
        "bench.local.json",
    }
)

EXCLUDED_GLOBS: tuple[str, ...] = (
    "*.local",
    "*.local.*",
    "*.pem",
    "*.key",
    "id_rsa*",
    "id_ed25519*",
    ".env.*",
)

SAFE_EMAIL_SUFFIXES: tuple[str, ...] = (
    "users.noreply.github.com",
    "example.com",
    "example.org",
    "example.net",
    "example.invalid",
)


def is_safe_git_email(email: str) -> bool:
    if "@" not in email:
        return False
    domain = email.rsplit("@", 1)[1].strip().lower()
    if domain in SAFE_EMAIL_SUFFIXES:
        return True
    return domain.endswith(".users.noreply.github.com")


def exclusion_reason(rel_posix: str) -> str | None:
    """Return a short reason string if the tracked path must be excluded."""
    parts = rel_posix.split("/")
    for part in parts[:-1]:
        if part in EXCLUDED_DIR_PARTS:
            return f"excluded_dir:{part}"

    name = parts[-1]
    if name in EXCLUDED_DIR_PARTS:
        return f"excluded_dir:{name}"

    # Always allow neutral template files such as `.env.example` or
    # `bench.local.yaml.example` (they are still scanned by check-sanitize.py).
    if name.endswith(".example"):
        return None

    if name in EXCLUDED_BASENAMES:
        return f"excluded_file:{name}"

    for pattern in EXCLUDED_GLOBS:
        if fnmatch.fnmatch(name, pattern):
            return f"excluded_pattern:{pattern}"

    return None


def list_tracked_files(src: Path) -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(src), "ls-files", "-z"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {proc.stderr.decode('utf-8', 'replace').strip()}")
    raw = proc.stdout.decode("utf-8", "surrogateescape")
    return [entry for entry in raw.split("\0") if entry]


def _get_git_head(repo: Path) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else None


def _run_sanitize(
    checker: Path,
    target: Path,
    *,
    check_git_history: bool,
    extra_deny_file: Path | None,
) -> tuple[int, dict, str]:
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
        report_path = Path(tmp.name)
    try:
        cmd = [
            sys.executable,
            str(checker),
            "--root",
            str(target),
            "--json-report",
            str(report_path),
        ]
        if check_git_history:
            cmd.append("--check-git-history")
        if extra_deny_file is not None:
            cmd.extend(["--extra-deny-file", str(extra_deny_file)])

        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        data: dict = {}
        if report_path.is_file() and report_path.stat().st_size > 0:
            data = json.loads(report_path.read_text(encoding="utf-8"))
        output = (proc.stdout + proc.stderr).strip()
        return proc.returncode, data, output
    finally:
        if report_path.exists():
            report_path.unlink()


def _init_clean_repo(
    dst: Path,
    *,
    branch: str,
    git_user: str,
    git_email: str,
    commit_message: str,
) -> str:
    env = os.environ.copy()
    env.update(
        {
            "GIT_AUTHOR_NAME": git_user,
            "GIT_AUTHOR_EMAIL": git_email,
            "GIT_COMMITTER_NAME": git_user,
            "GIT_COMMITTER_EMAIL": git_email,
        }
    )
    cmds = [
        ["git", "-C", str(dst), "init", "-b", branch],
        ["git", "-C", str(dst), "config", "user.name", git_user],
        ["git", "-C", str(dst), "config", "user.email", git_email],
        ["git", "-C", str(dst), "add", "--all"],
        [
            "git",
            "-C",
            str(dst),
            "commit",
            "--no-gpg-sign",
            "-m",
            commit_message,
        ],
    ]
    for cmd in cmds:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"Git step failed ({' '.join(cmd)}): {proc.stderr.strip() or proc.stdout.strip()}"
            )
    head = _get_git_head(dst)
    if not head:
        raise RuntimeError("Failed to determine cleanroom initial commit SHA")
    return head


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export a sanitized cleanroom git repository from a tracked source repository."
    )
    parser.add_argument("--src", type=Path, required=True, help="Source git repository directory.")
    parser.add_argument("--dst", type=Path, required=True, help="Destination cleanroom directory.")
    parser.add_argument("--git-user", type=str, required=True, help="Safe git author/committer name.")
    parser.add_argument(
        "--git-email",
        type=str,
        required=True,
        help="Safe noreply or example git author/committer email.",
    )
    parser.add_argument(
        "--extra-deny-file",
        type=Path,
        default=None,
        help="Optional gitignored file with additional private deny terms.",
    )
    parser.add_argument(
        "--branch",
        type=str,
        default="main",
        help="Initial branch name in the cleanroom repository (default: main).",
    )
    parser.add_argument(
        "--commit-message",
        type=str,
        default="Initial cleanroom export",
        help="Commit message for the single initial commit.",
    )
    parser.add_argument(
        "--json-report",
        type=Path,
        default=None,
        help="Optional path to write structured verification report JSON.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print whitelist/exclusion summary without writing destination.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    src = args.src.resolve()
    dst = args.dst.resolve()
    checker = Path(__file__).resolve().parent / "check-sanitize.py"

    if not src.is_dir():
        print(f"ERROR: Source directory does not exist: {src}", file=sys.stderr)
        return 2
    if not checker.is_file():
        print(f"ERROR: Missing sanitize checker at: {checker}", file=sys.stderr)
        return 2
    if args.extra_deny_file is not None and not args.extra_deny_file.is_file():
        print(f"ERROR: Extra deny file not found: {args.extra_deny_file}", file=sys.stderr)
        return 2
    if not args.git_user.strip():
        print("ERROR: --git-user must not be empty.", file=sys.stderr)
        return 2
    if not is_safe_git_email(args.git_email):
        print(
            "ERROR: --git-email must be a safe noreply or example address "
            "(e.g., <id>+<handle>@users.noreply.github.com).",
            file=sys.stderr,
        )
        return 2
    if dst == src or src in dst.parents:
        print("ERROR: Destination must not be inside the source repository.", file=sys.stderr)
        return 2
    if not args.dry_run and dst.exists():
        if not dst.is_dir() or any(dst.iterdir()):
            print(f"ERROR: Destination already exists and is not empty: {dst}", file=sys.stderr)
            return 2

    try:
        tracked = list_tracked_files(src)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    export_files: list[str] = []
    excluded_reasons: dict[str, int] = {}
    for rel in tracked:
        reason = exclusion_reason(rel)
        if reason is not None:
            excluded_reasons[reason] = excluded_reasons.get(reason, 0) + 1
            continue
        src_file = src / rel
        if not src_file.exists():
            # Tracked file deleted locally; skip cleanly.
            excluded_reasons["missing_in_worktree"] = excluded_reasons.get("missing_in_worktree", 0) + 1
            continue
        if src_file.is_symlink():
            try:
                resolved = src_file.resolve(strict=True)
                resolved.relative_to(src)
            except Exception:
                excluded_reasons["external_or_broken_symlink"] = (
                    excluded_reasons.get("external_or_broken_symlink", 0) + 1
                )
                continue
        export_files.append(rel)

    if args.dry_run:
        summary = {
            "mode": "dry-run",
            "src_commit": _get_git_head(src),
            "exported_file_count": len(export_files),
            "excluded_tracked_count": sum(excluded_reasons.values()),
            "excluded_reasons": excluded_reasons,
        }
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    created_dst = False
    try:
        dst.mkdir(parents=True, exist_ok=True)
        created_dst = True

        for rel in export_files:
            src_file = src / rel
            dst_file = dst / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            if src_file.is_symlink():
                os.symlink(os.readlink(src_file), dst_file)
            else:
                shutil.copy2(src_file, dst_file)

        ws_rc, ws_data, ws_out = _run_sanitize(
            checker,
            dst,
            check_git_history=False,
            extra_deny_file=args.extra_deny_file,
        )
        if ws_rc != 0:
            shutil.rmtree(dst, ignore_errors=True)
            print("CLEANROOM ABORT: Workspace sanitize scan failed; destination deleted.", file=sys.stderr)
            print(ws_out, file=sys.stderr)
            return 1

        dst_commit = _init_clean_repo(
            dst,
            branch=args.branch,
            git_user=args.git_user.strip(),
            git_email=args.git_email.strip(),
            commit_message=args.commit_message,
        )

        hist_rc, hist_data, hist_out = _run_sanitize(
            checker,
            dst,
            check_git_history=True,
            extra_deny_file=args.extra_deny_file,
        )
        if hist_rc != 0:
            shutil.rmtree(dst, ignore_errors=True)
            print("CLEANROOM ABORT: Git history sanitize scan failed; destination deleted.", file=sys.stderr)
            print(hist_out, file=sys.stderr)
            return 1

        report = {
            "verified": True,
            "src_commit": _get_git_head(src),
            "dst_commit": dst_commit,
            "branch": args.branch,
            "git_user": args.git_user.strip(),
            "git_email": args.git_email.strip(),
            "exported_file_count": len(export_files),
            "excluded_tracked_count": sum(excluded_reasons.values()),
            "excluded_reasons": excluded_reasons,
            "workspace_sanitize": {
                "status": ws_data.get("status", "PASS"),
                "scanned_files": ws_data.get("scanned_files", 0),
                "finding_count": ws_data.get("finding_count", 0),
            },
            "history_sanitize": {
                "status": hist_data.get("status", "PASS"),
                "scanned_commits": hist_data.get("scanned_commits", 0),
                "finding_count": hist_data.get("finding_count", 0),
            },
        }
        if args.json_report is not None:
            args.json_report.parent.mkdir(parents=True, exist_ok=True)
            args.json_report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        print(
            "CLEANROOM EXPORT VERIFIED: "
            f"files={len(export_files)}, excluded={sum(excluded_reasons.values())}, "
            f"commit={dst_commit[:12]}, branch={args.branch}, "
            "workspace_findings=0, history_findings=0"
        )
        return 0
    except Exception as exc:
        if created_dst and dst.exists():
            shutil.rmtree(dst, ignore_errors=True)
        print(f"CLEANROOM ABORT: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
