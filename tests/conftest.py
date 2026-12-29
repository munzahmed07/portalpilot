import os

os.environ["DOTENV_DISABLE"] = "1"  # tests never read a developer's .env

import dataclasses
import os
import shutil

import pytest

from pilot.config import Settings
from portal.server import PortalServer


def _chrome() -> str | None:
    return os.getenv("PP_CHROME_PATH") or shutil.which("google-chrome") or None


def pytest_collection_modifyitems(config, items):
    if os.getenv("PP_SKIP_BROWSER") == "1":
        skip = pytest.mark.skip(reason="PP_SKIP_BROWSER=1")
        for item in items:
            if "browser" in item.keywords:
                item.add_marker(skip)


@pytest.fixture(scope="session")
def portal(tmp_path_factory):
    with PortalServer(tmp_path_factory.mktemp("portal") / "portal.db") as srv:
        yield srv


@pytest.fixture
def fresh_portal(portal):
    portal.reset()
    yield portal
    portal.reset()


@pytest.fixture
def settings(tmp_path, portal):
    return dataclasses.replace(
        Settings(),
        portal_url=portal.url,
        chrome_path=_chrome(),
        state_db=str(tmp_path / "state.db"),
        trace_dir=str(tmp_path / "traces"),
        llm_provider="offline",
    )
