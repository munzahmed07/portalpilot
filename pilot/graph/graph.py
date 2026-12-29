"""LangGraph workflow for one draft: prepare -> approve (human) -> submit -> reconcile.

Design rule learned from LangGraph's resume semantics: when a graph resumes after
``interrupt()``, the interrupted node runs again *from its first line*. So the
approval node does nothing but ask; the submit (the only side effect) lives in its own
node, and ``FilingSession.file_entry`` searches the portal before submitting, so even
a crash-and-resume between "clicked" and "checkpointed" cannot file twice.
``tests/test_graph_resume.py`` reproduces the double-submit you get without this split.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from pilot.config import Settings
from pilot.models import EntryRequest, EntryResult, EntryStatus
from pilot.permissions import PermissionDenied, verify_and_spend
from pilot.service import FilingSession
from pilot.store import Store


class DraftState(TypedDict, total=False):
    draft_id: str
    client_ref: str
    entry: dict[str, Any]
    preview: str
    approved: bool
    approval_token: str
    result: dict[str, Any]
    final_status: str


SessionFactory = Callable[[], FilingSession]


def build_graph(settings: Settings, store: Store, make_session: SessionFactory, checkpointer):
    def prepare(state: DraftState) -> DraftState:
        draft = store.get_draft(state["draft_id"])
        if draft is None:
            raise ValueError(f"unknown draft {state['draft_id']}")
        e: EntryRequest = draft["entry"]
        preview = (f"{e.qty} case(s) of {e.sku} for delivery {e.delivery_date} "
                   f"(ref {e.client_ref}, source {e.source_id})")
        return {"client_ref": e.client_ref, "entry": e.model_dump(), "preview": preview}

    def approve(state: DraftState) -> DraftState:
        # Nothing but the question: this node re-runs from the top on resume.
        answer = interrupt({"draft_id": state["draft_id"], "preview": state["preview"]})
        return {"approved": bool(answer.get("approved")), "approval_token": answer.get("token", "")}

    def route(state: DraftState) -> str:
        return "submit" if state.get("approved") else "reconcile"

    def submit(state: DraftState) -> DraftState:
        try:
            verify_and_spend(settings.approval_secret, state.get("approval_token", ""),
                             state["draft_id"], state["client_ref"], store)
        except PermissionDenied as exc:
            res = EntryResult(client_ref=state["client_ref"], source_id=state["entry"]["source_id"],
                              status=EntryStatus.ESCALATED, reason=f"permission denied: {exc}")
            return {"result": res.model_dump(mode="json")}
        with make_session() as session:
            res = session.file_entry(EntryRequest.model_validate(state["entry"]))
        return {"result": res.model_dump(mode="json")}

    def reconcile(state: DraftState) -> DraftState:
        if not state.get("approved"):
            store.set_status(state["draft_id"], "rejected_by_user")
            return {"final_status": "rejected_by_user"}
        res = EntryResult.model_validate(state["result"])
        ok = res.status in {EntryStatus.CREATED, EntryStatus.ALREADY_EXISTED}
        store.set_status(state["draft_id"], "done" if ok else "needs_attention", res)
        return {"final_status": res.status.value}

    g = StateGraph(DraftState)
    g.add_node("prepare", prepare)
    g.add_node("approve", approve)
    g.add_node("submit", submit)
    g.add_node("reconcile", reconcile)
    g.add_edge(START, "prepare")
    g.add_edge("prepare", "approve")
    g.add_conditional_edges("approve", route, {"submit": "submit", "reconcile": "reconcile"})
    g.add_edge("submit", "reconcile")
    g.add_edge("reconcile", END)
    return g.compile(checkpointer=checkpointer)


class PilotGraph:
    """Thin facade: start a draft (pauses for approval), then resume with the decision."""

    def __init__(self, settings: Settings, store: Store, make_session: SessionFactory,
                 checkpoint_db: str | None = None) -> None:
        path = checkpoint_db or str(Path(settings.state_db).with_name("checkpoints.db"))
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self.graph = build_graph(settings, store, make_session, SqliteSaver(self._conn))

    @staticmethod
    def _cfg(draft_id: str) -> dict:
        return {"configurable": {"thread_id": draft_id}}

    def start(self, draft_id: str) -> dict[str, Any]:
        out = self.graph.invoke({"draft_id": draft_id}, self._cfg(draft_id))
        interrupts = out.get("__interrupt__", [])
        return interrupts[0].value if interrupts else out

    def resume(self, draft_id: str, approved: bool, token: str = "") -> dict[str, Any]:
        return self.graph.invoke(Command(resume={"approved": approved, "token": token}), self._cfg(draft_id))

    def pending(self, draft_id: str) -> bool:
        snap = self.graph.get_state(self._cfg(draft_id))
        return bool(snap.next) and "approve" in snap.next
