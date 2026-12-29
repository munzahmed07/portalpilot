"""MCP tiers, LangGraph approval/resume semantics and the HTTP API."""
import sqlite3
from typing import TypedDict

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from mcp import Client

from api.main import create_app, parse_csv
from pilot.graph.graph import PilotGraph
from pilot.mcp_server.server import build_server
from pilot.models import EntryRequest, EntryResult, EntryStatus
from pilot.permissions import issue_approval
from pilot.store import Store


# ---------- a fake filing session: graph/API tests don't need a browser ----------
class FakeSession:
    filed: list[str] = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return None

    def file_entry(self, e: EntryRequest) -> EntryResult:
        FakeSession.filed.append(e.client_ref)
        return EntryResult(client_ref=e.client_ref, source_id=e.source_id, status=EntryStatus.CREATED,
                           portal_refs=["SD-000001"])

    def search(self, ref, budget):
        return [r for r in FakeSession.filed if r == ref]


@pytest.fixture(autouse=True)
def _reset_fake():
    FakeSession.filed = []


E = EntryRequest(source_id="g1", sku="TEA-250", qty=2, delivery_date="2027-01-07")


# ---------- LangGraph: why submit lives in its own node ----------
class S(TypedDict, total=False):
    ok: bool


def _graph(side_effect_before_interrupt: bool, calls: list):
    def ask_and_maybe_submit(state: S) -> S:
        if side_effect_before_interrupt:
            calls.append("submit")  # anti-pattern: side effect in the interrupting node
        ans = interrupt("approve?")
        return {"ok": ans}

    def submit(state: S) -> S:
        calls.append("submit")
        return {}

    g = StateGraph(S)
    g.add_node("ask", ask_and_maybe_submit)
    g.add_edge(START, "ask")
    if side_effect_before_interrupt:
        g.add_edge("ask", END)
    else:
        g.add_node("submit", submit)
        g.add_edge("ask", "submit")
        g.add_edge("submit", END)
    return g.compile(checkpointer=SqliteSaver(sqlite3.connect(":memory:", check_same_thread=False)))


@pytest.mark.parametrize("bad,expected_calls", [(True, 2), (False, 1)])
def test_resume_reruns_interrupting_node(bad, expected_calls):
    calls: list = []
    g = _graph(bad, calls)
    cfg = {"configurable": {"thread_id": "t"}}
    g.invoke({}, cfg)
    g.invoke(Command(resume=True), cfg)
    assert len(calls) == expected_calls  # bad design submits twice


def test_graph_approve_and_reject(tmp_path, settings):
    store = Store(tmp_path / "s.db")
    pg = PilotGraph(settings, store, FakeSession, checkpoint_db=str(tmp_path / "cp.db"))
    d1, d2 = store.create_draft(E), store.create_draft(E.model_copy(update={"source_id": "g2"}))
    assert pg.start(d1)["draft_id"] == d1 and pg.pending(d1)
    out = pg.resume(d1, True, issue_approval(settings.approval_secret, d1, E.client_ref))
    assert out["final_status"] == "created" and store.get_draft(d1)["status"] == "done"
    pg.start(d2)
    assert pg.resume(d2, False)["final_status"] == "rejected_by_user"
    assert FakeSession.filed == [E.client_ref]


def test_graph_refuses_forged_token(tmp_path, settings):
    store = Store(tmp_path / "s.db")
    pg = PilotGraph(settings, store, FakeSession, checkpoint_db=str(tmp_path / "cp.db"))
    d = store.create_draft(E)
    pg.start(d)
    out = pg.resume(d, True, "D-x.1.2.3")
    assert out["final_status"] == "escalated" and FakeSession.filed == []


def test_graph_survives_restart(tmp_path, settings):
    store = Store(tmp_path / "s.db")
    cp = str(tmp_path / "cp.db")
    d = store.create_draft(E)
    PilotGraph(settings, store, FakeSession, checkpoint_db=cp).start(d)
    fresh = PilotGraph(settings, store, FakeSession, checkpoint_db=cp)  # "process restarted"
    assert fresh.pending(d)
    assert fresh.resume(d, True, issue_approval(settings.approval_secret, d, E.client_ref))["final_status"] == "created"


# ---------- MCP ----------
async def _tools(server):
    async with Client(server) as c:
        return sorted(t.name for t in (await c.list_tools()).tools)


@pytest.mark.anyio
@pytest.mark.parametrize("tier,expected", [
    ("read", ["search_record"]),
    ("draft", ["draft_entry", "search_record"]),
    ("submit", ["draft_entry", "search_record", "submit_entry"]),
])
async def test_mcp_tiers(tmp_path, settings, tier, expected):
    server = build_server(settings, Store(tmp_path / "s.db"), tier=tier, session_factory=FakeSession)
    assert await _tools(server) == expected


@pytest.mark.anyio
async def test_mcp_submit_needs_a_real_single_use_token(tmp_path, settings):
    store = Store(tmp_path / "s.db")
    server = build_server(settings, store, tier="submit", session_factory=FakeSession)
    async with Client(server) as c:
        d = (await c.call_tool("draft_entry", {"source_id": "m1", "sku": "OIL-5", "qty": 1,
                                                "delivery_date": "2027-01-06"})).structured_content
        denied = (await c.call_tool("submit_entry", {"draft_id": d["draft_id"], "approval_token": "x"})).structured_content
        assert "permission denied" in denied["error"] and FakeSession.filed == []
        tok = issue_approval(settings.approval_secret, d["draft_id"], d["client_ref"])
        ok = (await c.call_tool("submit_entry", {"draft_id": d["draft_id"], "approval_token": tok})).structured_content
        assert ok["status"] == "created"
        again = (await c.call_tool("submit_entry", {"draft_id": d["draft_id"], "approval_token": tok})).structured_content
        assert again["error"] == "draft already filed"
    assert FakeSession.filed == [d["client_ref"]]


@pytest.fixture
def anyio_backend():
    return "asyncio"


# ---------- API ----------
CSV = b"source_id,sku,qty,delivery_date,remarks\na1,RICE-25,2,2027-01-05,\na2,SALT-1,x,2027-01-05,\n"


def test_parse_csv_reports_bad_rows():
    entries, errors = parse_csv(CSV)
    assert [e.source_id for e in entries] == ["a1"] and "line 3" in errors[0]


def test_parse_csv_missing_columns():
    with pytest.raises(Exception, match="missing columns"):
        parse_csv(b"sku,qty\nA,1\n")


def test_api_upload_approve_flow(settings):
    c = TestClient(create_app(settings, session_factory=FakeSession))
    up = c.post("/batches", files={"file": ("b.csv", CSV, "text/csv")}).json()
    assert up["drafts"] == 1 and up["errors"]
    drafts = c.get(f"/batches/{up['batch_id']}", params={"format": "json"}).json()
    assert drafts[0]["status"] == "pending_approval"
    r = c.post(f"/drafts/{drafts[0]['draft_id']}/approve").json()
    assert r["final_status"] == "created"
    assert c.post(f"/drafts/{drafts[0]['draft_id']}/approve").status_code == 409  # no double approval
    assert "Batch" in c.get(f"/batches/{up['batch_id']}").text
