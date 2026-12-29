"""The filing protocol: how PortalPilot turns one row into exactly one portal record.

    1. Search first. If the reference already exists, stop (idempotent re-runs).
    2. Fill and submit with the deterministic runner (LLM repair only if a step breaks).
    3. Whatever the page said, search again. The portal's record is the truth:
         - exactly one record  -> CREATED
         - more than one       -> DUPLICATE_DETECTED (escalate; never delete automatically)
         - none                -> decide: rejected (stop), transient (retry), unclear (escalate)
    4. Retries happen only after a search has proven the record is absent,
       and at most ``max_submit_attempts`` times.
"""

from __future__ import annotations

import time

from pilot.config import Settings
from pilot.harness.budget import Budget, BudgetExceeded
from pilot.harness.trace import Tracer
from pilot.llm.client import LLMClient, LLMError
from pilot.llm.tasks import CLASSIFY_SYSTEM, ResultClassification, classify_prompt
from pilot.models import EntryRequest, EntryResult, EntryStatus, Evidence, SubmitObservation
from pilot.runner.browser import PortalBrowser
from pilot.runner.runner import StepFailed, StepRunner
from pilot.verify import VerifyError, search_record

TRANSIENT = {SubmitObservation.SERVER_ERROR, SubmitObservation.TIMEOUT, SubmitObservation.LOGGED_OUT}


class FilingSession:
    """One browser session that files many entries. Use as a context manager."""

    def __init__(self, settings: Settings, llm: LLMClient | None, tracer: Tracer) -> None:
        self.settings = settings
        self.llm = llm
        self.tracer = tracer
        self.browser = PortalBrowser(settings)
        self.runner: StepRunner | None = None

    def __enter__(self) -> FilingSession:
        self.browser.__enter__()
        self.browser.login()
        self.runner = StepRunner(self.browser, self.settings, self.llm, self.tracer)
        return self

    def __exit__(self, *exc: object) -> None:
        self.browser.__exit__(*exc)

    # ------------------------------------------------------------------
    def search(self, client_ref: str, budget: Budget) -> list[str]:
        return search_record(self.browser, client_ref, budget, self.tracer)

    def file_entry(self, entry: EntryRequest) -> EntryResult:
        t0 = time.perf_counter()
        budget = Budget(max_steps=self.settings.max_steps, max_llm_calls=self.settings.max_llm_calls)
        repairs_before = len(self.runner.repairs)
        res = EntryResult(client_ref=entry.client_ref, source_id=entry.source_id, status=EntryStatus.ESCALATED)
        self.tracer.event("entry_start", client_ref=entry.client_ref, source_id=entry.source_id)
        try:
            self._protocol(entry, budget, res)
        except BudgetExceeded as exc:
            res.status, res.reason = EntryStatus.ESCALATED, f"budget: {exc}"
        except VerifyError as exc:
            res.status, res.reason = EntryStatus.ESCALATED, f"could not read portal state: {exc}"[:300]
        except StepFailed as exc:
            res.status, res.reason = EntryStatus.ESCALATED, str(exc)[:300]
        res.repairs = len(self.runner.repairs) - repairs_before
        res.llm_calls = budget.llm_calls
        res.cost_usd = round(budget.cost_usd, 6)
        self.tracer.event(
            "entry_end",
            client_ref=entry.client_ref,
            status=res.status.value,
            reason=res.reason,
            attempts=res.attempts,
            llm_calls=res.llm_calls,
            ms=int((time.perf_counter() - t0) * 1000),
        )
        return res

    def _protocol(self, entry: EntryRequest, budget: Budget, res: EntryResult) -> None:
        ev = res.evidence
        ref = entry.client_ref

        existing = self.search(ref, budget)
        if existing:
            res.portal_refs = existing
            if len(existing) == 1:
                res.status = EntryStatus.ALREADY_EXISTED
                ev.append(Evidence(step="pre_search", detail=f"{ref} already filed as {existing[0]}; not submitting"))
            else:
                res.status = EntryStatus.DUPLICATE_DETECTED
                ev.append(Evidence(step="pre_search", detail=f"{len(existing)} records already exist: {existing}"))
            return

        for attempt in range(1, self.settings.max_submit_attempts + 1):
            res.attempts = attempt
            self.runner.fill_form(entry, budget)
            outcome = self.runner.submit(budget)
            ev.append(Evidence(step=f"submit#{attempt}", detail=f"observed {outcome.observation.value}"
                               + (f" (HTTP {outcome.http_status})" if outcome.http_status else "")))

            found = self.search(ref, budget)
            ev.append(Evidence(step=f"read_back#{attempt}", detail=f"found {found or 'nothing'}"))
            res.portal_refs = found
            if len(found) == 1:
                res.status = EntryStatus.CREATED
                if outcome.observation is not SubmitObservation.CLEAN_SUCCESS:
                    res.reason = f"page said {outcome.observation.value}, but the record exists"
                return
            if len(found) > 1:
                res.status = EntryStatus.DUPLICATE_DETECTED
                res.reason = f"{len(found)} records for one reference"
                return

            # Absent. Decide whether a retry can help.
            obs = outcome.observation
            if obs is SubmitObservation.VALIDATION_REJECTED:
                res.status = EntryStatus.REJECTED
                res.reason = _first_line(outcome.page_text, "Validation failed")
                return
            if obs is SubmitObservation.CLEAN_SUCCESS:
                res.status = EntryStatus.ESCALATED
                res.reason = "page reported success but the record is not in search results"
                return
            if obs is SubmitObservation.UNRECOGNISED:
                kind, why = self._classify(outcome.page_text, budget)
                ev.append(Evidence(step=f"classify#{attempt}", detail=f"{kind}: {why}"))
                if kind == "rejected_validation":
                    res.status, res.reason = EntryStatus.REJECTED, why
                    return
                if kind == "unclear":
                    res.status, res.reason = EntryStatus.ESCALATED, f"unrecognised result page: {why}"
                    return
            elif obs not in TRANSIENT:
                res.status, res.reason = EntryStatus.ESCALATED, f"unexpected observation {obs.value}"
                return
            # transient and proven absent -> loop to retry
        res.status = EntryStatus.ESCALATED
        res.reason = f"record still absent after {self.settings.max_submit_attempts} attempts"

    def _classify(self, page_text: str, budget: Budget) -> tuple[str, str]:
        if self.llm is None:
            return "unclear", "no LLM configured"
        try:
            out = self.llm.structured(
                "classify_result", CLASSIFY_SYSTEM, classify_prompt(page_text), ResultClassification,
                hints={"page_text": page_text}, budget=budget,
            )
        except LLMError as exc:
            return "unclear", f"classifier failed: {exc}"[:200]
        return out.value.kind, out.value.reason


def _first_line(text: str, marker: str) -> str:
    for line in text.splitlines():
        if marker in line:
            return line.strip()[:200]
    return marker
