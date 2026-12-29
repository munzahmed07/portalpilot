"""Approval tokens: the only way to unlock a submit.

A token is bound to one draft and one client reference, expires, and can be
spent once. It is checked in code by whoever performs the submit (the MCP
server or the graph), so no prompt, page text or model output can skip it.

Format: ``<draft_id>.<expiry_unix>.<nonce>.<hmac_sha256_hex>``
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from pilot.store import Store


class PermissionDenied(PermissionError):
    pass


def _sign(secret: str, draft_id: str, client_ref: str, exp: int, nonce: str) -> str:
    msg = f"{draft_id}|{client_ref}|{exp}|{nonce}".encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def issue_approval(secret: str, draft_id: str, client_ref: str, ttl_s: int = 900) -> str:
    exp = int(time.time()) + ttl_s
    nonce = secrets.token_hex(8)
    return f"{draft_id}.{exp}.{nonce}.{_sign(secret, draft_id, client_ref, exp, nonce)}"


def verify_and_spend(secret: str, token: str, draft_id: str, client_ref: str, store: Store) -> None:
    try:
        tok_draft, exp_s, nonce, sig = token.split(".")
        exp = int(exp_s)
    except (ValueError, AttributeError) as exc:
        raise PermissionDenied("malformed approval token") from exc
    if tok_draft != draft_id:
        raise PermissionDenied("approval token belongs to a different draft")
    expected = _sign(secret, draft_id, client_ref, exp, nonce)
    if not hmac.compare_digest(expected, sig):
        raise PermissionDenied("approval token signature is invalid")
    if exp < time.time():
        raise PermissionDenied("approval token has expired")
    if not store.spend_nonce(nonce, draft_id):
        raise PermissionDenied("approval token was already used")
