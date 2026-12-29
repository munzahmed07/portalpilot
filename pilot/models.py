"""Typed contracts shared by the runner, MCP server, graph and API."""

from __future__ import annotations

import hashlib
from enum import StrEnum

from pydantic import BaseModel, Field, field_validator


class EntryRequest(BaseModel):
    """One row to be filed into the portal."""

    source_id: str = Field(description="ID of the row in the source system, e.g. an order line ID")
    sku: str
    qty: int = Field(ge=1)
    delivery_date: str
    remarks: str = ""

    @field_validator("sku")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.strip().upper()

    @property
    def client_ref(self) -> str:
        """Idempotency reference written into the portal's 'Your reference' field.

        Derived from the business identity of the row, so the same row always maps
        to the same reference, even across process restarts or re-uploads.
        Remarks are excluded on purpose: editing a remark must not create a new order.
        """
        key = f"{self.source_id}|{self.sku}|{self.qty}|{self.delivery_date}"
        return "PP-" + hashlib.sha256(key.encode()).hexdigest()[:12].upper()


class SubmitObservation(StrEnum):
    """What the browser saw right after clicking submit. Not yet the truth."""

    CLEAN_SUCCESS = "clean_success"  # expected success page with a portal reference
    VALIDATION_REJECTED = "validation_rejected"
    SERVER_ERROR = "server_error"
    TIMEOUT = "timeout"
    LOGGED_OUT = "logged_out"
    UNRECOGNISED = "unrecognised"


class EntryStatus(StrEnum):
    CREATED = "created"  # we created exactly one record, verified by read-back
    ALREADY_EXISTED = "already_existed"  # found before submitting (idempotent re-run)
    REJECTED = "rejected"  # portal refused the data; a human must fix the row
    ESCALATED = "escalated"  # outcome uncertain or unsafe to continue
    DUPLICATE_DETECTED = "duplicate_detected"  # more than one record exists for this reference


class Evidence(BaseModel):
    step: str
    detail: str


class EntryResult(BaseModel):
    client_ref: str
    source_id: str
    status: EntryStatus
    portal_refs: list[str] = Field(default_factory=list)
    reason: str = ""
    attempts: int = 0
    repairs: int = 0
    llm_calls: int = 0
    cost_usd: float = 0.0
    evidence: list[Evidence] = Field(default_factory=list)
