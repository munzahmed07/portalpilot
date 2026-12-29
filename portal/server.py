"""Run the mock portal in a background thread (for tests and the eval harness)."""

from __future__ import annotations

import socket
import threading
import time
from pathlib import Path

import httpx
import uvicorn

from portal.app import create_app


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class PortalServer:
    def __init__(self, db_path: str | Path, port: int | None = None, admin_token: str = "admin-dev-token") -> None:
        self.port = port or free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.admin_token = admin_token
        self.app = create_app(str(db_path))
        self.app.state.admin_token = admin_token
        config = uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="warning")
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)

    def __enter__(self) -> PortalServer:
        self._thread.start()
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                httpx.get(self.url + "/login", timeout=0.5)
                return self
            except httpx.HTTPError:
                time.sleep(0.05)
        raise RuntimeError("portal did not start")

    def __exit__(self, *exc: object) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5)

    # admin helpers
    def _h(self) -> dict[str, str]:
        return {"x-admin-token": self.admin_token}

    def reset(self) -> None:
        httpx.post(self.url + "/admin/reset", headers=self._h()).raise_for_status()

    def set_faults(self, rules: list[dict]) -> None:
        httpx.post(self.url + "/admin/faults", json=rules, headers=self._h()).raise_for_status()

    def orders(self) -> list[dict]:
        r = httpx.get(self.url + "/admin/orders", headers=self._h())
        r.raise_for_status()
        return r.json()
