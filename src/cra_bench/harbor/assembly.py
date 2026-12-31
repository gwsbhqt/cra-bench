"""Deterministic real-time assembly, materialization, bundle export, and drift guard for Harbor tasks.

Design principles (inspired by lean single-source Harbor repos):
- Disk files inside `<suite>/<task_id>/` (`source="task"`) ALWAYS win over synthesized
  shared base files (`source="assembled"`): `environment/setup.sh`, `tests/test.sh`,
  `tests/verify.py`.
- In-memory assembly performs zero disk writes.
- Golden snapshot tasks commit all expanded files on disk and are drift-guarded
  byte-for-byte against `templates.py`.
- Deterministic `.tar.gz` archiving (`mtime=0`, PAX format, `uid=0, gid=0`, `0o755` on `.sh`).
"""

from __future__ import annotations

import gzip
import io
import os
import shutil
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from cra_bench.harbor.parser import (
    HarborTaskPackage,
    discover_harbor_tasks,
    parse_harbor_task,
)
from cra_bench.harbor.templates import (
    render_setup_sh,
    render_test_sh,
    render_verify_py,
)

SHARED_TEMPLATE_PATHS = ("environment/setup.sh", "tests/test.sh", "tests/verify.py")


@dataclass(frozen=True)
class AssembledFile:
    rel_path: str
    content: bytes
    mode: int
    source: Literal["task", "assembled"]


@dataclass(frozen=True)
class AssembledHarborTask:
    pkg: HarborTaskPackage
    files: list[AssembledFile]

    def by_path(self) -> dict[str, AssembledFile]:
        return {f.rel_path: f for f in self.files}


def _file_mode(rel_path: str) -> int:
    return 0o755 if rel_path.endswith(".sh") else 0o644


def assemble_harbor_task(task: HarborTaskPackage | Path) -> AssembledHarborTask:
    """Assemble a complete standard Harbor task in memory with zero disk writes."""
    pkg = task if isinstance(task, HarborTaskPackage) else parse_harbor_task(task)
    tdir = pkg.task_dir

    disk_files: dict[str, AssembledFile] = {}
    for p in sorted(tdir.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(tdir).as_posix()
        if "__pycache__" in p.parts or p.name.startswith("."):
            continue
        disk_files[rel] = AssembledFile(
            rel_path=rel,
            content=p.read_bytes(),
            mode=_file_mode(rel),
            source="task",
        )

    templates: dict[str, str] = {
        "environment/setup.sh": render_setup_sh(pkg),
        "tests/test.sh": render_test_sh(pkg),
        "tests/verify.py": render_verify_py(pkg),
    }
    assembled: dict[str, AssembledFile] = dict(disk_files)
    for rel, text in templates.items():
        if rel not in assembled:
            assembled[rel] = AssembledFile(
                rel_path=rel,
                content=text.encode("utf-8"),
                mode=_file_mode(rel),
                source="assembled",
            )

    ordered = [assembled[k] for k in sorted(assembled.keys())]
    return AssembledHarborTask(pkg=pkg, files=ordered)


def materialize_harbor_task(task: HarborTaskPackage | Path, out_dir: Path) -> Path:
    """Materialize a fully assembled Harbor task directory to `out_dir`."""
    assembled = assemble_harbor_task(task)
    dest = Path(out_dir).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    for af in assembled.files:
        fp = dest / af.rel_path
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_bytes(af.content)
        try:
            os.chmod(fp, af.mode)
        except OSError:
            pass
    return dest


def write_deterministic_tar_gz(src_dir: Path, tar_path: Path) -> Path:
    """Create a reproducible PAX `.tar.gz` archive from `src_dir`."""
    root = Path(src_dir).resolve()
    out = Path(tar_path).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as raw_fh:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_fh, mtime=0) as gz_fh:
            with tarfile.open(fileobj=gz_fh, mode="w", format=tarfile.PAX_FORMAT) as tf:
                for p in sorted(root.rglob("*")):
                    if not p.is_file():
                        continue
                    rel = p.relative_to(root).as_posix()
                    data = p.read_bytes()
                    info = tarfile.TarInfo(name=rel)
                    info.size = len(data)
                    info.mtime = 0
                    info.uid = 0
                    info.gid = 0
                    info.uname = "root"
                    info.gname = "root"
                    info.mode = _file_mode(rel)
                    tf.addfile(info, io.BytesIO(data))
    return out


def export_harbor_bundle(
    source_path: Path,
    out_dir: Path,
    *,
    tar_gz: bool = False,
    overwrite: bool = False,
) -> dict[str, object]:
    """Materialize all Harbor tasks under `source_path` into a standalone bundle."""
    pkgs = discover_harbor_tasks(source_path)
    if not pkgs:
        raise ValueError(f"No Harbor tasks found under {source_path}")

    dest = Path(out_dir).resolve()
    if dest.exists() and overwrite:
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)

    for pkg in pkgs:
        materialize_harbor_task(pkg, dest / pkg.suite / pkg.task_id)

    result: dict[str, object] = {
        "out_dir": str(dest),
        "task_count": len(pkgs),
        "suites": sorted({p.suite for p in pkgs}),
    }
    if tar_gz:
        archive = dest.with_suffix(".tar.gz")
        write_deterministic_tar_gz(dest, archive)
        result["tar_gz"] = str(archive)
    return result


def check_golden_snapshot_drift(task_dir: Path) -> list[str]:
    """Return human-readable drift messages if a golden snapshot diverges from templates."""
    pkg = parse_harbor_task(task_dir)
    expected = {
        "environment/setup.sh": render_setup_sh(pkg).encode("utf-8"),
        "tests/test.sh": render_test_sh(pkg).encode("utf-8"),
        "tests/verify.py": render_verify_py(pkg).encode("utf-8"),
    }
    drifts: list[str] = []
    for rel, exp_bytes in expected.items():
        fp = pkg.task_dir / rel
        if not fp.is_file():
            drifts.append(f"{pkg.suite}/{pkg.task_id}: missing golden file {rel}")
            continue
        actual = fp.read_bytes()
        if actual != exp_bytes:
            drifts.append(f"{pkg.suite}/{pkg.task_id}: golden file {rel} drifted from templates.py")
    return drifts
