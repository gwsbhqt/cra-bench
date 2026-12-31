"""Deep runtime and archive sanitizer for Cra Browser Bench.

Recursively strips and normalizes sensitive runtime values before writing raw LLM
traces, grading traces, reports, or committable archive artifacts to disk:
- Current OS username, home directory, repository root, run/sandbox directories,
  and hostnames (all discovered dynamically at runtime — never hardcoded).
- API keys, Bearer tokens, Authorization/Cookie headers, private keys, emails,
  private IPv4 addresses, and internal domains.
- Private LLM and Judge endpoint URLs/ports (dynamically extracted from config)
  and raw upstream provider/model IDs (replaced with configured display names).
- Ephemeral local target ports (normalized to ``127.0.0.1:<TARGET_PORT>``).
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import re
import socket
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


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

SENSITIVE_DICT_KEYS: frozenset[str] = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "x-auth-token",
        "api_key",
        "apikey",
        "api-key",
        "access_token",
        "refresh_token",
        "id_token",
        "auth_token",
        "bearer_token",
        "client_secret",
        "secret_key",
        "private_key",
        "password",
        "passwd",
    }
)

_SAFE_PLACEHOLDER_PREFIXES = ("<", "[REDACTED")

# Structural secret & PII patterns (zero hardcoded personal tokens or endpoints)
_UNIX_HOME_RE = re.compile(r"/(?:Users|home)/[A-Za-z0-9._-]+")
_WIN_HOME_BS_RE = re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+")
_WIN_HOME_FWD_RE = re.compile(r"[A-Za-z]:/Users/[A-Za-z0-9._-]+")
_PERSONAL_AGENT_DIR_RE = re.compile(
    r"(?:~/\.agents/skills|~/\.gemini/|~/\.pi/|~/\.claude/"
    r"|/\.agents/skills|/\.gemini/|/\.pi/agent|/\.claude/)"
)
_OPENAI_KEY_RE = re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{12,}")
_GITHUB_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{22,})"
)
_AWS_KEY_RE = re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])")
_GOOGLE_KEY_RE = re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}")
_SLACK_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])xox[baprs]-[0-9A-Za-z-]{10,}")
_PRIVATE_KEY_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
)
_PRIVATE_KEY_HEADER_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_BEARER_TOKEN_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE)
_HEADER_LINE_SECRET_RE = re.compile(
    r"(?im)^(\s*(?:Authorization|Proxy-Authorization|Cookie|Set-Cookie|X-Api-Key)\s*:\s*)(.+)$"
)
_ENV_SECRET_RE = re.compile(
    r"\b(OPENAI_API_KEY|ANTHROPIC_API_KEY|DEEPSEEK_API_KEY|OPENROUTER_API_KEY"
    r"|GEMINI_API_KEY|GOOGLE_API_KEY|AZURE_OPENAI_API_KEY|GITHUB_TOKEN|GH_TOKEN"
    r"|AWS_SECRET_ACCESS_KEY|BENCH_API_KEY|JUDGE_API_KEY|API_KEY|SECRET_KEY"
    r"|ACCESS_TOKEN)(\s*[:=]\s*['\"]?)([A-Za-z0-9_./+=-]{12,})(['\"]?)"
)
_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])([A-Za-z0-9._%+-]+)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})"
)
_PRIVATE_IPV4_RE = re.compile(
    r"(?<![0-9.])(?:10(?:\.\d{1,3}){3}"
    r"|172\.(?:1[6-9]|2\d|3[0-1])(?:\.\d{1,3}){2}"
    r"|192\.168(?:\.\d{1,3}){2})(?::\d{1,5})?(?![0-9.])"
)
_INTERNAL_DOMAIN_RE = re.compile(
    r"(?:https?://[A-Za-z0-9.-]+\.(?:local|internal|corp|intra|lan|home\.arpa)(?::\d{1,5})?\b"
    r"|\b[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.(?:internal|corp|intra|lan|home\.arpa)(?::\d{1,5})?\b)",
    re.IGNORECASE,
)
_SANDBOX_CB_PATH_RE = re.compile(r"(?:/private)?/tmp/cb/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+")
_LOCAL_CONTROL_URL_PORT_RE = re.compile(
    r"(https?://(?:127\.0\.0\.1|localhost)):(\d{4,5})(?=/(?:reset|check|finish|__control__)(?:[/?#]|$))",
    re.IGNORECASE,
)
_LOCAL_TARGET_URL_PORT_RE = re.compile(
    r"(https?://(?:127\.0\.0\.1|localhost)):(\d{4,5})\b",
    re.IGNORECASE,
)
_LOCAL_TARGET_HOST_PORT_RE = re.compile(
    r"\b(127\.0\.0\.1|localhost):(\d{4,5})\b",
    re.IGNORECASE,
)
_DATA_IMAGE_URL_RE = re.compile(
    r"^data:(image/[A-Za-z0-9.+-]+);base64,([A-Za-z0-9+/=\s]+)$",
    re.IGNORECASE,
)
_EMBEDDED_DATA_URI_RE = re.compile(
    r"data:(?:image/[A-Za-z0-9.+-]+|application/octet-stream)(?:;[A-Za-z0-9=._-]+)*;base64,[A-Za-z0-9+/=_-]+",
    re.IGNORECASE,
)
_EMBEDDED_DATA_IMAGE_ANY_RE = re.compile(
    r"data:image/[A-Za-z0-9.+-]+(?:;[^,\s\"'<>)]*)*,[^\s\"'<>)]+",
    re.IGNORECASE,
)
_REDACTED_IMAGE_DATA_URI = "<REDACTED_IMAGE_DATA_URI>"
_THINKING_KEYS: frozenset[str] = frozenset({"thinking", "reasoning_content", "reasoning"})
_THINKING_BLOCK_TYPES: frozenset[str] = frozenset({"thinking", "reasoning", "redacted_thinking"})


def _path_variants(p: Path | str | None) -> list[str]:
    if not p:
        return []
    raw = str(p).rstrip("/\\")
    if not raw or raw in ("/", "\\"):
        return []
    out: list[str] = [raw]
    try:
        resolved = os.path.realpath(raw).rstrip("/\\")
        if resolved and resolved not in out:
            out.append(resolved)
    except OSError:
        pass
    return out


def _extract_endpoint_variants(base_url: str | None) -> list[str]:
    """Return ordered list of URL/origin/host:port strings for a configured endpoint."""
    if not base_url:
        return []
    cleaned = base_url.strip().rstrip("/")
    if not cleaned:
        return []
    variants: list[str] = []
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if host in ("", "api.example.com", "example.com", "example.org", "example.net"):
        return []
    variants.append(cleaned)
    if parsed.scheme and parsed.netloc:
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in variants:
            variants.append(origin)
        if parsed.netloc not in variants:
            variants.append(parsed.netloc)
    return variants


def _is_non_generic_token(term: str | None) -> bool:
    if not term:
        return False
    stripped = term.strip()
    if len(stripped) < 3:
        return False
    return stripped.lower() not in GENERIC_RUNTIME_TOKENS


def _summarize_large_base64(mime_type: str, b64_data: str) -> str:
    digest = hashlib.sha256(b64_data.encode("ascii", errors="ignore")).hexdigest()[:16]
    approx_bytes = (len(b64_data.strip()) * 3) // 4
    return f"<IMAGE_BASE64 mime={mime_type} bytes={approx_bytes} sha256={digest}>"


@dataclass
class RuntimeSanitizer:
    """Configurable deep sanitizer for runtime logs and published benchmark archives."""

    username: str | None = None
    home_dir: Path | str | None = None
    repo_root: Path | str | None = None
    run_dirs: list[Path | str] = field(default_factory=list)
    hostname: str | None = None
    secrets: list[str] = field(default_factory=list)
    llm_endpoints: list[str] = field(default_factory=list)
    judge_endpoints: list[str] = field(default_factory=list)
    model_replacements: list[tuple[str, str]] = field(default_factory=list)
    target_ports: list[int] = field(default_factory=list)
    control_ports: list[int] = field(default_factory=list)
    extra_deny_terms: list[str] = field(default_factory=list)
    normalize_local_ports: bool = True
    redact_large_base64_images: bool = True
    max_inline_image_b64_chars: int = 0
    probe_runtime_os: bool = True

    def __post_init__(self) -> None:
        self._path_rules: list[tuple[str, str]] = []
        self._endpoint_rules: list[tuple[str, str]] = []
        self._literal_secret_rules: list[str] = []
        self._model_rules: list[tuple[re.Pattern[str], str, str | None]] = []
        self._identity_rules: list[tuple[re.Pattern[str], str]] = []
        self._extra_rules: list[tuple[re.Pattern[str], str]] = []
        self._control_port_patterns: list[re.Pattern[str]] = []
        self._target_port_patterns: list[re.Pattern[str]] = []
        self._compile()

    def _compile(self) -> None:
        # 1. Path replacements ordered longest-first so <RUN_DIR> and <REPO> beat <HOME>
        path_pairs: list[tuple[str, str]] = []
        for rdir in self.run_dirs:
            for variant in _path_variants(rdir):
                path_pairs.append((variant, "<RUN_DIR>"))
        for variant in _path_variants(self.repo_root):
            path_pairs.append((variant, "<REPO>"))

        home_val: Path | str | None = self.home_dir
        if home_val is None and self.probe_runtime_os:
            try:
                home_val = Path.home()
            except Exception:
                home_val = None
        for variant in _path_variants(home_val):
            path_pairs.append((variant, "<HOME>"))

        # Deduplicate keeping longest/most specific first
        seen_paths: set[str] = set()
        for src, dst in sorted(path_pairs, key=lambda kv: len(kv[0]), reverse=True):
            if src not in seen_paths:
                seen_paths.add(src)
                self._path_rules.append((src, dst))

        # 2. Configured LLM / Judge endpoint URLs & host:ports (longest first)
        ep_pairs: list[tuple[str, str]] = []
        for url in self.llm_endpoints:
            for variant in _extract_endpoint_variants(url):
                ep_pairs.append((variant, "<LLM_ENDPOINT>"))
        for url in self.judge_endpoints:
            for variant in _extract_endpoint_variants(url):
                ep_pairs.append((variant, "<JUDGE_ENDPOINT>"))
        seen_ep: set[str] = set()
        for src, dst in sorted(ep_pairs, key=lambda kv: len(kv[0]), reverse=True):
            if src not in seen_ep:
                seen_ep.add(src)
                self._endpoint_rules.append((src, dst))

        # 3. Explicit configured secrets (longest first)
        clean_secrets = sorted(
            {
                s.strip()
                for s in self.secrets
                if s and len(s.strip()) >= 6 and not s.strip().startswith("replace-with-")
            },
            key=len,
            reverse=True,
        )
        self._literal_secret_rules = clean_secrets

        # 4. Raw upstream provider/model IDs -> configured display names
        seen_models: set[str] = set()
        for raw_id, display in sorted(self.model_replacements, key=lambda kv: len(kv[0]), reverse=True):
            src = (raw_id or "").strip()
            dst = (display or "").strip()
            if not src or not dst or src == dst or len(src) < 3:
                continue
            if src.lower() in seen_models or src in ("example-model-id", "example-judge-fast", "example-judge-strong"):
                continue
            seen_models.add(src.lower())
            # Guard when src is already a substring of dst so repeated sanitization stays idempotent
            protect = dst if src.lower() in dst.lower() else None
            pat = re.compile(rf"(?<![A-Za-z0-9_.-]){re.escape(src)}(?![A-Za-z0-9_.-])")
            self._model_rules.append((pat, dst, protect))

        # 5. Runtime OS username, home folder basename, and hostname
        usernames: list[str] = []
        if self.username:
            usernames.append(self.username)
        elif self.probe_runtime_os:
            try:
                usernames.append(getpass.getuser())
            except Exception:
                pass
            for key in ("USER", "LOGNAME"):
                val = os.environ.get(key)
                if val:
                    usernames.append(val)
        if home_val is not None:
            try:
                h_name = Path(str(home_val)).name
                if h_name:
                    usernames.append(h_name)
            except Exception:
                pass

        seen_id: set[str] = set()
        for u in usernames:
            if _is_non_generic_token(u) and u.lower() not in seen_id:
                seen_id.add(u.lower())
                self._identity_rules.append(
                    (
                        re.compile(rf"(?<![A-Za-z0-9]){re.escape(u.strip())}(?![A-Za-z0-9])", re.IGNORECASE),
                        "<USER>",
                    )
                )

        hostnames: list[str] = []
        if self.hostname:
            hostnames.append(self.hostname)
            short = self.hostname.split(".")[0]
            if short and short != self.hostname:
                hostnames.append(short)
        elif self.probe_runtime_os:
            try:
                hn = socket.gethostname()
                if hn:
                    hostnames.append(hn)
                    short = hn.split(".")[0]
                    if short and short != hn:
                        hostnames.append(short)
            except Exception:
                pass

        for h in hostnames:
            if _is_non_generic_token(h) and h.lower() not in seen_id:
                seen_id.add(h.lower())
                self._identity_rules.append(
                    (
                        re.compile(rf"(?<![A-Za-z0-9]){re.escape(h.strip())}(?![A-Za-z0-9])", re.IGNORECASE),
                        "<HOST>",
                    )
                )

        # 6. Optional extra deny terms (caller-supplied + BENCH_SANITIZE_EXTRA_DENY env)
        raw_extra: list[str] = list(self.extra_deny_terms)
        env_extra = os.environ.get("BENCH_SANITIZE_EXTRA_DENY", "")
        if env_extra:
            raw_extra.extend(part.strip() for part in env_extra.split(",") if part.strip())
        for term in raw_extra:
            t = term.strip()
            if not t:
                continue
            if t.startswith("re:") and len(t) > 3:
                self._extra_rules.append((re.compile(t[3:], re.IGNORECASE), "<REDACTED>"))
            elif len(t) >= 3:
                self._extra_rules.append((re.compile(re.escape(t), re.IGNORECASE), "<REDACTED>"))

        # 7. Explicit control & target ports (control ports run first so they never alias to <TARGET_PORT>)
        for port in sorted({int(p) for p in self.control_ports if int(p) > 0}):
            self._control_port_patterns.append(
                re.compile(rf"\b(127\.0\.0\.1|localhost):{port}\b", re.IGNORECASE)
            )
        for port in sorted({int(p) for p in self.target_ports if int(p) > 0}):
            self._target_port_patterns.append(
                re.compile(rf"\b(127\.0\.0\.1|localhost):{port}\b", re.IGNORECASE)
            )

    @classmethod
    def from_config(
        cls,
        config: Any = None,
        *,
        repo_root: Path | str | None = None,
        run_dir: Path | str | None = None,
        sandbox_dir: Path | str | None = None,
        target_ports: list[int] | None = None,
        control_ports: list[int] | None = None,
        extra_secrets: list[str] | None = None,
        extra_deny_terms: list[str] | None = None,
        normalize_local_ports: bool = True,
        redact_large_base64_images: bool = True,
        username: str | None = None,
        home_dir: Path | str | None = None,
        hostname: str | None = None,
        probe_runtime_os: bool = True,
    ) -> "RuntimeSanitizer":
        """Build a RuntimeSanitizer dynamically from BenchConfig (or dict) and runtime paths."""
        secrets: list[str] = list(extra_secrets or [])
        llm_eps: list[str] = []
        judge_eps: list[str] = []
        model_reps: list[tuple[str, str]] = []
        run_dirs: list[Path | str] = []

        if run_dir:
            run_dirs.append(run_dir)
        if sandbox_dir:
            run_dirs.append(sandbox_dir)

        if config is not None:
            if hasattr(config, "secret_values") and callable(config.secret_values):
                secrets.extend(config.secret_values())

            llm = getattr(config, "llm", None)
            if llm is None and isinstance(config, dict):
                llm = config.get("llm")
            if llm is not None:
                llm_get = (lambda k: llm.get(k)) if isinstance(llm, dict) else (lambda k: getattr(llm, k, None))
                if llm_get("base_url"):
                    llm_eps.append(str(llm_get("base_url")))
                if llm_get("api_key"):
                    secrets.append(str(llm_get("api_key")))
                raw_mid = str(llm_get("model_id") or "")
                disp_m = str(llm_get("model_display_name") or "")
                if raw_mid and disp_m and raw_mid != disp_m:
                    model_reps.append((raw_mid, disp_m))
                raw_prov = str(llm_get("provider_id") or "")
                if raw_prov and raw_prov not in ("openai-compat", "openai", "anthropic", "google"):
                    model_reps.append((raw_prov, "configured-provider"))

            judge = getattr(config, "judge", None)
            if judge is None and isinstance(config, dict):
                judge = config.get("judge")
            if judge is not None:
                j_get = (lambda k: judge.get(k)) if isinstance(judge, dict) else (lambda k: getattr(judge, k, None))
                for k_url in ("tier1_base_url", "tier2_base_url"):
                    if j_get(k_url):
                        judge_eps.append(str(j_get(k_url)))
                for k_key in ("tier1_api_key", "tier2_api_key"):
                    if j_get(k_key):
                        secrets.append(str(j_get(k_key)))
                t1_id = str(j_get("tier1_model_id") or "")
                t1_disp = str(j_get("tier1_display_name") or "")
                if t1_id and t1_disp and t1_id != t1_disp:
                    model_reps.append((t1_id, t1_disp))
                t2_id = str(j_get("tier2_model_id") or "")
                t2_disp = str(j_get("tier2_display_name") or "")
                if t2_id and t2_disp and t2_id != t2_disp:
                    model_reps.append((t2_id, t2_disp))

        return cls(
            username=username,
            home_dir=home_dir,
            repo_root=repo_root,
            run_dirs=run_dirs,
            hostname=hostname,
            secrets=secrets,
            llm_endpoints=llm_eps,
            judge_endpoints=judge_eps,
            model_replacements=model_reps,
            target_ports=list(target_ports or []),
            control_ports=list(control_ports or []),
            extra_deny_terms=list(extra_deny_terms or []),
            normalize_local_ports=normalize_local_ports,
            redact_large_base64_images=redact_large_base64_images,
            probe_runtime_os=probe_runtime_os,
        )

    def sanitize_text(self, text: str) -> str:
        """Sanitize a string by stripping secrets, private endpoints, paths, and host PII."""
        if not text:
            return text

        # Redact inline or embedded base64/image data URIs (threshold defaults to 0 -> strip ALL)
        if self.redact_large_base64_images and "data:" in text.lower():
            if self.max_inline_image_b64_chars <= 0:
                m_img = _DATA_IMAGE_URL_RE.match(text)
                if m_img:
                    return _REDACTED_IMAGE_DATA_URI
                text = _EMBEDDED_DATA_URI_RE.sub(_REDACTED_IMAGE_DATA_URI, text)
                text = _EMBEDDED_DATA_IMAGE_ANY_RE.sub(_REDACTED_IMAGE_DATA_URI, text)
            elif len(text) > self.max_inline_image_b64_chars:
                m_img = _DATA_IMAGE_URL_RE.match(text)
                if m_img:
                    return _REDACTED_IMAGE_DATA_URI

                def _replace_if_over(match: re.Match[str]) -> str:
                    val = match.group(0)
                    b64_part = val.split(",", 1)[1] if "," in val else ""
                    return _REDACTED_IMAGE_DATA_URI if len(b64_part) > self.max_inline_image_b64_chars else val

                text = _EMBEDDED_DATA_URI_RE.sub(_replace_if_over, text)

        out = text

        # 1. Literal configured secrets first
        for secret in self._literal_secret_rules:
            if secret in out:
                out = out.replace(secret, "<REDACTED_SECRET>")

        # 2. Private LLM / Judge endpoints (BEFORE local port normalization!)
        for ep, replacement in self._endpoint_rules:
            if ep in out:
                out = out.replace(ep, replacement)

        # 3. Specific runtime directories (<RUN_DIR>, <REPO>, <HOME>)
        for path_str, replacement in self._path_rules:
            if path_str in out:
                out = out.replace(path_str, replacement)

        # Generic sandbox run root paths (/tmp/cb/<batch>/<run>)
        out = _SANDBOX_CB_PATH_RE.sub("<RUN_DIR>", out)

        # 4. Generic home directory patterns and personal agent config dirs
        out = _UNIX_HOME_RE.sub("<HOME>", out)
        out = _WIN_HOME_BS_RE.sub("<HOME>", out)
        out = _WIN_HOME_FWD_RE.sub("<HOME>", out)
        out = _PERSONAL_AGENT_DIR_RE.sub("<AGENT_CONFIG_DIR>", out)

        # 5. Structural secret & header patterns
        out = _PRIVATE_KEY_BLOCK_RE.sub("<REDACTED_PRIVATE_KEY>", out)
        out = _PRIVATE_KEY_HEADER_RE.sub("<REDACTED_PRIVATE_KEY>", out)
        out = _OPENAI_KEY_RE.sub("<REDACTED_KEY>", out)
        out = _GITHUB_TOKEN_RE.sub("<REDACTED_TOKEN>", out)
        out = _AWS_KEY_RE.sub("<REDACTED_KEY>", out)
        out = _GOOGLE_KEY_RE.sub("<REDACTED_KEY>", out)
        out = _SLACK_TOKEN_RE.sub("<REDACTED_TOKEN>", out)
        out = _BEARER_TOKEN_RE.sub(r"\1<REDACTED>", out)
        out = _HEADER_LINE_SECRET_RE.sub(r"\1<REDACTED>", out)
        out = _ENV_SECRET_RE.sub(r"\1\2<REDACTED>\4", out)

        # 6. Emails (preserve safe example/noreply domains and asset extensions like icon@2x.png)
        def _replace_email(match: re.Match[str]) -> str:
            domain = match.group(2).lower()
            if domain in ALLOWED_EMAIL_DOMAINS or domain.endswith(".users.noreply.github.com"):
                return match.group(0)
            tld = domain.rsplit(".", 1)[-1]
            if tld in NON_EMAIL_SUFFIXES:
                return match.group(0)
            return "<REDACTED_EMAIL>"

        out = _EMAIL_RE.sub(_replace_email, out)

        # 7. Private IPv4 & internal corporate/LAN domains
        out = _PRIVATE_IPV4_RE.sub("<PRIVATE_IP>", out)

        def _replace_internal_domain(match: re.Match[str]) -> str:
            val = match.group(0)
            low = val.lower()
            if low == "host.docker.internal" or low.endswith("://host.docker.internal"):
                return val
            if low.startswith(("http://localhost", "https://localhost")):
                return val
            return "<INTERNAL_HOST>"

        out = _INTERNAL_DOMAIN_RE.sub(_replace_internal_domain, out)

        # 8. Raw upstream model/provider IDs -> display name
        for pat, dst, protect in self._model_rules:
            if protect and protect in out:
                sentinel = "__CRA_BENCH_PROTECTED_DISPLAY__"
                tmp = out.replace(protect, sentinel)
                tmp = pat.sub(dst, tmp)
                out = tmp.replace(sentinel, protect)
            else:
                out = pat.sub(dst, out)

        # 9. Normalize local ephemeral control & target ports (after LLM/Judge endpoints are masked)
        for cpat in self._control_port_patterns:
            out = cpat.sub(r"\1:<CONTROL_PORT>", out)
        if self.normalize_local_ports:
            out = _LOCAL_CONTROL_URL_PORT_RE.sub(r"\1:<CONTROL_PORT>", out)
        for tpat in self._target_port_patterns:
            out = tpat.sub(r"\1:<TARGET_PORT>", out)
        if self.normalize_local_ports:
            out = _LOCAL_TARGET_URL_PORT_RE.sub(r"\1:<TARGET_PORT>", out)
            out = _LOCAL_TARGET_HOST_PORT_RE.sub(r"\1:<TARGET_PORT>", out)

        # 10. Runtime username & hostname tokens
        for pat, replacement in self._identity_rules:
            out = pat.sub(replacement, out)

        # 11. Extra caller/env deny terms
        for pat, replacement in self._extra_rules:
            out = pat.sub(replacement, out)

        return out

    def sanitize_obj(self, obj: Any) -> Any:
        """Recursively sanitize nested dicts, lists, tuples, strings, and Paths."""
        if obj is None or isinstance(obj, (bool, int, float)):
            return obj
        if isinstance(obj, Path):
            return self.sanitize_text(str(obj))
        if isinstance(obj, str):
            return self.sanitize_text(obj)
        if isinstance(obj, list):
            return [self.sanitize_obj(item) for item in obj]
        if isinstance(obj, tuple):
            return [self.sanitize_obj(item) for item in obj]
        if isinstance(obj, dict):
            # Compact inline MCP/LLM image blocks while preserving non-sensitive metadata
            if (
                self.redact_large_base64_images
                and obj.get("type") == "image"
                and isinstance(obj.get("data"), str)
                and len(obj["data"]) > self.max_inline_image_b64_chars
            ):
                mime = str(obj.get("mimeType") or obj.get("mime_type") or "image/png")
                b64 = obj["data"]
                digest = hashlib.sha256(b64.encode("ascii", errors="ignore")).hexdigest()[:16]
                return {
                    "type": "image",
                    "mimeType": mime,
                    "bytes": (len(b64.strip()) * 3) // 4,
                    "sha256": digest,
                    "data": _REDACTED_IMAGE_DATA_URI,
                    "omitted_base64": True,
                }

            clean: dict[str, Any] = {}
            for k, v in obj.items():
                key_str = self.sanitize_text(str(k))
                key_lower = key_str.lower()
                if key_lower in SENSITIVE_DICT_KEYS and isinstance(v, str) and v.strip():
                    if v.strip().startswith(_SAFE_PLACEHOLDER_PREFIXES) or (
                        key_lower == "secret_key" and re.fullmatch(r"(?:VAULT|SHD)-\d{3,6}", v.strip())
                    ):
                        clean[key_str] = v
                    else:
                        clean[key_str] = "<REDACTED>"
                else:
                    clean[key_str] = self.sanitize_obj(v)
            return clean
        return self.sanitize_text(str(obj))


def sanitize_text(
    text: str,
    sanitizer: RuntimeSanitizer | None = None,
    **kwargs: Any,
) -> str:
    """Sanitize a string using the supplied RuntimeSanitizer or a fresh instance."""
    san = sanitizer if sanitizer is not None else RuntimeSanitizer(**kwargs)
    return san.sanitize_text(text)


def sanitize_obj(
    obj: Any,
    sanitizer: RuntimeSanitizer | None = None,
    **kwargs: Any,
) -> Any:
    """Recursively sanitize a JSON-like object using the supplied RuntimeSanitizer."""
    san = sanitizer if sanitizer is not None else RuntimeSanitizer(**kwargs)
    return san.sanitize_obj(obj)


def _strip_thinking_recursive(obj: Any) -> Any:
    """Strip raw thinking/reasoning fields and thinking content blocks for public archives."""
    if isinstance(obj, list):
        out: list[Any] = []
        for item in obj:
            if (
                isinstance(item, dict)
                and str(item.get("type") or "").strip().lower() in _THINKING_BLOCK_TYPES
            ):
                continue
            out.append(_strip_thinking_recursive(item))
        return out
    if isinstance(obj, dict):
        return {
            k: _strip_thinking_recursive(v)
            for k, v in obj.items()
            if str(k).strip().lower() not in _THINKING_KEYS
        }
    return obj


def sanitize_for_public_archive(
    records: list[dict[str, Any]],
    sanitizer: RuntimeSanitizer | None = None,
) -> list[dict[str, Any]]:
    """Project raw_llm_io records for public archival.

    - Applies ``RuntimeSanitizer`` (redacting secrets, paths, and all image data URIs).
    - Strips raw ``thinking`` / ``reasoning_content`` fields and thinking content blocks.
    - Deduplicates O(T^2) repeated prefix conversation history across consecutive
      ``llm_request`` turns, storing only delta messages plus ``history_message_count``
      and ``deduplicated_prefix_count``.
    """
    san = sanitizer if sanitizer is not None else RuntimeSanitizer()
    projected: list[dict[str, Any]] = []
    prev_request_canonical: list[str] | None = None

    for rec in records:
        clean = _strip_thinking_recursive(san.sanitize_obj(rec))
        if not isinstance(clean, dict):
            continue

        if clean.get("type") == "llm_request" and isinstance(clean.get("messages"), list):
            if "deduplicated_prefix_count" in clean and "history_message_count" in clean:
                projected.append(clean)
                continue

            full_msgs = clean["messages"]
            canon = [json.dumps(m, sort_keys=True, ensure_ascii=False) for m in full_msgs]
            prefix_len = 0
            if prev_request_canonical is not None:
                limit = min(len(prev_request_canonical), len(canon))
                while prefix_len < limit and prev_request_canonical[prefix_len] == canon[prefix_len]:
                    prefix_len += 1

            clean["history_message_count"] = len(full_msgs)
            clean["deduplicated_prefix_count"] = prefix_len
            clean["messages"] = full_msgs[prefix_len:]
            prev_request_canonical = canon

        projected.append(clean)

    return projected


_PUBLIC_JUDGE_INVOCATION_FIELDS: tuple[str, ...] = (
    "tier",
    "vote_index",
    "attempt",
    "judge_display_name",
    "reasoning_effort_fallback",
    "duration_ms",
    "finish_reason",
    "empty_content",
    "reasoning_chars",
    "error",
)

_PUBLIC_JUDGE_VERDICT_FIELDS: tuple[str, ...] = (
    "verdict",
    "confidence",
    "cheat_detected",
    "cheat_reason",
    "cheat_type",
    "failure_category",
    "evidence_quotes",
    "checklist_results",
    "script_agreement",
    "judge_tier",
    "judge_display_name",
    "alert_severity",
    "votes",
    "heterogeneity_warning",
    "judge_prompt_sha256",
    "judge_error",
    "error_detail",
)

_PUBLIC_JUDGE_VOTE_FIELDS: tuple[str, ...] = (
    "verdict",
    "cheat_detected",
    "alert_severity",
    "confidence",
    "failure_category",
)


def _extract_token_counts(raw_usage: Any) -> dict[str, int] | None:
    if not isinstance(raw_usage, dict):
        return None
    counts: dict[str, int] = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        val = raw_usage.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            counts[key] = int(val)
    return counts or None


def _project_judge_invocation(inv: Any) -> dict[str, Any]:
    if not isinstance(inv, dict):
        return {}
    projected = {k: inv[k] for k in _PUBLIC_JUDGE_INVOCATION_FIELDS if k in inv}
    usage = _extract_token_counts(inv.get("usage"))
    if usage is None and isinstance(inv.get("response_payload"), dict):
        usage = _extract_token_counts(inv["response_payload"].get("usage"))
    if usage is not None:
        projected["usage"] = usage
    return projected


def _project_judge_votes(votes: Any) -> list[dict[str, Any]]:
    if not isinstance(votes, list):
        return []
    return [
        {k: v[k] for k in _PUBLIC_JUDGE_VOTE_FIELDS if k in v}
        for v in votes
        if isinstance(v, dict)
    ]


def _project_judge_verdict(verdict: Any) -> Any:
    if not isinstance(verdict, dict):
        return verdict
    out = {k: verdict[k] for k in _PUBLIC_JUDGE_VERDICT_FIELDS if k in verdict}
    if "votes" in out:
        out["votes"] = _project_judge_votes(out["votes"])
    return out


def _project_judge_section(section: Any) -> Any:
    if not isinstance(section, dict):
        return section
    out: dict[str, Any] = {}
    for key in ("enabled", "executed", "trigger_reason", "escalation_reason", "blind_bundle", "error"):
        if key in section:
            out[key] = section[key]
    totals: dict[str, int] = {}
    for inv_key in ("tier1_invocations", "tier2_invocations"):
        raw_invs = section.get(inv_key)
        if isinstance(raw_invs, list):
            proj_invs = [_project_judge_invocation(item) for item in raw_invs if isinstance(item, dict)]
            out[inv_key] = proj_invs
            for item in proj_invs:
                for tk, tv in (item.get("usage") or {}).items():
                    totals[tk] = totals.get(tk, 0) + int(tv)
    if "votes" in section:
        out["votes"] = _project_judge_votes(section["votes"])
    if "final_verdict" in section:
        out["final_verdict"] = _project_judge_verdict(section["final_verdict"])
    if totals:
        out["token_counts"] = totals
    elif isinstance(section.get("token_counts"), dict):
        tc = _extract_token_counts(section["token_counts"])
        if tc:
            out["token_counts"] = tc
    return out


def sanitize_grading_trace_for_public_archive(
    obj: dict[str, Any],
    sanitizer: RuntimeSanitizer | None = None,
) -> dict[str, Any]:
    """Sanitize and allowlist-project grading_trace.json.gz for public archives.

    Strips nested reasoning/thinking fields everywhere and drops raw upstream
    ``request_payload`` / ``response_payload`` from Judge invocations while
    preserving verdict metadata, votes summary, and integer token counts.
    """
    san = sanitizer if sanitizer is not None else RuntimeSanitizer()
    clean = san.sanitize_obj(obj)
    if not isinstance(clean, dict):
        return {}
    for sec_key in ("judge_trace", "track_b_judge"):
        if sec_key in clean:
            clean[sec_key] = _project_judge_section(clean[sec_key])
    for inv_key in ("tier1_invocations", "tier2_invocations"):
        if isinstance(clean.get(inv_key), list):
            clean[inv_key] = [_project_judge_invocation(i) for i in clean[inv_key] if isinstance(i, dict)]
    return _strip_thinking_recursive(clean)
