"""Named watchlists (§9.1 module 2) — server-side persistence for the lists
previously kept only in the frontend's localStorage."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.auth import get_current_user
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _override_get_current_user():
    app.dependency_overrides[get_current_user] = lambda: "test@example.com"
    yield
    app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture
def clean_watchlists(db_ok):
    from app.core.database import sync_engine
    with sync_engine.begin() as conn:
        conn.execute(text("DELETE FROM watchlists WHERE user_email = 'test@example.com'"))
    yield sync_engine
    with sync_engine.begin() as conn:
        conn.execute(text("DELETE FROM watchlists WHERE user_email = 'test@example.com'"))


def test_get_watchlists_seeds_default_for_new_user(clean_watchlists):
    resp = client.get("/data/watchlists")
    assert resp.status_code == 200
    assert resp.json() == {"lists": {"Default": ["SPY", "AAPL"]}}

    # a second call must not seed again / duplicate the list
    again = client.get("/data/watchlists")
    assert again.json() == {"lists": {"Default": ["SPY", "AAPL"]}}


def test_create_list_then_add_and_remove_symbol(clean_watchlists):
    client.get("/data/watchlists")  # seed Default

    created = client.post("/data/watchlists", json={"name": "Swing"})
    assert created.status_code == 201
    assert created.json() == {"name": "Swing", "symbols": []}

    added = client.post("/data/watchlists/Swing/symbols", json={"symbol": "nvda"})
    assert added.status_code == 201
    assert added.json() == {"name": "Swing", "symbol": "NVDA"}

    listed = client.get("/data/watchlists").json()
    assert listed["lists"]["Swing"] == ["NVDA"]
    assert listed["lists"]["Default"] == ["SPY", "AAPL"]

    # adding the same symbol again is a no-op, not a duplicate/error
    dup = client.post("/data/watchlists/Swing/symbols", json={"symbol": "NVDA"})
    assert dup.status_code == 201
    assert client.get("/data/watchlists").json()["lists"]["Swing"] == ["NVDA"]

    removed = client.delete("/data/watchlists/Swing/symbols/NVDA")
    assert removed.status_code == 200
    assert client.get("/data/watchlists").json()["lists"]["Swing"] == []


def test_create_list_duplicate_name_is_409(clean_watchlists):
    client.post("/data/watchlists", json={"name": "Swing"})
    dup = client.post("/data/watchlists", json={"name": "Swing"})
    assert dup.status_code == 409


def test_remove_symbol_not_present_is_404(clean_watchlists):
    client.get("/data/watchlists")  # seed Default
    resp = client.delete("/data/watchlists/Default/symbols/ZZZZ")
    assert resp.status_code == 404


def test_add_symbol_to_missing_list_is_404(clean_watchlists):
    resp = client.post("/data/watchlists/NoSuchList/symbols", json={"symbol": "AAPL"})
    assert resp.status_code == 404


def test_delete_list_success_then_last_list_refused(clean_watchlists):
    client.get("/data/watchlists")  # seed Default
    client.post("/data/watchlists", json={"name": "Swing"})

    ok = client.delete("/data/watchlists/Swing")
    assert ok.status_code == 200
    assert ok.json() == {"deleted": "Swing"}

    refused = client.delete("/data/watchlists/Default")
    assert refused.status_code == 400
    assert client.get("/data/watchlists").json()["lists"] == {"Default": ["SPY", "AAPL"]}


def test_delete_missing_list_is_404(clean_watchlists):
    client.get("/data/watchlists")  # seed Default
    resp = client.delete("/data/watchlists/NoSuchList")
    assert resp.status_code == 404


def test_reorder_symbols_persists_new_order(clean_watchlists):
    client.get("/data/watchlists")  # seed Default -> SPY, AAPL
    client.post("/data/watchlists/Default/symbols", json={"symbol": "NVDA"})

    resp = client.put("/data/watchlists/Default/symbols/reorder",
                       json={"symbols": ["NVDA", "SPY", "AAPL"]})
    assert resp.status_code == 200
    assert resp.json() == {"name": "Default", "symbols": ["NVDA", "SPY", "AAPL"]}

    assert client.get("/data/watchlists").json()["lists"]["Default"] == ["NVDA", "SPY", "AAPL"]


def test_reorder_symbols_mismatched_set_is_400(clean_watchlists):
    client.get("/data/watchlists")  # seed Default -> SPY, AAPL

    missing = client.put("/data/watchlists/Default/symbols/reorder",
                          json={"symbols": ["SPY"]})
    assert missing.status_code == 400

    extra = client.put("/data/watchlists/Default/symbols/reorder",
                        json={"symbols": ["SPY", "AAPL", "TSLA"]})
    assert extra.status_code == 400
    assert client.get("/data/watchlists").json()["lists"]["Default"] == ["SPY", "AAPL"]


def test_reorder_symbols_missing_list_is_404(clean_watchlists):
    resp = client.put("/data/watchlists/NoSuchList/symbols/reorder",
                       json={"symbols": []})
    assert resp.status_code == 404
