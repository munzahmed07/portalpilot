"""The mock portal must behave exactly as each fault promises, or the evals mean nothing."""
import pytest
from fastapi.testclient import TestClient

from portal.app import create_app

ADMIN = {"x-admin-token": "admin-dev-token"}
ORDER = {"client_ref": "PP-TEST", "sku": "RICE-25", "qty": "3", "delivery_date": "2027-01-05", "remarks": ""}


@pytest.fixture
def client(tmp_path):
    c = TestClient(create_app(str(tmp_path / "p.db")))
    r = c.post("/login", data={"username": "demo", "password": "demo"}, follow_redirects=False)
    assert r.status_code == 303
    return c


def count(c, ref="PP-TEST"):
    return len(c.get("/admin/orders", headers=ADMIN).json())


def test_login_required(tmp_path):
    c = TestClient(create_app(str(tmp_path / "p.db")))
    r = c.get("/orders/new", follow_redirects=False)
    assert r.status_code == 303 and "/login" in r.headers["location"]


def test_bad_login(tmp_path):
    c = TestClient(create_app(str(tmp_path / "p.db")))
    assert c.post("/login", data={"username": "demo", "password": "x"}).status_code == 401


def test_create_and_search(client):
    r = client.post("/orders", data=ORDER)
    assert r.status_code == 200 and "Reference SD-000001" in r.text
    s = client.get("/orders/search", params={"client_ref": "PP-TEST"})
    assert "SD-000001" in s.text and "1 result(s)" in s.text


def test_portal_allows_duplicates(client):
    client.post("/orders", data=ORDER)
    client.post("/orders", data=ORDER)
    assert count(client) == 2  # realistic: the portal does not protect you


@pytest.mark.parametrize("field,value,msg", [
    ("delivery_date", "2027-01-09", "weekend"),
    ("qty", "0", "between 1 and 1000"),
    ("sku", "bad sku!", "SKU must be"),
])
def test_validation(client, field, value, msg):
    r = client.post("/orders", data={**ORDER, field: value})
    assert r.status_code == 422 and msg in r.text and count(client) == 0


def test_admin_requires_token(client):
    assert client.post("/admin/faults", json=[]).status_code == 403


def _fault(client, **rule):
    assert client.post("/admin/faults", json=[rule], headers=ADMIN).status_code == 200


def test_error_after_commit_saves(client):
    _fault(client, kind="error_after_commit")
    assert client.post("/orders", data=ORDER).status_code == 500
    assert count(client) == 1


def test_error_before_commit_does_not_save(client):
    _fault(client, kind="error_before_commit")
    assert client.post("/orders", data=ORDER).status_code == 500
    assert count(client) == 0


def test_fault_times_and_sku_match(client):
    _fault(client, kind="error_before_commit", sku="OTHER-1", times=1)
    assert client.post("/orders", data=ORDER).status_code == 200  # different SKU: no fault


def test_success_with_error_text(client):
    _fault(client, kind="success_with_error_text")
    r = client.post("/orders", data=ORDER)
    assert r.status_code == 200 and "Error: please try later" in r.text and "SD-000001" in r.text


def test_session_expiry_after_commit(client):
    _fault(client, kind="session_expiry_after_commit")
    r = client.post("/orders", data=ORDER, follow_redirects=False)
    assert r.status_code == 303 and count(client) == 1
    assert "/login" in client.get("/orders/new", follow_redirects=False).headers["location"]


def test_rename_submit(client):
    _fault(client, kind="rename_submit", times=None)
    page = client.get("/orders/new").text
    assert "Confirm &amp; File" in page and 'id="file-btn"' in page and "Submit order" not in page


def test_reject_unusual_wording(client):
    _fault(client, kind="reject_unusual_wording")
    r = client.post("/orders", data=ORDER)
    assert "Dispatch not possible" in r.text and count(client) == 0
