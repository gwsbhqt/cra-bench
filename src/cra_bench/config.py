"""Dynamic externalized configuration loader for Cra Browser Bench.

All model endpoints, API keys, and local binary paths are loaded strictly from
external gitignored files (`bench.local.yaml`, `.env.local`) or environment
variables. No internal endpoints, credentials, or host-specific paths belong
in source code.
"""

from __future__ import annotations

import json
import os
import re
import warnings
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import psutil
import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from cra_bench.models import HarnessMode, repo_root_from_file

MIN_JUDGE_MAX_TOKENS = 1024
DEFAULT_JUDGE_MAX_TOKENS = 1536

DEFAULT_FAMILY_CAPS: dict[str, int] = {
    "cra": 4,
    "egolite": 3,
    "chromium": 10,
}

_UNLIMITED_TOKENS = {"none", "unlimited", "off", "false", "0", ""}
_TRUTHY_ENV = {"1", "true", "yes", "on"}
_FALSY_ENV = {"0", "false", "no", "off"}


def _url_origin(url: str) -> tuple[str, str, int] | None:
    """Extract normalized `(scheme, hostname, port)` origin from an HTTP(S) URL."""
    raw = (url or "").strip()
    if not raw:
        return None
    parsed = urlsplit(raw)
    if not parsed.scheme or not parsed.hostname:
        return None
    scheme = parsed.scheme.lower()
    host = parsed.hostname.lower()
    port = parsed.port
    if port is None:
        port = 443 if scheme == "https" else (80 if scheme == "http" else 0)
    return (scheme, host, port)


def same_origin(url_a: str, url_b: str) -> bool:
    """Return True iff both URLs parse cleanly and share the exact same scheme+host+port."""
    orig_a = _url_origin(url_a)
    orig_b = _url_origin(url_b)
    return orig_a is not None and orig_a == orig_b


def _normalize_reasoning_effort(val: Any) -> str | None:
    if val is None:
        return None
    text = str(val).strip().lower()
    if text in {"", "none", "null", "off", "false", "disabled"}:
        return None
    return text


def _clamp_judge_max_tokens(val: Any) -> int:
    raw = int(val)
    if raw < MIN_JUDGE_MAX_TOKENS:
        warnings.warn(
            f"Configured judge max_tokens={raw} is below safe floor {MIN_JUDGE_MAX_TOKENS} "
            f"for reasoning models; clamping to {MIN_JUDGE_MAX_TOKENS}.",
            UserWarning,
            stacklevel=3,
        )
        return MIN_JUDGE_MAX_TOKENS
    return raw


def parse_family_caps(
    raw: str | list[str] | dict[str, int] | None,
) -> dict[str, int] | None:
    """Parse engine family concurrency caps into a normalized dict or None (unlimited).

    Supported forms:
      - ``None`` / ``{}`` / ``"none"`` / ``"unlimited"`` / ``"off"`` -> ``None`` (unlimited)
      - ``"cra=8,egolite=6,chromium=16"`` -> ``{"cra": 8, "egolite": 6, "chromium": 16}``
      - ``["cra=8", "egolite=6"]`` -> ``{"cra": 8, "egolite": 6}``
      - ``{"cra": 8, "chromium": 0}`` -> ``{"cra": 8}`` (values ``<= 0`` mean unlimited)
    """
    if raw is None:
        return None

    if isinstance(raw, dict):
        parsed: dict[str, int] = {}
        for key, value in raw.items():
            fam = str(key).strip().lower()
            if not fam:
                continue
            if value is None:
                continue
            val = int(value)
            if val > 0:
                parsed[fam] = val
        return parsed or None

    items: list[str] = []
    if isinstance(raw, str):
        stripped = raw.strip()
        if stripped.lower() in _UNLIMITED_TOKENS:
            return None
        items = [part.strip() for part in stripped.split(",") if part.strip()]
    elif isinstance(raw, (list, tuple)):
        for entry in raw:
            entry_str = str(entry).strip()
            if not entry_str:
                continue
            if entry_str.lower() in _UNLIMITED_TOKENS and len(raw) == 1:
                return None
            items.extend(part.strip() for part in entry_str.split(",") if part.strip())
    else:
        raise ValueError(f"Unsupported family_caps value type: {type(raw).__name__}")

    if not items:
        return None

    if len(items) == 1 and "=" not in items[0] and items[0].lower() in _UNLIMITED_TOKENS:
        return None

    parsed_out: dict[str, int] = {}
    for item in items:
        if "=" not in item:
            raise ValueError(
                f"Invalid family cap entry '{item}'. Expected 'family=count' or 'none'."
            )
        raw_fam, raw_val = item.split("=", 1)
        fam = raw_fam.strip().lower()
        val_str = raw_val.strip().lower()
        if not fam:
            raise ValueError(f"Empty family name in cap entry '{item}'.")
        if val_str in _UNLIMITED_TOKENS:
            continue
        try:
            count = int(val_str)
        except ValueError as exc:
            raise ValueError(
                f"Invalid integer cap '{raw_val}' for family '{fam}'."
            ) from exc
        if count > 0:
            parsed_out[fam] = count
    return parsed_out or None


