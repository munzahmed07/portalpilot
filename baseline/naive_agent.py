"""The baseline PortalPilot is measured against: a typical 'retry until success' bot.

It uses the same browser runner, but it trusts the page it sees after submitting,
retries whenever that page doesn't look like a clean success, never searches the
portal, and has no repair. This is how many simple RPA scripts and naive agent
loops behave, and it is what makes duplicate filings happen.
"""

from __future__ import annotations

from pilot.config import Settings
from pilot.harness.budget import Budget, BudgetExceeded
from pilot.harness.trace import Tracer
from pilot.models import EntryRequest, EntryResult, EntryStatus, Evidence, SubmitObservation
from pilot.runner.browser import PortalBrowser
from pilot.runner.runner import StepFailed, StepRunner


class NaiveSession:
    def __init__(self, settings: Settings, tracer: Tracer, max_attempts: int = 3) -> None:
        self.settings, self.tracer, self.max_attempts = settings, tracer, max_attempts
        self.browser = PortalBrowser(settings)

    def __enter__(self) -> NaiveSession:
        self.browser.__enter__()
        self.browser.login()
        self.runner = StepRunner(self.browser, self.settings, llm=None, tracer=self.tracer)
        return self

    def __exit__(self, *exc: object) -> None:
        self.browser.__exit__(*exc)

    def file_entry(self, entry: EntryRequest) -> EntryResult:
        budget = Budget(max_steps=self.settings.max_steps, max_llm_calls=0)
        res = EntryResult(client_ref=entry.client_ref, source_id=entry.source_id, status=EntryStatus.ESCALATED)
        try:
            for attempt in range(1, self.max_attempts + 1):
                res.attempts = attempt
                self.runner.fill_form(entry, budget)
                out = self.runner.submit(budget)
                res.evidence.append(Evidence(step=f"submit#{attempt}", detail=out.observation.value))
                if out.observation is SubmitObservation.CLEAN_SUCCESS:
                    res.status, res.portal_refs = EntryStatus.CREATED, [out.portal_ref]
                    return res
                if out.observation is SubmitObservation.VALIDATION_REJECTED:
                    res.status, res.reason = EntryStatus.REJECTED, "validation failed"
                    return res
                if out.observation is SubmitObservation.LOGGED_OUT:
                    self.browser.login()
            res.reason = f"no clean success after {self.max_attempts} attempts"
        except (StepFailed, BudgetExceeded) as exc:
            res.reason = str(exc)[:200]
        return res
