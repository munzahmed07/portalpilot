"""Playwright session for the portal: login handling and page snapshots.

We use Playwright's *sync* API on purpose: the agent files one row at a time,
so async concurrency buys nothing here and costs readability.
"""

from __future__ import annotations

from typing import Any

from playwright.sync_api import Browser, BrowserContext, Page, Playwright, sync_playwright

from pilot.config import Settings

# Collect interactive elements for the repair prompt. Text is truncated because page
# content is untrusted and long text is both expensive and an injection surface.
SNAPSHOT_JS = """
() => {
  const els = Array.from(document.querySelectorAll('button, input, textarea, select, a[href]'));
  return els.slice(0, 40).map((el, i) => {
    const tag = el.tagName.toLowerCase();
    let role = tag === 'a' ? 'link' : (tag === 'button' || (tag === 'input' && ['submit','button'].includes(el.type))) ? 'button' : 'textbox';
    let name = (el.innerText || el.value || el.getAttribute('aria-label') || '').trim();
    if (!name && el.id) {
      const lab = document.querySelector(`label[for="${el.id}"]`);
      if (lab) name = lab.innerText.trim();
    }
    return {index: i, role, tag, id: el.id || null, name: name.slice(0, 60)};
  });
}
"""


class PortalBrowser:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self.page: Page | None = None

    def __enter__(self) -> PortalBrowser:
        self._pw = sync_playwright().start()
        launch_kwargs: dict[str, Any] = {"headless": self.settings.headless}
        if self.settings.chrome_path:
            launch_kwargs["executable_path"] = self.settings.chrome_path
        self._browser = self._pw.chromium.launch(**launch_kwargs)
        self._context = self._browser.new_context(base_url=self.settings.portal_url)
        self._context.set_default_timeout(self.settings.step_timeout_ms)
        self.page = self._context.new_page()
        return self

    def __exit__(self, *exc: object) -> None:
        for closer in (self._context, self._browser):
            try:
                if closer:
                    closer.close()
            except Exception:  # noqa: BLE001 - best effort shutdown
                pass
        if self._pw:
            self._pw.stop()

    # ---- session handling ----
    def on_login_page(self) -> bool:
        return "/login" in (self.page.url if self.page else "")

    def login(self) -> None:
        page = self.page
        assert page is not None
        if not self.on_login_page():
            page.goto("/login")
        page.fill("#username", self.settings.portal_user)
        page.fill("#password", self.settings.portal_password)
        page.click("#login-btn")
        page.wait_for_load_state()
        if self.on_login_page():
            raise PermissionError("portal login failed: check PORTAL_USER / PORTAL_PASSWORD")

    def goto(self, path: str) -> None:
        """Navigate, logging in again if the session has expired."""
        assert self.page is not None
        self.page.goto(path)
        if self.on_login_page():
            self.login()
            # The portal's login redirect drops the query string (e.g. ?client_ref=...),
            # so always navigate again to the full path after re-login.
            self.page.goto(path)
            if self.on_login_page():
                raise PermissionError("still on the login page after re-login")

    def snapshot(self) -> list[dict[str, Any]]:
        assert self.page is not None
        return self.page.evaluate(SNAPSHOT_JS)

    def text(self) -> str:
        assert self.page is not None
        return self.page.inner_text("body")
