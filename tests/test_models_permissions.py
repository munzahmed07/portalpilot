import time

import pytest

from pilot.models import EntryRequest
from pilot.permissions import PermissionDenied, issue_approval, verify_and_spend
from pilot.store import Store

E = dict(source_id="r1", sku="rice-25", qty=3, delivery_date="2027-01-05")


def test_client_ref_is_deterministic_and_ignores_remarks():
    a = EntryRequest(**E, remarks="a")
    b = EntryRequest(**E, remarks="something else")
    assert a.client_ref == b.client_ref and a.client_ref.startswith("PP-")
    assert a.sku == "RICE-25"


def test_client_ref_changes_with_business_fields():
    assert EntryRequest(**E).client_ref != EntryRequest(**{**E, "qty": 4}).client_ref
    assert EntryRequest(**E).client_ref != EntryRequest(**{**E, "source_id": "r2"}).client_ref


def test_qty_must_be_positive():
    with pytest.raises(ValueError):
        EntryRequest(**{**E, "qty": 0})


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "s.db")


def test_token_single_use(store):
    tok = issue_approval("s", "D-1", "PP-X")
    verify_and_spend("s", tok, "D-1", "PP-X", store)
    with pytest.raises(PermissionDenied, match="already used"):
        verify_and_spend("s", tok, "D-1", "PP-X", store)


@pytest.mark.parametrize("draft,ref,secret,msg", [
    ("D-2", "PP-X", "s", "different draft"),
    ("D-1", "PP-Y", "s", "signature"),
    ("D-1", "PP-X", "other", "signature"),
])
def test_token_bound_to_draft_ref_and_secret(store, draft, ref, secret, msg):
    tok = issue_approval("s", "D-1", "PP-X")
    with pytest.raises(PermissionDenied, match=msg):
        verify_and_spend(secret, tok, draft, ref, store)


def test_token_expiry_and_malformed(store):
    tok = issue_approval("s", "D-1", "PP-X", ttl_s=-1)
    with pytest.raises(PermissionDenied, match="expired"):
        verify_and_spend("s", tok, "D-1", "PP-X", store)
    with pytest.raises(PermissionDenied, match="malformed"):
        verify_and_spend("s", "garbage", "D-1", "PP-X", store)
    assert time.time() > 0


def test_store_draft_roundtrip(store):
    did = store.create_draft(EntryRequest(**E))
    d = store.get_draft(did)
    assert d["status"] == "pending_approval" and d["entry"].qty == 3


def test_approve_cli_issues_a_token_only_after_yes(tmp_path, monkeypatch, capsys):
    from pilot import approve
    from pilot.config import Settings
    from pilot.models import EntryRequest
    from pilot.permissions import verify_and_spend
    from pilot.store import Store

    monkeypatch.setenv("PP_STATE_DB", str(tmp_path / "s.db"))
    store = Store(tmp_path / "s.db")
    entry = EntryRequest(source_id="m1", sku="ABC-1", qty=2, delivery_date="2027-01-11")
    draft_id = store.create_draft(entry)
    monkeypatch.setattr("builtins.input", lambda _: "no")
    assert approve.main([draft_id]) == 1
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    assert approve.main([draft_id]) == 0
    token = capsys.readouterr().out.strip().splitlines()[-1]
    verify_and_spend(Settings().approval_secret, token, draft_id, entry.client_ref, store)
