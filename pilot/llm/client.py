"""One small wrapper around the LLM so the rest of the code never talks to a vendor SDK.

Two providers:

* ``gemini``  - real model through the google-genai SDK (needs GEMINI_API_KEY).
* ``offline`` - deterministic heuristics registered per task. Used in tests, CI and
  whenever no key is configured. It is a stand-in, not a model: evaluation reports
  always record which provider produced the numbers.

Every call goes through timeouts, a bounded retry, schema validation, token and
cost accounting, the per-entry budget and the tracer.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from pilot.harness.budget import Budget
from pilot.harness.trace import NullTracer, Tracer

T = TypeVar("T", bound=BaseModel)

# USD per 1M tokens (input, output). Checked against Google's pricing page on 2026-12-10.
# Update when you change models; the eval report prints whatever is configured here.
PRICES_PER_M: dict[str, tuple[float, float]] = {
    # USD per 1M tokens (input, output incl. thinking), paid Standard tier, checked 29 Dec 2026:
    # https://aistudio.google.com/docs/pricing . The free tier costs nothing.
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),  # only for accounts that used 2.5 before
    "gemini-2.5-flash": (0.30, 2.50),
    "offline": (0.0, 0.0),
}


class LLMError(RuntimeError):
    pass


@dataclass
class LLMResult[T: BaseModel]:
    value: T
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: int
    provider: str


OfflineHandler = Callable[[dict[str, Any]], dict[str, Any]]
_OFFLINE_HANDLERS: dict[str, OfflineHandler] = {}


def offline_handler(task: str) -> Callable[[OfflineHandler], OfflineHandler]:
    def deco(fn: OfflineHandler) -> OfflineHandler:
        _OFFLINE_HANDLERS[task] = fn
        return fn

    return deco


class LLMClient:
    def __init__(
        self,
        provider: str = "offline",
        model: str = "gemini-3.5-flash-lite",
        timeout_s: float = 20.0,
        max_retries: int = 1,
        tracer: Tracer | None = None,
    ) -> None:
        self.provider = provider
        self.model = model if provider != "offline" else "offline"
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.tracer = tracer or NullTracer()
        self._sdk = None
        self._thinking_ok = True
        if provider == "gemini":
            key = os.getenv("GEMINI_API_KEY")
            if not key:
                raise LLMError("PP_LLM_PROVIDER=gemini but GEMINI_API_KEY is not set")
            from google import genai  # imported lazily so offline mode needs no SDK

            self._sdk = genai.Client(api_key=key)
        elif provider != "offline":
            raise LLMError(f"unknown LLM provider '{provider}'")

    def structured(
        self,
        task: str,
        system: str,
        prompt: str,
        schema: type[T],
        hints: dict[str, Any],
        budget: Budget | None = None,
    ) -> LLMResult[T]:
        """Ask for an object of ``schema``. ``hints`` are the structured inputs the
        offline provider uses; the real provider only sees ``system`` + ``prompt``."""
        if budget is not None:
            # Reserve the call before spending; cost is added after we know it.
            budget.charge_llm(0.0)
        last_err: Exception | None = None
        for attempt in range(self.max_retries + 1):
            t0 = time.perf_counter()
            try:
                raw, tin, tout = self._call(task, system, prompt, schema, hints)
                value = schema.model_validate(raw)
            except (ValidationError, LLMError, TimeoutError, json.JSONDecodeError) as exc:
                last_err = exc
                self.tracer.event("llm_error", task=task, attempt=attempt, error=str(exc)[:300])
                continue
            latency = int((time.perf_counter() - t0) * 1000)
            pin, pout = PRICES_PER_M.get(self.model, (0.0, 0.0))
            cost = tin / 1e6 * pin + tout / 1e6 * pout
            if budget is not None:
                budget.cost_usd += cost
            self.tracer.event(
                "llm_call",
                task=task,
                provider=self.provider,
                model=self.model,
                input_tokens=tin,
                output_tokens=tout,
                cost_usd=round(cost, 6),
                latency_ms=latency,
                output=value.model_dump(),
            )
            return LLMResult(value, tin, tout, cost, latency, self.provider)
        raise LLMError(f"{task}: no valid response after {self.max_retries + 1} attempts: {last_err}")

    # Free-tier keys allow only a few requests per minute: space calls out and wait on 429s
    # instead of failing (GEMINI_RPM, default 10). Waiting does not use up the retry budget.
    _last_call = 0.0

    def _generate(self, types, cfg, prompt):
        rpm = float(os.getenv("GEMINI_RPM", "10"))
        for wait in (0, 20, 40, 60, 60, 60):
            if wait:
                self.tracer.event("llm_rate_limited", wait_s=wait)
                time.sleep(wait)
            gap = 60.0 / rpm - (time.monotonic() - LLMClient._last_call)
            if gap > 0:
                time.sleep(gap)
            LLMClient._last_call = time.monotonic()
            try:
                return self._sdk.models.generate_content(model=self.model, contents=prompt,
                                                         config=types.GenerateContentConfig(**cfg))
            except Exception as exc:
                text = str(exc)
                if "429" not in text and "RESOURCE_EXHAUSTED" not in text:
                    raise
                last = exc
        raise last

    def _call(self, task, system, prompt, schema, hints) -> tuple[dict, int, int]:
        if self.provider == "offline":
            handler = _OFFLINE_HANDLERS.get(task)
            if handler is None:
                raise LLMError(f"no offline handler registered for task '{task}'")
            out = handler(hints)
            # Rough token estimate so cost/latency plumbing is exercised; cost is 0 anyway.
            return out, len(system + prompt) // 4, len(json.dumps(out)) // 4
        from google.genai import types

        cfg: dict[str, Any] = dict(
            system_instruction=system,
            response_mime_type="application/json",
            response_schema=schema,
            http_options=types.HttpOptions(timeout=int(self.timeout_s * 1000)),
        )
        if self.model.startswith("gemini-2"):
            cfg["temperature"] = 0  # Gemini 3 models are meant to run at their default temperature
        level = os.getenv("PP_THINKING_LEVEL", "minimal")
        if self._thinking_ok and level and not self.model.startswith("gemini-2"):
            cfg["thinking_config"] = types.ThinkingConfig(thinking_level=level)  # less thinking = cheaper
        try:
            resp = self._generate(types, cfg, prompt)
        except Exception as exc:
            if "thinking" in str(exc).lower() and "thinking_config" in cfg:
                self._thinking_ok = False  # this model refuses that level; use its default from now on
                cfg.pop("thinking_config")
                resp = self._generate(types, cfg, prompt)
            else:
                raise LLMError(f"gemini call failed: {exc}"[:300]) from exc
        usage = resp.usage_metadata
        tin = getattr(usage, "prompt_token_count", 0) or 0
        tout = (getattr(usage, "candidates_token_count", 0) or 0) + (getattr(usage, "thoughts_token_count", 0) or 0)
        if not resp.text:
            raise LLMError("empty response")
        return json.loads(resp.text), tin, tout
