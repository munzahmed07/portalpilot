"""SQLite storage for the mock supplier portal ("SupplierDesk").

The portal deliberately does NOT enforce uniqueness on ``client_ref``: real
legacy portals usually don't, which is exactly why duplicate submissions are
possible and why PortalPilot has to prevent them on the client side.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    portal_ref TEXT NOT NULL UNIQUE,
    client_ref TEXT NOT NULL,
    sku TEXT NOT NULL,
    qty INTEGER NOT NULL,
    delivery_date TEXT NOT NULL,
    remarks TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_orders_client_ref ON orders(client_ref);
"""


@dataclass(frozen=True)
class Order:
    portal_ref: str
    client_ref: str
    sku: str
    qty: int
    delivery_date: str
    remarks: str
    created_at: str


class PortalDB:
    """Tiny thread-safe wrapper. One connection per call keeps it simple."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self._lock = threading.Lock()
        with self._conn() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def create_order(
        self, client_ref: str, sku: str, qty: int, delivery_date: str, remarks: str
    ) -> Order:
        with self._lock, self._conn() as conn:
            cur = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM orders")
            next_id = cur.fetchone()[0]
            portal_ref = f"SD-{next_id:06d}"
            created_at = datetime.now(UTC).isoformat(timespec="seconds")
            conn.execute(
                "INSERT INTO orders (portal_ref, client_ref, sku, qty, delivery_date, remarks, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (portal_ref, client_ref, sku, qty, delivery_date, remarks, created_at),
            )
        return Order(portal_ref, client_ref, sku, qty, delivery_date, remarks, created_at)

    def search(self, client_ref: str) -> list[Order]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT portal_ref, client_ref, sku, qty, delivery_date, remarks, created_at"
                " FROM orders WHERE client_ref = ? ORDER BY id",
                (client_ref,),
            ).fetchall()
        return [Order(**dict(r)) for r in rows]

    def all_orders(self) -> list[Order]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT portal_ref, client_ref, sku, qty, delivery_date, remarks, created_at"
                " FROM orders ORDER BY id"
            ).fetchall()
        return [Order(**dict(r)) for r in rows]

    def reset(self) -> None:
        with self._lock, self._conn() as conn:
            conn.execute("DELETE FROM orders")
            conn.execute("DELETE FROM sqlite_sequence WHERE name = 'orders'")
