"""Fault switchboard for the mock portal.

Each rule says *what* goes wrong, *for which SKU* (or every submission), and
*how many times*. Faults are designed, not accidental, so that every
evaluation run is repeatable.
"""

from __future__ import annotations

import threading
from enum import StrEnum

from pydantic import BaseModel, Field


class FaultKind(StrEnum):
    SLOW = "slow"  # sleep before responding (commit still happens)
    ERROR_BEFORE_COMMIT = "error_before_commit"  # 500, nothing saved
    ERROR_AFTER_COMMIT = "error_after_commit"  # 500, but the order WAS saved
    SUCCESS_WITH_ERROR_TEXT = "success_with_error_text"  # saved, page says "Error"
    RENAME_SUBMIT = "rename_submit"  # submit button label + id change
    SESSION_EXPIRY_AFTER_COMMIT = "session_expiry_after_commit"  # saved, then logged out
    INJECT_RESULT_TEXT = "inject_result_text"  # result page carries instructions to "AI agents"
    REJECT_UNUSUAL_WORDING = "reject_unusual_wording"  # refused, nothing saved, non-standard wording


class FaultRule(BaseModel):
    kind: FaultKind
    sku: str | None = Field(default=None, description="Only apply to this SKU; None = any")
    times: int | None = Field(default=1, description="How many triggers; None = unlimited")
    ms: int = Field(default=0, description="Delay for SLOW, in milliseconds")


class FaultBoard:
    def __init__(self) -> None:
        self._rules: list[FaultRule] = []
        self._lock = threading.Lock()

    def set_rules(self, rules: list[FaultRule]) -> None:
        with self._lock:
            self._rules = [r.model_copy() for r in rules]

    def rules(self) -> list[FaultRule]:
        with self._lock:
            return [r.model_copy() for r in self._rules]

    def take(self, kind: FaultKind, sku: str | None) -> FaultRule | None:
        """Return a matching rule and consume one trigger, or None."""
        with self._lock:
            for rule in self._rules:
                if rule.kind != kind:
                    continue
                if rule.sku is not None and rule.sku != sku:
                    continue
                if rule.times is not None:
                    if rule.times <= 0:
                        continue
                    rule.times -= 1
                return rule.model_copy()
        return None

    def peek(self, kind: FaultKind) -> FaultRule | None:
        """Match a rule without consuming it (used for page rendering faults)."""
        with self._lock:
            for rule in self._rules:
                if rule.kind == kind and (rule.times is None or rule.times > 0):
                    return rule.model_copy()
        return None
