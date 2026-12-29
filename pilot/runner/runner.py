"""Deterministic replay of the recorded flow, with a narrow LLM repair hook.

Happy path: zero LLM calls. If a recorded locator stops matching, the runner asks
the LLM to pick an element *index* from a page snapshot, then validates the pick in
code (exists, unique, right role) before using it. A successful repair is cached for
the rest of the run, so the next rows pay nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from playwright.sync_api import Locator
from playwright.sync_api import TimeoutError as PWTimeout

from pilot.config import Settings
from pilot.harness.budget import Budget
from pilot.harness.trace import Tracer
from pilot.llm.client import LLMClient, LLMError
from pilot.llm.tasks import REPAIR_SYSTEM, RepairProposal, repair_prompt
from pilot.models import EntryRequest, SubmitObservation
from pilot.runner.browser import PortalBrowser
from pilot.runner.flow import NEW_ORDER_FLOW, NEW_ORDER_PATH, LocatorSpec, Step

PORTAL_REF_RE = re.compile(r"Reference (SD-\d{6})")


class StepFailed(RuntimeError):
    """A step could not be executed and could not be safely repaired."""


@dataclass
class RepairRecord:
    step: str
    old: str
    new: str
    reason: str


@dataclass
class SubmitOutcome:
    observation: SubmitObservation
    http_status: int | None
    page_text: str
    portal_ref: str | None


@dataclass
class StepRunner:
    browser: PortalBrowser
    settings: Settings
    llm: LLMClient | None  # None = no repair (used by the naive baseline)
    tracer: Tracer
    overrides: dict[str, LocatorSpec] = field(default_factory=dict)
    repairs: list[RepairRecord] = field(default_factory=list)

    # ---------- locating ----------
    def _locator(self, spec: LocatorSpec) -> Locator:
        page = self.browser.page
        if spec.css:
            return page.locator(spec.css)
        return page.get_by_role(spec.role, name=spec.name, exact=True)

    def _usable(self, loc: Locator) -> bool:
        try:
            loc.first.wait_for(state="visible", timeout=self.settings.step_timeout_ms)
        except PWTimeout:
            return False
        return loc.count() == 1

    def resolve(self, step: Step, budget: Budget) -> Locator:
        spec = self.overrides.get(step.name, step.locator)
        loc = self._locator(spec)
        if self._usable(loc):
            return loc
        self.tracer.event("locator_miss", step=step.name, locator=spec.describe())
        if self.llm is None:
            raise StepFailed(f"step '{step.name}': locator {spec.describe()} not found (no repair)")
        return self._repair(step, spec, budget)

    def _repair(self, step: Step, spec: LocatorSpec, budget: Budget) -> Locator:
        snapshot = self.browser.snapshot()
        try:
            res = self.llm.structured(
                "repair_step",
                REPAIR_SYSTEM,
                repair_prompt(step.intent, step.expected_role, snapshot),
                RepairProposal,
                hints={"intent": step.intent, "expected_role": step.expected_role, "snapshot": snapshot},
                budget=budget,
            )
        except LLMError as exc:
            raise StepFailed(f"step '{step.name}': repair failed: {exc}") from exc
        idx = res.value.element_index
        # --- validate the model's pick in code ---
        if idx is None or not 0 <= idx < len(snapshot):
            raise StepFailed(f"step '{step.name}': no safe repair ({res.value.reason})")
        el = snapshot[idx]
        if el["role"] != step.expected_role:
            raise StepFailed(f"step '{step.name}': repair picked a {el['role']}, expected {step.expected_role}")
        new_spec = (
            LocatorSpec(css=f"#{el['id']}") if el.get("id")
            else LocatorSpec(role=el["role"], name=el["name"])
        )
        loc = self._locator(new_spec)
        if not self._usable(loc):
            raise StepFailed(f"step '{step.name}': repaired locator {new_spec.describe()} is not unique/visible")
        self.overrides[step.name] = new_spec
        rec = RepairRecord(step.name, spec.describe(), new_spec.describe(), res.value.reason)
        self.repairs.append(rec)
        self.tracer.event("repair", **rec.__dict__)
        return loc

    # ---------- the flow ----------
    def fill_form(self, entry: EntryRequest, budget: Budget) -> None:
        self.browser.goto(NEW_ORDER_PATH)
        for step in NEW_ORDER_FLOW:
            if step.action != "fill":
                continue
            budget.charge_step(step.name)
            value = entry.client_ref if step.field == "client_ref" else str(getattr(entry, step.field))
            self.resolve(step, budget).fill(value)
            self.tracer.event("step", step=step.name, client_ref=entry.client_ref)

    def submit(self, budget: Budget) -> SubmitOutcome:
        step = next(s for s in NEW_ORDER_FLOW if s.name == "submit")
        budget.charge_step(step.name)
        button = self.resolve(step, budget)
        page = self.browser.page
        status: int | None = None
        try:
            with page.expect_response(
                lambda r: r.request.method == "POST" and r.url.rstrip("/").endswith("/orders"),
                timeout=self.settings.submit_timeout_ms,
            ) as resp_info:
                button.click()
            status = resp_info.value.status
            page.wait_for_load_state(timeout=self.settings.submit_timeout_ms)
        except PWTimeout:
            self.tracer.event("submit_timeout")
            return SubmitOutcome(SubmitObservation.TIMEOUT, None, "", None)
        text = self.browser.text()
        obs, ref = observe(page.url, status, text, page)
        self.tracer.event("submit_observed", observation=obs.value, http_status=status, portal_ref=ref)
        return SubmitOutcome(obs, status, text, ref)


def observe(url: str, status: int | None, text: str, page) -> tuple[SubmitObservation, str | None]:
    """Strict, deterministic reading of the result page. Anything unexpected is
    'unrecognised' - we never guess success from a page."""
    if "/login" in url:
        return SubmitObservation.LOGGED_OUT, None
    if status is not None and status >= 500:
        return SubmitObservation.SERVER_ERROR, None
    if "Validation failed:" in text:
        return SubmitObservation.VALIDATION_REJECTED, None
    m = PORTAL_REF_RE.search(text)
    heading = page.locator("h2").first.inner_text() if page.locator("h2").count() else ""
    has_error = page.locator(".error").count() > 0
    if heading == "Order received" and m and not has_error:
        return SubmitObservation.CLEAN_SUCCESS, m.group(1)
    return SubmitObservation.UNRECOGNISED, m.group(1) if m else None
