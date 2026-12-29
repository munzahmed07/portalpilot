"""Environment-based configuration. Nothing secret is hard-coded."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env(name: str, default: str) -> str:
    return os.getenv(name, default)


@dataclass(frozen=True)
class Settings:
    portal_url: str = field(default_factory=lambda: _env("PORTAL_URL", "http://127.0.0.1:8100"))
    portal_user: str = field(default_factory=lambda: _env("PORTAL_USER", "demo"))
    portal_password: str = field(default_factory=lambda: _env("PORTAL_PASSWORD", "demo"))
    chrome_path: str | None = field(default_factory=lambda: os.getenv("PP_CHROME_PATH") or None)
    headless: bool = field(default_factory=lambda: _env("PP_HEADLESS", "1") == "1")
    # Timeouts in milliseconds
    step_timeout_ms: int = field(default_factory=lambda: int(_env("PP_STEP_TIMEOUT_MS", "2000")))
    submit_timeout_ms: int = field(default_factory=lambda: int(_env("PP_SUBMIT_TIMEOUT_MS", "3000")))
    # Retry policy: at most this many submit attempts per entry (only after read-back says "absent")
    max_submit_attempts: int = field(default_factory=lambda: int(_env("PP_MAX_SUBMIT_ATTEMPTS", "2")))
    # LLM
    llm_provider: str = field(default_factory=lambda: _env("PP_LLM_PROVIDER", "offline"))
    llm_model: str = field(default_factory=lambda: _env("PP_LLM_MODEL", "gemini-3.5-flash-lite"))
    # Budgets per entry
    max_llm_calls: int = field(default_factory=lambda: int(_env("PP_MAX_LLM_CALLS", "4")))
    max_steps: int = field(default_factory=lambda: int(_env("PP_MAX_STEPS", "40")))
    # Approval tokens
    approval_secret: str = field(default_factory=lambda: _env("PP_APPROVAL_SECRET", "dev-only-secret-change-me"))
    approval_ttl_s: int = field(default_factory=lambda: int(_env("PP_APPROVAL_TTL_S", "900")))
    # Local state
    state_db: str = field(default_factory=lambda: _env("PP_STATE_DB", "data/pilot_state.db"))
    trace_dir: str = field(default_factory=lambda: _env("PP_TRACE_DIR", "data/traces"))


def get_settings() -> Settings:
    return Settings()
