"""PortalPilot's own state: batches, drafts, results and spent approval tokens (SQLite)."""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from pilot.models import EntryRequest, EntryResult

SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
    batch_id TEXT PRIMARY KEY, source TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS drafts (
    draft_id TEXT PRIMARY KEY,
    batch_id TEXT,
    client_ref TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL,          -- pending_approval | approved | rejected_by_user | done
    result TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_drafts_batch ON drafts(batch_id);
CREATE TABLE IF NOT EXISTS spent_tokens (
    nonce TEXT PRIMARY KEY, draft_id TEXT NOT NULL, spent_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = str(path)
        with self._conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # batches
    def create_batch(self, source: str) -> str:
        bid = "B-" + uuid.uuid4().hex[:8]
        with self._conn() as c:
            c.execute("INSERT INTO batches VALUES (?, ?, ?)", (bid, source, _now()))
        return bid

    def list_batches(self) -> list[dict]:
        with self._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM batches ORDER BY created_at DESC")]

    # drafts
    def create_draft(self, entry: EntryRequest, batch_id: str | None = None) -> str:
        did = "D-" + uuid.uuid4().hex[:10]
        with self._conn() as c:
            c.execute(
                "INSERT INTO drafts (draft_id, batch_id, client_ref, payload, status, created_at)"
                " VALUES (?, ?, ?, ?, 'pending_approval', ?)",
                (did, batch_id, entry.client_ref, entry.model_dump_json(), _now()),
            )
        return did

    def get_draft(self, draft_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM drafts WHERE draft_id = ?", (draft_id,)).fetchone()
        return _draft_row(row) if row else None

    def drafts_for_batch(self, batch_id: str) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM drafts WHERE batch_id = ? ORDER BY rowid", (batch_id,)).fetchall()
        return [_draft_row(r) for r in rows]

    def set_status(self, draft_id: str, status: str, result: EntryResult | None = None) -> None:
        with self._conn() as c:
            c.execute(
                "UPDATE drafts SET status = ?, result = COALESCE(?, result) WHERE draft_id = ?",
                (status, result.model_dump_json() if result else None, draft_id),
            )

    # approval tokens (single use)
    def spend_nonce(self, nonce: str, draft_id: str) -> bool:
        """Record a token as spent. Returns False if it was already spent."""
        try:
            with self._conn() as c:
                c.execute("INSERT INTO spent_tokens VALUES (?, ?, ?)", (nonce, draft_id, _now()))
        except sqlite3.IntegrityError:
            return False
        return True


def _draft_row(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["entry"] = EntryRequest.model_validate_json(d.pop("payload"))
    d["result"] = EntryResult.model_validate_json(d["result"]) if d.get("result") else None
    return d