def parse_max_workers(raw: int | str | None) -> int | Literal["auto"] | None:
    """Parse max worker setting: positive integer (>= 1), 'auto', or None."""
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise ValueError("max_workers must be a positive integer or 'auto', not bool.")
    if isinstance(raw, int):
        if raw < 1:
            raise ValueError(f"max_workers must be >= 1 (got {raw}).")
        return raw
    text = str(raw).strip().lower()
    if not text:
        return None
    if text == "auto":
        return "auto"
    try:
        value = int(text)
    except ValueError as exc:
        raise ValueError(
            f"Invalid max_workers value '{raw}'. Expected positive integer or 'auto'."
        ) from exc
    if value < 1:
        raise ValueError(f"max_workers must be >= 1 (got {value}).")
    return value


def resolve_auto_concurrency(
    cpu_count: int | None = None,
    available_mem_mb: float | None = None,
    *,
    mem_per_worker_mb: float = 1200.0,
    reserve_mem_fraction: float = 0.20,
    min_workers: int = 1,
) -> int:
    """Dynamically compute worker concurrency from host CPU count and available memory.

    Scales without any hardcoded upper limit or machine-specific hardware assumptions.
    """
    cpus = max(1, int(cpu_count if cpu_count is not None else (os.cpu_count() or 1)))
    if available_mem_mb is None:
        available_mem_mb = psutil.virtual_memory().available / (1024 * 1024)
    reserve_frac = max(0.0, min(0.80, float(reserve_mem_fraction)))
    usable_mem_mb = max(0.0, float(available_mem_mb) * (1.0 - reserve_frac))
    mem_budget = max(min_workers, int(usable_mem_mb // max(256.0, float(mem_per_worker_mb))))
    return max(min_workers, min(cpus, mem_budget))


class ModelPricing(BaseModel):
    """Per-1M-token pricing used to compute billing-equivalent tokens and USD."""

    input_per_1m_usd: float = Field(default=0.15, ge=0.0)
    cache_read_per_1m_usd: float = Field(default=0.015, ge=0.0)
    cache_write_per_1m_usd: float = Field(default=0.15, ge=0.0)
    output_per_1m_usd: float = Field(default=0.60, ge=0.0)

    def effective_input_tokens(
        self,
        input_tokens: int,
        cache_read_tokens: int,
        cache_write_tokens: int,
        output_tokens: int,
    ) -> float:
        """Convert 4-bucket token counts into billing-equivalent input tokens."""
        base = self.input_per_1m_usd if self.input_per_1m_usd > 0 else 1.0
        return (
            float(input_tokens)
            + float(cache_read_tokens) * (self.cache_read_per_1m_usd / base)
            + float(cache_write_tokens) * (self.cache_write_per_1m_usd / base)
            + float(output_tokens) * (self.output_per_1m_usd / base)
        )

    def cost_usd(
        self,
        input_tokens: int,
        cache_read_tokens: int,
        cache_write_tokens: int,
        output_tokens: int,
    ) -> float:
        return (
            input_tokens * self.input_per_1m_usd
            + cache_read_tokens * self.cache_read_per_1m_usd
            + cache_write_tokens * self.cache_write_per_1m_usd
            + output_tokens * self.output_per_1m_usd
        ) / 1_000_000.0


class LLMConfig(BaseModel):
    """Externalized primary model configuration."""

    provider_id: str = "openai-compat"
    base_url: str = "https://api.example.com/v1"
    api_key: str = ""
    model_id: str = "example-model-id"
    model_display_name: str = "example-model"
    reasoning: bool = False
    thinking_level: Literal["off", "minimal", "low", "medium", "high", "xhigh"] = "off"
    context_window: int = 262_144
    max_tokens: int = 16_384
    pricing: ModelPricing = Field(default_factory=ModelPricing)

    def to_pi_models_json(self) -> dict[str, Any]:
        """Render an ephemeral pi `models.json` pointing solely at this configured endpoint."""
        return {
            "providers": {
                self.provider_id: {
                    "baseUrl": self.base_url.rstrip("/"),
                    "api": "openai-completions",
                    "apiKey": self.api_key or "local-bench-key",
                    "compat": {
                        "supportsDeveloperRole": False,
                        "supportsReasoningEffort": self.reasoning,
                        "maxTokensField": "max_tokens",
                    },
                    "models": [
                        {
                            "id": self.model_id,
                            "name": self.model_display_name,
                            "reasoning": self.reasoning,
                            "input": ["text", "image"],
                            "cost": {
                                "input": self.pricing.input_per_1m_usd,
                                "output": self.pricing.output_per_1m_usd,
                                "cacheRead": self.pricing.cache_read_per_1m_usd,
                                "cacheWrite": self.pricing.cache_write_per_1m_usd,
                            },
                            "contextWindow": self.context_window,
                            "maxTokens": self.max_tokens,
                        }
                    ],
                }
            }
        }


class JudgeEndpointConfig(BaseModel):
    """Canonical configuration for a single LLM Judge endpoint (Tier 1 or Tier 2)."""

    base_url: str = ""
    api_key: str = ""
    model_id: str = ""
    model: str = ""
    display_name: str = ""
    timeout_s: float = Field(default=45.0, gt=0.0)
    max_retries: int = Field(default=2, ge=0)
    retry_backoff_s: float = Field(default=1.0, ge=0.0)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_tokens: int = Field(default=DEFAULT_JUDGE_MAX_TOKENS)
    reasoning_effort: str | None = "low"

    @model_validator(mode="before")
    @classmethod
    def _sync_model_fields(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        out = dict(data)
        mid = str(out.get("model_id") or out.get("model") or "").strip()
        out["model_id"] = mid
        out["model"] = mid
        if not out.get("display_name") and mid:
            out["display_name"] = mid
        if "reasoning_effort" in out:
            out["reasoning_effort"] = _normalize_reasoning_effort(out["reasoning_effort"])
        if "max_tokens" in out and out["max_tokens"] is not None:
            out["max_tokens"] = _clamp_judge_max_tokens(out["max_tokens"])
        return out

    def is_configured(self) -> bool:
        return bool(self.base_url.strip() and (self.model_id.strip() or self.model.strip()))


class JudgeConfig(BaseModel):
    """Canonical externalized heterogeneous LLM-as-a-Judge configuration.

    Consolidates all Judge runtime parameters (`max_tokens`, `reasoning_effort`,
    `timeout_s`, `max_retries`, `allow_same_family_judge`) in one schema and
    enforces strict Tier 2 origin isolation:
      - `tier2` defaults to `None` when not explicitly configured (never defaults to
        `api.example.com`).
      - `tier1_api_key` is NEVER inherited across a different `tier2_base_url`
        scheme+host+port origin.
    """

    enabled: bool = True
    tier1_base_url: str = ""
    tier1_api_key: str = ""
    tier1_model_id: str = ""
    tier1_display_name: str = ""
    tier2_base_url: str = ""
    tier2_api_key: str = ""
    tier2_model_id: str = ""
    tier2_display_name: str = ""
    tier2: JudgeEndpointConfig | None = None
    judge_mode: Literal["standard", "full"] = "standard"
    sample_clean_rate: float = Field(default=0.2, ge=0.0, le=1.0)
    max_tokens: int = Field(default=DEFAULT_JUDGE_MAX_TOKENS)
    reasoning_effort: str | None = "low"
    tier1_reasoning_effort: str | None = None
    tier2_reasoning_effort: str | None = None
    timeout_s: float = Field(default=45.0, gt=0.0)
    tier2_timeout_s: float | None = Field(default=None, gt=0.0)
    max_retries: int = Field(default=2, ge=0)
    retry_backoff_s: float = Field(default=1.0, ge=0.0)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    tier2_votes: int = Field(default=3, ge=1)
    allow_same_family: bool = False
    allow_same_family_judge: bool = False

    @field_validator("max_tokens", mode="before")
    @classmethod
    def _validate_max_tokens(cls, value: Any) -> int:
        return _clamp_judge_max_tokens(DEFAULT_JUDGE_MAX_TOKENS if value is None else value)

    @field_validator("reasoning_effort", "tier1_reasoning_effort", "tier2_reasoning_effort", mode="before")
    @classmethod
    def _validate_effort(cls, value: Any) -> str | None:
        return _normalize_reasoning_effort(value)

    @model_validator(mode="before")
    @classmethod
    def _sync_fields_and_validate_tier2(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        out = dict(data)

        # Normalize sample_rate alias if provided
        if "sample_clean_rate" not in out and "sample_rate" in out and out["sample_rate"] is not None:
            out["sample_clean_rate"] = out["sample_rate"]

        # Sync allow_same_family / allow_same_family_judge aliases
        has_short = "allow_same_family" in out and out["allow_same_family"] is not None
        has_long = "allow_same_family_judge" in out and out["allow_same_family_judge"] is not None
        if has_short and not has_long:
            out["allow_same_family_judge"] = bool(out["allow_same_family"])
        elif has_long and not has_short:
            out["allow_same_family"] = bool(out["allow_same_family_judge"])
        elif has_short and has_long:
            combined = bool(out["allow_same_family"]) or bool(out["allow_same_family_judge"])
            out["allow_same_family"] = combined
            out["allow_same_family_judge"] = combined

        # Reconcile nested `tier2` object/dict with flat `tier2_*` fields
        raw_t2 = out.get("tier2")
        t2_dict: dict[str, Any] = {}
        if isinstance(raw_t2, JudgeEndpointConfig):
            t2_dict = raw_t2.model_dump()
        elif isinstance(raw_t2, dict):
            t2_dict = dict(raw_t2)

        t1_base = str(out.get("tier1_base_url") or "").strip()
        t1_key = str(out.get("tier1_api_key") or "").strip()

        t2_base_explicit = str(t2_dict.get("base_url") or out.get("tier2_base_url") or "").strip()
        t2_key_explicit = str(t2_dict.get("api_key") or out.get("tier2_api_key") or "").strip()
        t2_model_explicit = str(
            t2_dict.get("model_id") or t2_dict.get("model") or out.get("tier2_model_id") or ""
        ).strip()
        t2_disp_explicit = str(
            t2_dict.get("display_name") or out.get("tier2_display_name") or t2_model_explicit
        ).strip()

        t2_configured = bool(t2_base_explicit or t2_key_explicit or t2_model_explicit)
        if not t2_configured:
            out["tier2_base_url"] = ""
            out["tier2_api_key"] = ""
            out["tier2_model_id"] = ""
            out["tier2_display_name"] = ""
            out["tier2"] = None
            return out

        effective_t2_base = t2_base_explicit or t1_base
        if t2_base_explicit and t1_base and not same_origin(t1_base, t2_base_explicit):
            if not t2_key_explicit:
                raise ValueError(
                    "Refusing to inherit tier1_api_key across different Tier 2 origin "
                    f"(tier1={_url_origin(t1_base)}, tier2={_url_origin(t2_base_explicit)}). "
                    "Configure an explicit tier2_api_key for the Tier 2 endpoint."
                )
            effective_t2_key = t2_key_explicit
        elif t2_base_explicit and not t1_base:
            effective_t2_key = t2_key_explicit
        else:
            # Same scheme+host+port origin as tier1 (or tier2_base_url omitted -> inherits tier1_base_url)
            effective_t2_key = t2_key_explicit or t1_key

        if "api.example.com" in effective_t2_base.lower() and "api.example.com" not in t1_base.lower():
            raise ValueError(
                "tier2_base_url must not use placeholder host 'api.example.com'."
            )

        out["tier2_base_url"] = effective_t2_base
        out["tier2_api_key"] = effective_t2_key
        out["tier2_model_id"] = t2_model_explicit
        out["tier2_display_name"] = t2_disp_explicit

        t2_max_tokens = _clamp_judge_max_tokens(
            t2_dict.get("max_tokens", out.get("max_tokens", DEFAULT_JUDGE_MAX_TOKENS))
        )
        t2_effort = (
            _normalize_reasoning_effort(t2_dict["reasoning_effort"])
            if "reasoning_effort" in t2_dict
            else (
                _normalize_reasoning_effort(out["tier2_reasoning_effort"])
                if "tier2_reasoning_effort" in out and out["tier2_reasoning_effort"] is not None
                else _normalize_reasoning_effort(out.get("reasoning_effort", "low"))
            )
        )
        t2_timeout = float(
            t2_dict.get(
                "timeout_s",
                out.get("tier2_timeout_s")
                if out.get("tier2_timeout_s") is not None
                else out.get("timeout_s", 45.0),
            )
        )
        out["tier2"] = {
            "base_url": effective_t2_base,
            "api_key": effective_t2_key,
            "model_id": t2_model_explicit,
            "model": t2_model_explicit,
            "display_name": t2_disp_explicit,
            "timeout_s": t2_timeout,
            "max_retries": int(t2_dict.get("max_retries", out.get("max_retries", 2))),
            "retry_backoff_s": float(t2_dict.get("retry_backoff_s", out.get("retry_backoff_s", 1.0))),
            "temperature": float(t2_dict.get("temperature", out.get("temperature", 0.0))),
            "max_tokens": t2_max_tokens,
            "reasoning_effort": t2_effort,
        }
        return out

    @property
    def tier1(self) -> JudgeEndpointConfig:
        """Structured Tier 1 endpoint view."""
        effort = (
            self.tier1_reasoning_effort
            if self.tier1_reasoning_effort is not None
            else self.reasoning_effort
        )
        return JudgeEndpointConfig(
            base_url=self.tier1_base_url,
            api_key=self.tier1_api_key,
            model_id=self.tier1_model_id,
            model=self.tier1_model_id,
            display_name=self.tier1_display_name or self.tier1_model_id,
            timeout_s=self.timeout_s,
            max_retries=self.max_retries,
            retry_backoff_s=self.retry_backoff_s,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            reasoning_effort=effort,
        )


class RuntimeConfig(BaseModel):
    """Parallel isolation & backpressure runtime configuration."""

    harness_mode: HarnessMode = "native-parity"
    sandbox_root: str = "/tmp/cb"
    results_dir: str = "runs"
    host_baseline_rss_mb: int = 10_240
    max_workers: int | Literal["auto"] | None = None
    max_workers_wave_a: int = Field(default=8, ge=1)
    max_workers_wave_b: int = Field(default=4, ge=1)
    max_workers_wave_c: int = Field(default=4, ge=1)
    family_caps: dict[str, int] | None = Field(
        default_factory=lambda: dict(DEFAULT_FAMILY_CAPS)
    )
    max_family_slots: dict[str, int] | None = Field(
        default_factory=lambda: dict(DEFAULT_FAMILY_CAPS)
    )
    backpressure_enabled: bool = True
    pause_mem_free_pct: float = Field(default=15.0, ge=1.0, le=95.0)
    resume_mem_free_pct: float = Field(default=20.0, ge=1.0, le=95.0)
    pause_swap_rate_mb_s: float = Field(default=40.0, ge=1.0)
    pause_compressed_ratio: float = Field(default=0.42, ge=0.05, le=0.95)
    cpu_load_per_core_guard: float = Field(default=1.25, ge=0.1)
    drain_probe_hold_s: float = Field(default=10.0, ge=0.0)
    llm_rpm_limit: int = 120
    port_range_start: int = 42_000
    port_range_end: int = 48_999
    use_seatbelt: bool = True
    allow_unsandboxed: bool = False
    strict_chromium: bool = True

    @model_validator(mode="before")
    @classmethod
    def _sync_concurrency_fields(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        out = dict(data)
        if "max_workers" in out:
            out["max_workers"] = parse_max_workers(out["max_workers"])

        has_caps = "family_caps" in out
        has_slots = "max_family_slots" in out
        if has_caps:
            parsed = parse_family_caps(out["family_caps"])
            out["family_caps"] = parsed
            out["max_family_slots"] = dict(parsed) if parsed is not None else None
        elif has_slots:
            parsed = parse_family_caps(out["max_family_slots"])
            out["max_family_slots"] = parsed
            out["family_caps"] = dict(parsed) if parsed is not None else None
        return out

    def backpressure_kwargs(self) -> dict[str, float]:
        """Return MemoryBackpressureController keyword arguments from runtime config."""
        return {
            "pause_mem_free_pct": self.pause_mem_free_pct,
            "resume_mem_free_pct": self.resume_mem_free_pct,
            "pause_swap_rate_mb_s": self.pause_swap_rate_mb_s,
            "pause_compressed_ratio": self.pause_compressed_ratio,
            "cpu_load_per_core_guard": self.cpu_load_per_core_guard,
            "drain_probe_hold_s": self.drain_probe_hold_s,
        }

    def effective_max_workers(self, wave: str = "wave_a") -> int:
        """Resolve effective max workers for a wave without any hardcoded upper cap."""
        if self.max_workers == "auto":
            return resolve_auto_concurrency()
        if isinstance(self.max_workers, int) and self.max_workers >= 1:
            return self.max_workers
        wave_map = {
            "wave_a": self.max_workers_wave_a,
            "wave_b": self.max_workers_wave_b,
            "wave_c": self.max_workers_wave_c,
        }
        return max(1, int(wave_map.get(wave, self.max_workers_wave_a)))


class ContenderBinaryConfig(BaseModel):
    """Optional external binary overrides for local contenders."""

    cra_app_path: str = "/Applications/Cra.app"
    cra_cli_bin: str = "cra"
    chrome_executable: str = ""
    browser_use_command: list[str] = Field(
        default_factory=lambda: ["uvx", "--from", "browser-use", "browser-use", "--cli-mcp"]
    )
    agent_browser_bin: str = "agent-browser"
    ardia_bin: str = ""
    egolite_bin: str = ""


class BenchConfig(BaseModel):
    """Top-level benchmark configuration."""

    llm: LLMConfig = Field(default_factory=LLMConfig)
    judge: JudgeConfig = Field(default_factory=JudgeConfig)
    runtime: RuntimeConfig = Field(default_factory=RuntimeConfig)
    contenders: ContenderBinaryConfig = Field(default_factory=ContenderBinaryConfig)
    include_experimental: bool = False

    def secret_values(self) -> list[str]:
        """Return configured secret strings so log redactors can scrub them."""
        raw = [
            self.llm.api_key,
            self.judge.tier1_api_key,
            self.judge.tier2_api_key,
        ]
        if self.judge.tier2 is not None and self.judge.tier2.api_key:
            raw.append(self.judge.tier2.api_key)
        return list(
            dict.fromkeys(
                s for s in raw if s and len(s) >= 8 and not s.startswith("replace-with-")
            )
        )


def parse_dotenv_file(path: Path) -> dict[str, str]:
    """Parse simple KEY=VALUE lines from `.env.local` without mutating process env."""
    parsed: dict[str, str] = {}
    if not path.is_file():
        return parsed
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
            val = val[1:-1]
        if key:
            parsed[key] = val
    return parsed


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = v
    return merged


def _is_dotenv_placeholder(key: str, value: str) -> bool:
    """Return True when a `.env.local` entry is an unmodified template placeholder."""
    val = value.strip()
    if not val:
        return True
    low = val.lower()
    if low.startswith("replace-with-"):
        return True
    if "api.example.com" in low:
        return True
    if low.startswith("example-model") or low.startswith("example-judge"):
        return True
    if key == "BENCH_LLM_PROVIDER" and val == "openai-compat":
        return True
    if key == "BENCH_CRA_APP_PATH" and val == "/Applications/Cra.app":
        return True
    return False


def load_bench_config(
    repo_root: Path | None = None,
    config_path: Path | None = None,
    env: dict[str, str] | None = None,
) -> BenchConfig:
    """Load config in precedence order: defaults < bench.local.yaml < .env.local < env."""
    root = (repo_root or repo_root_from_file()).resolve()
    data: dict[str, Any] = {}

    yaml_path = config_path
    if yaml_path is None:
        env_cfg = (env or os.environ).get("BENCH_CONFIG_PATH")
        yaml_path = Path(env_cfg) if env_cfg else root / "bench.local.yaml"

    if yaml_path.is_file():
        loaded = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
        if isinstance(loaded, dict):
            data = _deep_merge(data, loaded)

    dotenv_values = {
        k: v
        for k, v in parse_dotenv_file(root / ".env.local").items()
        if not _is_dotenv_placeholder(k, v)
    }
    effective_env: dict[str, str] = {}
    effective_env.update(dotenv_values)
    effective_env.update(dict(os.environ if env is None else env))

    env_overrides: dict[str, Any] = {"llm": {}, "judge": {}, "runtime": {}, "contenders": {}}

    llm_map = {
        "BENCH_LLM_PROVIDER": "provider_id",
        "BENCH_LLM_BASE_URL": "base_url",
        "BENCH_LLM_API_KEY": "api_key",
        "BENCH_LLM_MODEL_ID": "model_id",
        "BENCH_MODEL_DISPLAY_NAME": "model_display_name",
        "BENCH_LLM_THINKING_LEVEL": "thinking_level",
    }
    for env_key, field_name in llm_map.items():
        if effective_env.get(env_key):
            env_overrides["llm"][field_name] = effective_env[env_key]

    judge_map = {
        "BENCH_JUDGE_BASE_URL": "tier1_base_url",
        "BENCH_JUDGE_API_KEY": "tier1_api_key",
        "BENCH_JUDGE_MODEL_ID": "tier1_model_id",
        "BENCH_JUDGE_DISPLAY_NAME": "tier1_display_name",
        "BENCH_JUDGE_TIER2_BASE_URL": "tier2_base_url",
        "BENCH_JUDGE_TIER2_API_KEY": "tier2_api_key",
        "BENCH_JUDGE_TIER2_MODEL_ID": "tier2_model_id",
        "BENCH_JUDGE_TIER2_DISPLAY_NAME": "tier2_display_name",
        "BENCH_JUDGE_MODE": "judge_mode",
        "BENCH_JUDGE_REASONING_EFFORT": "reasoning_effort",
    }
    for env_key, field_name in judge_map.items():
        if effective_env.get(env_key):
            env_overrides["judge"][field_name] = effective_env[env_key]

    if effective_env.get("BENCH_JUDGE_MAX_TOKENS"):
        env_overrides["judge"]["max_tokens"] = int(effective_env["BENCH_JUDGE_MAX_TOKENS"])
    if effective_env.get("BENCH_JUDGE_TIMEOUT_S"):
        env_overrides["judge"]["timeout_s"] = float(effective_env["BENCH_JUDGE_TIMEOUT_S"])
    if effective_env.get("BENCH_JUDGE_MAX_RETRIES"):
        env_overrides["judge"]["max_retries"] = int(effective_env["BENCH_JUDGE_MAX_RETRIES"])
    if effective_env.get("BENCH_JUDGE_SAMPLE_RATE"):
        env_overrides["judge"]["sample_clean_rate"] = float(effective_env["BENCH_JUDGE_SAMPLE_RATE"])

    raw_same_fam = effective_env.get("BENCH_JUDGE_ALLOW_SAME_FAMILY") or effective_env.get(
        "CRA_BENCH_JUDGE_ALLOW_SAME_FAMILY"
    )
    if raw_same_fam is not None and raw_same_fam != "":
        same_fam_bool = raw_same_fam.strip().lower() in _TRUTHY_ENV
        env_overrides["judge"]["allow_same_family"] = same_fam_bool
        env_overrides["judge"]["allow_same_family_judge"] = same_fam_bool

    contender_map = {
        "BENCH_CRA_APP_PATH": "cra_app_path",
        "BENCH_CRA_CLI_BIN": "cra_cli_bin",
        "BENCH_CHROME_EXECUTABLE": "chrome_executable",
        "BENCH_AGENT_BROWSER_BIN": "agent_browser_bin",
        "BENCH_ARDIA_BIN": "ardia_bin",
        "BENCH_EGOLITE_BIN": "egolite_bin",
    }
    for env_key, field_name in contender_map.items():
        if effective_env.get(env_key):
            env_overrides["contenders"][field_name] = effective_env[env_key]

    if effective_env.get("BENCH_BROWSER_USE_BIN"):
        env_overrides["contenders"]["browser_use_command"] = [
            effective_env["BENCH_BROWSER_USE_BIN"],
            "--cli-mcp",
        ]

    if effective_env.get("CRA_BENCH_CHROMIUM_BIN"):
        env_overrides["contenders"]["chrome_executable"] = effective_env["CRA_BENCH_CHROMIUM_BIN"]

    if effective_env.get("BENCH_HARNESS_MODE"):
        env_overrides["runtime"]["harness_mode"] = effective_env["BENCH_HARNESS_MODE"]
    if effective_env.get("BENCH_SANDBOX_ROOT"):
        env_overrides["runtime"]["sandbox_root"] = effective_env["BENCH_SANDBOX_ROOT"]
    if effective_env.get("BENCH_RESULTS_DIR"):
        env_overrides["runtime"]["results_dir"] = effective_env["BENCH_RESULTS_DIR"]

    if "CRA_BENCH_MAX_WORKERS" in effective_env and effective_env["CRA_BENCH_MAX_WORKERS"] != "":
        env_overrides["runtime"]["max_workers"] = parse_max_workers(
            effective_env["CRA_BENCH_MAX_WORKERS"]
        )

    if "CRA_BENCH_FAMILY_CAPS" in effective_env and effective_env["CRA_BENCH_FAMILY_CAPS"] != "":
        parsed_caps = parse_family_caps(effective_env["CRA_BENCH_FAMILY_CAPS"])
        env_overrides["runtime"]["family_caps"] = parsed_caps
        env_overrides["runtime"]["max_family_slots"] = (
            dict(parsed_caps) if parsed_caps is not None else None
        )

    if "CRA_BENCH_BACKPRESSURE" in effective_env and effective_env["CRA_BENCH_BACKPRESSURE"] != "":
        bp_raw = effective_env["CRA_BENCH_BACKPRESSURE"].strip().lower()
        if bp_raw in {"1", "true", "yes", "on"}:
            env_overrides["runtime"]["backpressure_enabled"] = True
        elif bp_raw in {"0", "false", "no", "off"}:
            env_overrides["runtime"]["backpressure_enabled"] = False
        else:
            raise ValueError(
                f"Invalid CRA_BENCH_BACKPRESSURE value '{effective_env['CRA_BENCH_BACKPRESSURE']}'. "
                "Expected 0/1 or true/false."
            )

    bp_float_env_map = {
        "CRA_BENCH_PAUSE_MEM_FREE_PCT": "pause_mem_free_pct",
        "CRA_BENCH_RESUME_MEM_FREE_PCT": "resume_mem_free_pct",
        "CRA_BENCH_PAUSE_SWAP_RATE_MB_S": "pause_swap_rate_mb_s",
        "CRA_BENCH_PAUSE_COMPRESSED_RATIO": "pause_compressed_ratio",
        "CRA_BENCH_CPU_LOAD_PER_CORE_GUARD": "cpu_load_per_core_guard",
        "CRA_BENCH_DRAIN_PROBE_HOLD_S": "drain_probe_hold_s",
    }
    for env_key, field_name in bp_float_env_map.items():
        if effective_env.get(env_key):
            env_overrides["runtime"][field_name] = float(effective_env[env_key])

    raw_unsandboxed = effective_env.get("CRA_BENCH_ALLOW_UNSANDBOXED")
    if raw_unsandboxed is not None and raw_unsandboxed != "":
        env_overrides["runtime"]["allow_unsandboxed"] = raw_unsandboxed.strip().lower() in _TRUTHY_ENV

    raw_allow_sys_chrome = effective_env.get("CRA_BENCH_ALLOW_SYSTEM_CHROME")
    if raw_allow_sys_chrome is not None and raw_allow_sys_chrome != "":
        if raw_allow_sys_chrome.strip().lower() in _TRUTHY_ENV:
            env_overrides["runtime"]["strict_chromium"] = False

    cleaned_overrides = {k: v for k, v in env_overrides.items() if v}
    merged = _deep_merge(data, cleaned_overrides)

    raw_inc_exp = effective_env.get("CRA_BENCH_INCLUDE_EXPERIMENTAL") or effective_env.get(
        "BENCH_INCLUDE_EXPERIMENTAL"
    )
    if raw_inc_exp is not None and raw_inc_exp != "":
        merged["include_experimental"] = raw_inc_exp.strip().lower() in _TRUTHY_ENV

    if "family_caps" in env_overrides["runtime"]:
        rt_merged = merged.setdefault("runtime", {})
        if isinstance(rt_merged, dict):
            rt_merged["family_caps"] = env_overrides["runtime"]["family_caps"]
            rt_merged["max_family_slots"] = env_overrides["runtime"]["max_family_slots"]
    return BenchConfig.model_validate(merged)


def write_isolated_pi_agent_dir(agent_dir: Path, llm: LLMConfig) -> Path:
    """Create a per-run ephemeral PI_CODING_AGENT_DIR with only the run's model config."""
    agent_dir.mkdir(parents=True, exist_ok=True)
    models_payload = llm.to_pi_models_json()
    (agent_dir / "models.json").write_text(
        json.dumps(models_payload, indent=2) + "\n",
        encoding="utf-8",
    )
    auth_payload = {
        llm.provider_id: {
            "type": "api_key",
            "key": llm.api_key or "local-bench-key",
        }
    }
    (agent_dir / "auth.json").write_text(
        json.dumps(auth_payload, indent=2) + "\n",
        encoding="utf-8",
    )
    settings_payload = {
        "defaultProvider": llm.provider_id,
        "defaultModel": llm.model_id,
        "defaultThinkingLevel": llm.thinking_level,
        "quietStartup": True,
        "hideThinkingBlock": False,
    }
    (agent_dir / "settings.json").write_text(
        json.dumps(settings_payload, indent=2) + "\n",
        encoding="utf-8",
    )
    return agent_dir


def redact_sensitive(text: str, secrets: list[str] | None = None) -> str:
    """Scrub configured API keys and common bearer/key patterns before logging."""
    redacted = text
    for secret in secrets or []:
        if secret:
            redacted = redacted.replace(secret, "[REDACTED]")
    redacted = re.sub(r"sk-[A-Za-z0-9_-]{12,}", "[REDACTED_KEY]", redacted)
    redacted = re.sub(r"(Bearer\s+)[A-Za-z0-9._-]{8,}", r"\1[REDACTED]", redacted)
    return redacted
