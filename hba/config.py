"""Typed configuration for the agent.

All settings can be provided programmatically or through environment variables
prefixed with ``HBA_`` (see ``.env.example``). Nothing is read at import time,
so tests and library users can build configs explicitly.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from hba.errors import ConfigError

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(f"HBA_{name}")
    return default if value is None or value == "" else value


def _env_json(name: str):
    """An HBA_-prefixed JSON value, or a path to a JSON file, or None."""
    raw = os.getenv(f"HBA_{name}")
    if not raw or not raw.strip():
        return None
    raw = raw.strip()
    if raw.startswith("{"):
        return json.loads(raw)
    return raw


def _load_schema(value):
    """A schema dict, a path to one, or None."""
    if value is None or isinstance(value, dict):
        return value
    return json.loads(Path(value).read_text(encoding="utf-8"))


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name)
    if raw is None:
        return default
    low = raw.strip().lower()
    if low in _TRUE:
        return True
    if low in _FALSE:
        return False
    raise ConfigError(f"HBA_{name} must be a boolean, got {raw!r}")


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"HBA_{name} must be an integer, got {raw!r}") from exc


def _env_list(name: str) -> list[str]:
    raw = _env(name)
    if not raw:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


@dataclass
class BrowserConfig:
    """Browser process, context and stealth settings."""

    headless: bool = True
    browser_type: str = "chromium"  # chromium | firefox | webkit
    channel: str | None = None  # e.g. "chrome" to use a real Chrome install
    viewport_width: int = 1440
    viewport_height: int = 900
    locale: str = "en-US"
    timezone: str = "America/New_York"
    user_agent: str | None = None
    storage_state: Path | None = None  # cookies/localStorage persisted across runs

    navigation_timeout_ms: int = 30_000
    action_timeout_ms: int = 10_000
    navigation_wait_until: str = "domcontentloaded"

    # Anti-detection
    stealth: bool = True
    humanize: bool = True  # bezier mouse paths + keystroke jitter via CDP
    proxy: str | None = None
    proxy_pool: list[str] = field(default_factory=list)
    proxy_health_check_url: str = "https://api.ipify.org"
    proxy_health_check_interval_s: int = 300

    # Virtual display for headed runs on a server
    use_xvfb: bool = False
    xvfb_display: str = ":99"
    xvfb_width: int = 1440
    xvfb_height: int = 900

    # OS-level input (requires pyautogui + a display). Off by default: CDP input
    # is more reliable and still passes actionability checks.
    use_os_input: bool = False

    # Set-of-marks overlay for vision models
    set_of_marks: bool = True
    max_marks: int = 60

    # Network capture (JSON responses)
    capture_network: bool = True
    network_log_size: int = 50
    network_max_body_bytes: int = 512_000

    screenshots_dir: Path = Path("./screenshots")
    screenshot_on_step: bool = False
    # JPEG quality for per-step screenshots sent to a vision model.
    screenshot_quality: int = 70
    # How to answer alert/confirm/prompt dialogs: "dismiss" (safe default) or
    # "accept". The outcome is recorded in the next snapshot either way.
    dialog_policy: str = "dismiss"

    def __post_init__(self) -> None:
        if self.browser_type not in {"chromium", "firefox", "webkit"}:
            raise ConfigError(f"Unsupported browser_type {self.browser_type!r}")
        if self.use_xvfb and self.headless:
            # Xvfb only matters for headed runs; silently allowing it hides a
            # misconfiguration that costs a process per run.
            raise ConfigError("use_xvfb=True requires headless=False")
        if self.proxy and self.proxy_pool:
            raise ConfigError("Set either proxy or proxy_pool, not both")
        if self.dialog_policy not in {"dismiss", "accept"}:
            raise ConfigError("dialog_policy must be 'dismiss' or 'accept'")
        if isinstance(self.storage_state, str):
            self.storage_state = Path(self.storage_state)
        if isinstance(self.screenshots_dir, str):
            self.screenshots_dir = Path(self.screenshots_dir)

    @classmethod
    def from_env(cls) -> BrowserConfig:
        return cls(
            headless=_env_bool("HEADLESS", True),
            browser_type=_env("BROWSER_TYPE", "chromium") or "chromium",
            channel=_env("BROWSER_CHANNEL"),
            viewport_width=_env_int("VIEWPORT_WIDTH", 1440),
            viewport_height=_env_int("VIEWPORT_HEIGHT", 900),
            locale=_env("LOCALE", "en-US") or "en-US",
            timezone=_env("TIMEZONE", "America/New_York") or "America/New_York",
            user_agent=_env("USER_AGENT"),
            storage_state=Path(_env("STORAGE_STATE")) if _env("STORAGE_STATE") else None,
            navigation_timeout_ms=_env_int("NAV_TIMEOUT_MS", 30_000),
            action_timeout_ms=_env_int("ACTION_TIMEOUT_MS", 10_000),
            stealth=_env_bool("STEALTH", True),
            humanize=_env_bool("HUMANIZE", True),
            proxy=_env("PROXY"),
            proxy_pool=_env_list("PROXY_POOL"),
            use_xvfb=_env_bool("USE_XVFB", False),
            use_os_input=_env_bool("USE_OS_INPUT", False),
            set_of_marks=_env_bool("SET_OF_MARKS", True),
            capture_network=_env_bool("CAPTURE_NETWORK", True),
            screenshots_dir=Path(_env("SCREENSHOTS_DIR", "./screenshots") or "./screenshots"),
            screenshot_on_step=_env_bool("SCREENSHOT_ON_STEP", False),
            screenshot_quality=_env_int("SCREENSHOT_QUALITY", 70),
            dialog_policy=_env("DIALOG_POLICY", "dismiss") or "dismiss",
        )


@dataclass
class BrainConfig:
    """Language model settings. Any OpenAI-compatible endpoint works."""

    model: str = "gpt-5-nano"
    api_key: str | None = None
    base_url: str | None = None
    temperature: float = 0.2
    max_tokens: int = 2048
    timeout_s: float = 120.0
    max_retries: int = 3
    # None = auto-detect from the endpoint's /models catalog.
    supports_vision: bool | None = None
    reasoning_effort: str | None = None  # forwarded for OpenAI-family models
    organization: str | None = None  # OpenAI org id
    project: str | None = None  # OpenAI project id
    fallback_models: list[str] = field(default_factory=list)  # tried in order if the primary fails

    @classmethod
    def from_env(cls) -> BrainConfig:
        key = _env("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")
        base = _env("LLM_BASE_URL") or os.getenv("OPENAI_API_BASE")
        raw_vision = (_env("LLM_VISION", "auto") or "auto").strip().lower()
        if raw_vision in {"auto", ""}:
            vision: bool | None = None
        elif raw_vision in _TRUE:
            vision = True
        elif raw_vision in _FALSE:
            vision = False
        else:
            raise ConfigError(f"HBA_LLM_VISION must be auto/true/false, got {raw_vision!r}")
        fallbacks = [m.strip() for m in (_env("LLM_FALLBACK_MODELS", "") or "").split(",") if m.strip()]
        return cls(
            model=_env("LLM_MODEL", "gpt-5-nano") or "gpt-5-nano",
            fallback_models=fallbacks,
            api_key=key,
            base_url=base,
            temperature=float(_env("LLM_TEMPERATURE", "0.2") or "0.2"),
            max_tokens=_env_int("LLM_MAX_TOKENS", 2048),
            timeout_s=float(_env("LLM_TIMEOUT_S", "120") or "120"),
            max_retries=_env_int("LLM_MAX_RETRIES", 3),
            supports_vision=vision,
            reasoning_effort=_env("LLM_REASONING_EFFORT"),
            organization=_env("LLM_ORGANIZATION"),
            project=_env("LLM_PROJECT"),
        )


@dataclass
class MemoryConfig:
    """Where episodic memory, facts and learned skills live."""

    db_path: Path = Path("./.hba/memory.db")
    skills_dir: Path = Path("./skills")
    runs_dir: Path = Path("./runs")

    def __post_init__(self) -> None:
        if isinstance(self.db_path, str):
            self.db_path = Path(self.db_path)
        if isinstance(self.skills_dir, str):
            self.skills_dir = Path(self.skills_dir)
        if isinstance(self.runs_dir, str):
            self.runs_dir = Path(self.runs_dir)

    @classmethod
    def from_env(cls) -> MemoryConfig:
        return cls(
            db_path=Path(_env("MEMORY_DB", "./.hba/memory.db") or "./.hba/memory.db"),
            skills_dir=Path(_env("SKILLS_DIR", "./skills") or "./skills"),
            runs_dir=Path(_env("RUNS_DIR", "./runs") or "./runs"),
        )


@dataclass
class SafetyConfig:
    """Guard rails applied to every action."""

    allowed_domains: list[str] = field(default_factory=list)  # empty = allow all public sites
    blocked_domains: list[str] = field(default_factory=list)
    block_private_networks: bool = True  # localhost/10.x/192.168.x are opt-in
    confirm_tools: list[str] = field(default_factory=lambda: ["run_js", "upload_file"])
    max_actions_per_minute: int = 120
    redact_field_types: tuple[str, ...] = ("password",)

    @classmethod
    def from_env(cls) -> SafetyConfig:
        return cls(
            allowed_domains=_env_list("ALLOWED_DOMAINS"),
            blocked_domains=_env_list("BLOCKED_DOMAINS"),
            block_private_networks=_env_bool("BLOCK_PRIVATE_NETWORKS", True),
            confirm_tools=_env_list("CONFIRM_TOOLS") or ["run_js", "upload_file"],
            max_actions_per_minute=_env_int("MAX_ACTIONS_PER_MINUTE", 120),
        )


@dataclass
class AgentConfig:
    """Loop budgets and behaviour."""

    max_steps: int = 30
    max_runtime_s: int = 900
    retries_per_step: int = 1
    max_consecutive_errors: int = 3
    snapshot_max_elements: int = 150
    history_max_chars: int = 24_000
    max_snapshot_chars: int = 12_000
    include_page_text_chars: int = 1_500
    screenshot_every_step: bool = False
    auto_use_skills: bool = True  # inject relevant skills into the system prompt
    diff_snapshots: bool = True  # send only changed elements after the first step
    result_schema: dict | None = None  # optional JSON schema for finish(data=...)
    approval_policy: dict | str | None = None  # inline rules or path to a JSON policy
    secrets_provider: str | None = "env"  # env|file|1password|vault|aws, None to disable
    secrets_file: Path | None = None
    secrets_prefix: str = ""

    # Admin-controlled instructions. File wins over inline text; "append" keeps
    # the agent mechanics, "override" replaces them entirely.
    system_prompt: str | None = None
    system_prompt_file: Path | None = None
    prompt_mode: str = "append"

    browser: BrowserConfig = field(default_factory=BrowserConfig)
    brain: BrainConfig = field(default_factory=BrainConfig)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
    safety: SafetyConfig = field(default_factory=SafetyConfig)
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> AgentConfig:
        prompt_file = _env("SYSTEM_PROMPT_FILE")
        prompt_mode = (_env("PROMPT_MODE", "append") or "append").strip().lower()
        if prompt_mode not in {"append", "override"}:
            raise ConfigError(f"HBA_PROMPT_MODE must be append or override, got {prompt_mode!r}")
        return cls(
            max_steps=_env_int("MAX_STEPS", 30),
            max_runtime_s=_env_int("MAX_RUNTIME_S", 900),
            retries_per_step=_env_int("RETRIES_PER_STEP", 1),
            snapshot_max_elements=_env_int("SNAPSHOT_MAX_ELEMENTS", 150),
            screenshot_every_step=_env_bool("SCREENSHOT_EVERY_STEP", False),
            diff_snapshots=_env_bool("DIFF_SNAPSHOTS", True),
            approval_policy=_env_json("APPROVAL_POLICY"),
            result_schema=_load_schema(_env_json("RESULT_SCHEMA")),
            secrets_provider=_env("SECRETS_PROVIDER", "env") or None,
            secrets_file=Path(_env("SECRETS_FILE")) if _env("SECRETS_FILE") else None,
            secrets_prefix=_env("SECRETS_PREFIX", "") or "",
            system_prompt=_env("SYSTEM_PROMPT"),
            system_prompt_file=Path(prompt_file) if prompt_file else None,
            prompt_mode=prompt_mode,
            browser=BrowserConfig.from_env(),
            brain=BrainConfig.from_env(),
            memory=MemoryConfig.from_env(),
            safety=SafetyConfig.from_env(),
            log_level=_env("LOG_LEVEL", "INFO") or "INFO",
        )

    def with_overrides(self, **kwargs: Any) -> AgentConfig:
        """Return a copy with top-level fields replaced (handy in tests)."""
        return replace(self, **kwargs)
