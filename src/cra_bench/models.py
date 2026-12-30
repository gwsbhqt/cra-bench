"""Single-source-of-truth Pydantic models for Cra Browser Bench."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Wave = Literal["wave_a", "wave_b", "wave_c"]
Track = Literal["general_web", "devtools_debug"]
Split = Literal["dev", "public_seeded", "blind"]
GradingMode = Literal["deterministic", "hybrid", "judge_primary"]
SeedPolicy = Literal["fixed", "commit_hash", "per_run_random"]
ContenderTier = Literal["os_core_5", "local_ext_2"]
SeatType = Literal["main", "ablation"]
ExecutionMode = Literal["std", "repl"]
EngineFamily = Literal["cra", "chromium", "other"]
HarnessMode = Literal["native-parity", "strict-bash"]
ContenderProtocol = Literal["mcp", "cli"]
ImageChannel = Literal["mcp_inline", "cli_read_plus1"]
AntiCheatTier = Literal["green", "yellow", "red"]
JudgeTier = Literal["none", "t1_fast", "t2_arbitration"]
RunStatus = Literal["completed", "skipped", "infra_error", "timeout"]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class AllowedCapabilities(BaseModel):
    """Per-task explicit allowlist for debugging capabilities."""

    model_config = ConfigDict(extra="forbid")

    allow_network_mock: bool = False
    allow_header_override: bool = False
    allow_source_inspect: bool = False
    allow_local_fs_write: bool = False


class TaskSpec(BaseModel):
    """Task definition aligned with schema/task_spec.json."""

    model_config = ConfigDict(extra="allow")

    task_id: str = Field(..., min_length=1)
    suite: str = Field(..., min_length=1)
    wave: Wave
    track: Track
    split: Split
    grading_mode: GradingMode
    allowed_capabilities: AllowedCapabilities = Field(default_factory=AllowedCapabilities)
    timeout_s: int = Field(default=180, ge=10, le=3600)
    token_budget: int = Field(default=120_000, ge=1_000)
    seed_policy: SeedPolicy = "fixed"
    target_app: str = Field(..., min_length=1)
    extra_target_apps: list[str] = Field(default_factory=list)
    start_path: str = "/"
    prompt: str = Field(..., min_length=1)
    check_spec: dict[str, Any] = Field(default_factory=dict)
    gt_cache_ttl_s: int | None = Field(default=None, ge=0)
    tags: list[str] = Field(default_factory=list)
    experimental: bool = False


class ContenderSpec(BaseModel):
    """Declarative specification for each browser contender seat."""

    model_config = ConfigDict(frozen=True)

    id: str
    display_name: str
    contender_tier: ContenderTier
    seat_type: SeatType
    execution_mode: ExecutionMode
    mode: ContenderProtocol
    image_channel: ImageChannel
    engine_family: EngineFamily = "chromium"
    max_slots: int = Field(ge=1)
    max_instances: int | None = Field(default=None, ge=1)
    mem_reserve_mb: int = Field(default=1600, ge=128)
    allow_strict_bash_bridge: bool = True
    binary_or_pkg: str
    skill_source: str = ""
    supports_tz_override: bool = False
    parent_contender: str | None = None
    requires_sandbox: bool = True
    notes: str = ""


class StageTimings(BaseModel):
    """Explicit stage-level clock decomposition (seconds)."""

    browser_boot_s: float = Field(default=0.0, ge=0.0)
    pre_start_s: float = Field(default=0.0, ge=0.0)
    agent_wall_s: float = Field(default=0.0, ge=0.0)
    post_read_s: float = Field(default=0.0, ge=0.0)
    llm_wait_s: float = Field(default=0.0, ge=0.0)
    tool_exec_s: float = Field(default=0.0, ge=0.0)

    @property
    def total_s(self) -> float:
        return round(
            self.browser_boot_s + self.pre_start_s + self.agent_wall_s + self.post_read_s,
            4,
        )


class CraDiagnostics(BaseModel):
    """Cra-specific telemetry for root-cause engineering attribution."""

    since_used: int = 0
    snapshot_calls: int = 0
    changes_false_used: int = 0
    compact_used: int = 0
    viewport_used: int = 0
    repl_calls: int = 0
    repl_subcalls_p50: float = 0.0
    repl_single_subcall_ratio: float = 0.0
    repl_undefined_errs: int = 0
    max_helpers_refusals: int = 0
    error_reason_buckets: dict[str, int] = Field(default_factory=dict)


class ToolTraceEvent(BaseModel):
    """Normalized tool call trace event for anti-cheat and LLM judge evidence."""

    seq: int
    ts_s: float
    tool_name: str
    abstract_verb: str
    duration_ms: float = 0.0
    ok: bool = True
    error: str | None = None
    args_summary: dict[str, Any] = Field(default_factory=dict)
    code_source: str | None = None
    result_bytes: int = 0
    has_image: bool = False


class RunRecord(BaseModel):
    """Single-run record persisted to runs_verified.jsonl (SSOT)."""

    model_config = ConfigDict(extra="allow")

    run_id: str
    batch_id: str
    task_id: str
    contender: str
    contender_tier: ContenderTier
    seat_type: SeatType
    execution_mode: str = ""
    harness_mode: HarnessMode
    image_channel: ImageChannel = "mcp_inline"
    track: Track
    wave: Wave
    grading_mode: GradingMode
    model_display_name: str

    app_git_sha: str = "unknown"
    skill_sha256: str = ""
    mcp_schema_sha256: str = ""

    browser_boot_s: float = Field(default=0.0, ge=0.0)
    pre_start_s: float = Field(default=0.0, ge=0.0)
    agent_wall_s: float = Field(default=0.0, ge=0.0)
    post_read_s: float = Field(default=0.0, ge=0.0)
    total_s: float = Field(default=0.0, ge=0.0)
    llm_wait_s: float = Field(default=0.0, ge=0.0)
    tool_exec_s: float = Field(default=0.0, ge=0.0)
    timeout_s: int = Field(default=180, ge=1)

    turns: int = Field(default=0, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    tool_errors: int = Field(default=0, ge=0)

    input_tokens: int = Field(default=0, ge=0)
    cache_read_tokens: int = Field(default=0, ge=0)
    cache_write_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    effective_tokens: float = Field(default=0.0, ge=0.0)
    token_budget: int = Field(default=120_000, ge=0)
    effective_cost_usd: float = Field(default=0.0, ge=0.0)

    schema_tokens: int = Field(default=0, ge=0)
    skill_tokens: int = Field(default=0, ge=0)
    image_read_extra_turns: int = Field(default=0, ge=0)
    tool_ipc_overhead_ms: float = Field(default=0.0, ge=0.0)

    status: RunStatus = "completed"
    skip_reason: str | None = None
    pass_raw: bool = False
    pass_clean: bool = False
    timed_out: bool = False
    infra_error: str | None = None

    anti_cheat_tier: AntiCheatTier = "green"
    violation_codes: list[str] = Field(default_factory=list)
    judge_tier: JudgeTier = "none"
    judge_verdict: str | None = None
    tz_applied: bool = False

    cra_diagnostics: CraDiagnostics | None = None
    ssot_input_sha256: str = ""
    trace_path: str | None = None
    created_at: str = Field(default_factory=utc_now_iso)


class ProbeInstanceResult(BaseModel):
    """Per-instance metrics from the M0-1 Cra concurrent stress probe."""

    instance_index: int
    pid: int
    data_dir: str
    socket_path: str
    socket_path_bytes: int
    browser_boot_s: float
    rss_tree_mb: float
    tool_count: int
    observed_marker: str
    expected_marker: str
    isolated_ok: bool
    survived_keepalive_s: float
    keepalive_ok: bool
    clean_exit: bool
    error: str | None = None


class CraProbeReport(BaseModel):
    """Aggregate report for the M0-1 Cra concurrent isolation probe."""

    cra_app_path: str
    instances_requested: int
    instances_ready: int
    hold_duration_s: float
    total_wall_s: float
    peak_combined_rss_mb: float
    avg_boot_s: float
    max_boot_s: float
    zero_crosstalk: bool
    all_keepalive_survived: bool
    orphan_pids_remaining: int
    recommended_mem_reserve_mb: int
    passed: bool
    instances: list[ProbeInstanceResult] = Field(default_factory=list)


def repo_root_from_file(anchor: Path | None = None) -> Path:
    """Resolve repository root relative to this module without hardcoded host paths."""
    base = (anchor or Path(__file__)).resolve()
    for parent in [base, *base.parents]:
        if (parent / "pyproject.toml").is_file() and (parent / "schema").is_dir():
            return parent
    return Path.cwd().resolve()
