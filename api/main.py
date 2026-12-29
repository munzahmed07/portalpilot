"""PortalPilot web API and approval screen.

    POST /batches                 upload a CSV -> one draft per row, each paused for approval
    GET  /batches/{id}            approval page (HTML) or JSON with ?format=json
    POST /drafts/{id}/approve     a human approves -> token issued -> graph resumes -> filed + verified
    POST /drafts/{id}/reject
    POST /batches/{id}/approve-all

Approval tokens are issued here, by the human-facing API, and spent by the graph.
No other path can submit to the portal.

Run: uvicorn api.main:create_app --factory --port 8000
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError

from pilot.config import Settings, get_settings
from pilot.graph.graph import PilotGraph
from pilot.harness.trace import Tracer
from pilot.llm.client import LLMClient
from pilot.models import EntryRequest
from pilot.permissions import issue_approval
from pilot.service import FilingSession
from pilot.store import Store

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
REQUIRED_COLUMNS = {"source_id", "sku", "qty", "delivery_date"}
MAX_ROWS = 200


def parse_csv(raw: bytes) -> tuple[list[EntryRequest], list[str]]:
    """Validate every row up front; bad rows are reported, never sent to the portal."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(400, "CSV must be UTF-8") from exc
    reader = csv.DictReader(io.StringIO(text))
    missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
    if missing:
        raise HTTPException(400, f"CSV is missing columns: {sorted(missing)}")
    entries, errors = [], []
    for i, row in enumerate(reader, start=2):
        if i - 1 > MAX_ROWS:
            errors.append(f"more than {MAX_ROWS} rows; the rest were ignored")
            break
        try:
            entries.append(EntryRequest(
                source_id=row["source_id"], sku=row["sku"], qty=int(row["qty"]),
                delivery_date=row["delivery_date"], remarks=row.get("remarks") or "",
            ))
        except (ValueError, ValidationError) as exc:
            errors.append(f"line {i}: {str(exc).splitlines()[0][:150]}")
    return entries, errors


def create_app(settings: Settings | None = None, session_factory=None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="PortalPilot")
    store = Store(settings.state_db)
    tracer = Tracer(settings.trace_dir)

    def make_session() -> FilingSession:
        return FilingSession(settings, LLMClient(settings.llm_provider, settings.llm_model, tracer=tracer), tracer)

    graph = PilotGraph(settings, store, session_factory or make_session)
    app.state.store, app.state.graph, app.state.settings = store, graph, settings

    def _approve(draft_id: str) -> dict:
        draft = store.get_draft(draft_id)
        if draft is None:
            raise HTTPException(404, "unknown draft")
        if not graph.pending(draft_id):
            raise HTTPException(409, f"draft is not awaiting approval (status {draft['status']})")
        token = issue_approval(settings.approval_secret, draft_id, draft["client_ref"], settings.approval_ttl_s)
        return graph.resume(draft_id, approved=True, token=token)

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        return TEMPLATES.TemplateResponse(request, "index.html", {"batches": store.list_batches()})

    @app.post("/batches")
    async def upload(request: Request, file: UploadFile = File(...)):
        entries, errors = parse_csv(await file.read())
        batch_id = store.create_batch(file.filename or "upload.csv")
        for e in entries:
            draft_id = store.create_draft(e, batch_id)
            graph.start(draft_id)  # runs prepare, then pauses at the approval interrupt
        if "text/html" in request.headers.get("accept", ""):
            return RedirectResponse(f"/batches/{batch_id}", status_code=303)
        return {"batch_id": batch_id, "drafts": len(entries), "errors": errors}

    @app.get("/batches/{batch_id}")
    def batch(request: Request, batch_id: str, format: str = "html"):
        drafts = store.drafts_for_batch(batch_id)
        if not drafts:
            raise HTTPException(404, "unknown or empty batch")
        if format == "json":
            return [{"draft_id": d["draft_id"], "client_ref": d["client_ref"], "status": d["status"],
                     "entry": d["entry"].model_dump(),
                     "result": d["result"].model_dump(mode="json") if d["result"] else None} for d in drafts]
        return TEMPLATES.TemplateResponse(request, "batch.html", {"batch_id": batch_id, "drafts": drafts})

    @app.post("/drafts/{draft_id}/approve")
    def approve(request: Request, draft_id: str):
        out = _approve(draft_id)
        draft = store.get_draft(draft_id)
        if "text/html" in request.headers.get("accept", ""):
            return RedirectResponse(f"/batches/{draft['batch_id']}", status_code=303)
        return {"draft_id": draft_id, "final_status": out.get("final_status"), "result": out.get("result")}

    @app.post("/drafts/{draft_id}/reject")
    def reject(request: Request, draft_id: str):
        if not graph.pending(draft_id):
            raise HTTPException(409, "draft is not awaiting approval")
        graph.resume(draft_id, approved=False)
        draft = store.get_draft(draft_id)
        if "text/html" in request.headers.get("accept", ""):
            return RedirectResponse(f"/batches/{draft['batch_id']}", status_code=303)
        return {"draft_id": draft_id, "final_status": "rejected_by_user"}

    @app.post("/batches/{batch_id}/approve-all")
    def approve_all(request: Request, batch_id: str):
        # One token per draft: "approve all" is many individual approvals, never a master key.
        results = {}
        for d in store.drafts_for_batch(batch_id):
            if graph.pending(d["draft_id"]):
                results[d["draft_id"]] = _approve(d["draft_id"]).get("final_status")
        if "text/html" in request.headers.get("accept", ""):
            return RedirectResponse(f"/batches/{batch_id}", status_code=303)
        return results

    return app
