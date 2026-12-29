"""Read-back verification: ask the portal itself what exists for a reference.

The portal's own record is the source of truth, not the page we saw after
clicking submit. Every outcome PortalPilot reports is backed by this search.
"""

from __future__ import annotations

from urllib.parse import quote

from pilot.harness.budget import Budget
from pilot.harness.trace import Tracer
from pilot.runner.browser import PortalBrowser


class VerifyError(RuntimeError):
    pass


def search_record(browser: PortalBrowser, client_ref: str, budget: Budget, tracer: Tracer) -> list[str]:
    """Return the portal references of every order filed with ``client_ref``."""
    budget.charge_step("search_record")
    path = f"/orders/search?client_ref={quote(client_ref)}"
    try:
        browser.goto(path)  # re-logs in if the session expired
        page = browser.page
        page.locator("#result-count").wait_for(timeout=browser.settings.step_timeout_ms)
        refs = [c.inner_text().strip() for c in page.locator("td.portal-ref").all()]
    except Exception as exc:  # noqa: BLE001 - any failure here means "we don't know"
        tracer.event("verify_error", client_ref=client_ref, error=str(exc)[:200])
        raise VerifyError(str(exc)) from exc
    tracer.event("verify", client_ref=client_ref, found=refs)
    return refs
