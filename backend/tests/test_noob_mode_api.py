"""
Tests for /noob-mode API endpoints (Task 5 of the noob-mode plan).
Auth uses a real User row (get_current_user_row hits the DB), broker/config
lookups mocked. Requires PostgreSQL (db_ok skips otherwise).
"""
import uuid
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.auth import get_current_user, hash_password
from app.core.database import sync_engine
from app.main import app
from app.models.noob_mode import NoobModeConfig
from app.models.order import Order
from app.models.user import User

client = TestClient(app)


@pytest.fixture
def user_email(db_ok):
    """A fresh, real User row per test. get_current_user_row (under get_current_admin_user, used by every
    noob-mode route, unlike execution.py's plain get_current_user) loads the
    full User from the DB by email, so a bare email override isn't enough —
    the row has to actually exist."""
    email = f"noob-api-test-{uuid.uuid4().hex[:8]}@example.com"
    with Session(sync_engine) as session:
        # noob-mode routes are admin-only; the DB allows a single administrator
        session.execute(text("UPDATE users SET is_admin = false WHERE is_admin"))
        session.add(User(email=email, hashed_password=hash_password("secret123"), is_admin=True))
        session.commit()
    app.dependency_overrides[get_current_user] = lambda: email
    yield email
    app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture(autouse=True)
def _no_broker(mocker):
    """Default every test to "broker not configured" so the buying-power
    check in PUT /config and the 503 gate on GET /pnl (via _get_broker,
    imported from app.api.execution) are both skipped/triggered
    deterministically unless a test explicitly opts in."""
    mocker.patch("app.api.noob_mode.broker_enabled", return_value=False)
    mocker.patch("app.api.execution.broker_enabled", return_value=False)


VALID_CONFIG = {"amount_usd": 1000.0, "risk_tier": "medium", "horizon": "week"}


@pytest.fixture
def open_noob_order(db_ok):
    """Factory fixture for has_open_positions tests: call open_noob_order(symbol)
    to insert a fake filled noob-mode order. Mirrors test_noob_mode.py's
    _insert_noob_order but kept local to this file. Deletes every symbol it
    created after the test, via fixture teardown (runs even on assertion
    failure) rather than a manual end-of-test call — same live-DB safety
    concern _isolated_noob_configs (config-scoped, doesn't cover this) was
    built for."""
    created: list[str] = []

    def _make(symbol: str) -> None:
        with Session(sync_engine) as session:
            session.add(Order(
                broker_order_id=f"bo-{uuid.uuid4().hex[:10]}", symbol=symbol, side="buy",
                qty=Decimal("1"), filled_qty=Decimal("1"), order_type="market",
                status="filled", strategy="noob_mode", source="automation", paper=True,
            ))
            session.commit()
        created.append(symbol)

    yield _make

    if created:
        with Session(sync_engine) as session:
            session.query(Order).filter(
                Order.symbol.in_(created), Order.strategy == "noob_mode",
            ).delete(synchronize_session=False)
            session.commit()


# ─── GET /status ──────────────────────────────────────────────────────────────

def test_status_no_config_returns_defaults(user_email, mock_effective_setting):
    mock_effective_setting(setting="k", boolean=True)
    resp = client.get("/noob-mode/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["enabled"] is False
    assert body["amount_usd"] is None
    assert body["risk_tier"] is None
    assert body["horizon"] is None
    assert body["paused_until"] is None
    assert body["ai_configured"] is True
    assert body["paper_mode"] is True
    assert body["has_open_positions"] is False


def test_status_has_open_positions_true_when_broker_holds_a_noob_symbol(
        user_email, mocker, open_noob_order):
    open_noob_order("ZOPEN1")
    mocker.patch("app.api.noob_mode.broker_enabled", return_value=True)
    broker = MagicMock()
    broker.get_positions.return_value = [{"symbol": "ZOPEN1", "qty": 1}]
    mocker.patch("app.api.noob_mode.AlpacaBroker", return_value=broker)

    resp = client.get("/noob-mode/status")
    assert resp.status_code == 200
    assert resp.json()["has_open_positions"] is True


def test_status_has_open_positions_false_when_symbol_no_longer_held(
        user_email, mocker, open_noob_order):
    open_noob_order("ZCLOSED1")  # order on record, but not in current positions
    mocker.patch("app.api.noob_mode.broker_enabled", return_value=True)
    broker = MagicMock()
    broker.get_positions.return_value = []
    mocker.patch("app.api.noob_mode.AlpacaBroker", return_value=broker)

    resp = client.get("/noob-mode/status")
    assert resp.status_code == 200
    assert resp.json()["has_open_positions"] is False


# ─── GET/PUT /config ───────────────────────────────────────────────────────────

def test_get_config_no_config_returns_404(user_email):
    resp = client.get("/noob-mode/config")
    assert resp.status_code == 404


def test_put_config_creates_and_persists(user_email):
    resp = client.put("/noob-mode/config", json=VALID_CONFIG)
    assert resp.status_code == 200
    body = resp.json()
    assert body["amount_usd"] == 1000.0
    assert body["risk_tier"] == "medium"
    assert body["horizon"] == "week"
    assert body["enabled"] is False  # PUT never touches enabled

    resp = client.get("/noob-mode/config")
    assert resp.status_code == 200
    assert resp.json()["amount_usd"] == 1000.0


def test_put_config_second_call_updates_same_row(user_email):
    first = client.put("/noob-mode/config", json=VALID_CONFIG)
    updated = {"amount_usd": 2500.0, "risk_tier": "high", "horizon": "day"}
    second = client.put("/noob-mode/config", json=updated)
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["amount_usd"] == 2500.0

    with Session(sync_engine) as session:
        rows = session.execute(
            select(NoobModeConfig).where(NoobModeConfig.user_id == first.json()["user_id"])
        ).scalars().all()
    assert len(rows) == 1  # UniqueConstraint(user_id) — no duplicate row


def test_put_config_invalid_risk_tier_rejected(user_email):
    """Regression test for the DB-gap Task 1's review flagged: risk_tier has
    no DB-level CHECK constraint, so this must be caught by Pydantic here."""
    resp = client.put("/noob-mode/config", json={
        "amount_usd": 1000.0, "risk_tier": "extreme", "horizon": "week"})
    assert resp.status_code == 422


def test_put_config_invalid_horizon_rejected(user_email):
    resp = client.put("/noob-mode/config", json={
        "amount_usd": 1000.0, "risk_tier": "medium", "horizon": "yearly"})
    assert resp.status_code == 422


def test_put_config_non_positive_amount_rejected(user_email):
    # amount_usd > 0 is enforced by Pydantic's Field(gt=0) -> 422, not a
    # hand-rolled 400.
    resp = client.put("/noob-mode/config", json={
        "amount_usd": 0, "risk_tier": "medium", "horizon": "week"})
    assert resp.status_code == 422


def test_put_config_rejects_amount_over_buying_power(user_email, mocker):
    mocker.patch("app.api.noob_mode.broker_enabled", return_value=True)
    broker = MagicMock()
    broker.get_account.return_value = {"buying_power": 500.0}
    mocker.patch("app.api.noob_mode.AlpacaBroker", return_value=broker)
    resp = client.put("/noob-mode/config", json={
        "amount_usd": 1000.0, "risk_tier": "medium", "horizon": "week"})
    assert resp.status_code == 400
    assert "buying power" in resp.json()["detail"].lower()


def test_put_config_allows_amount_under_buying_power(user_email, mocker):
    mocker.patch("app.api.noob_mode.broker_enabled", return_value=True)
    broker = MagicMock()
    broker.get_account.return_value = {"buying_power": 5000.0}
    mocker.patch("app.api.noob_mode.AlpacaBroker", return_value=broker)
    resp = client.put("/noob-mode/config", json=VALID_CONFIG)
    assert resp.status_code == 200


def test_put_config_rejects_while_noob_position_open(user_email, mocker, open_noob_order):
    """Regression test for the guard: changing horizon isn't stored
    per-position, so editing it mid-hold would re-evaluate an already-open
    position against the new rule on the very next exit-check tick (can
    force-exit immediately instead of restarting its countdown) — the API
    must refuse the edit outright while a position is open, not just warn."""
    open_noob_order("ZOPEN2")
    mocker.patch("app.api.noob_mode.broker_enabled", return_value=True)
    broker = MagicMock()
    broker.get_positions.return_value = [{"symbol": "ZOPEN2", "qty": 1}]
    mocker.patch("app.api.noob_mode.AlpacaBroker", return_value=broker)

    resp = client.put("/noob-mode/config", json=VALID_CONFIG)
    assert resp.status_code == 400
    assert "position is open" in resp.json()["detail"].lower()

    # nothing was persisted from the rejected attempt
    resp = client.get("/noob-mode/config")
    assert resp.status_code == 404


# ─── POST/DELETE /enable ───────────────────────────────────────────────────────

def test_enable_with_no_config_fails_with_400(user_email):
    resp = client.post("/noob-mode/enable")
    assert resp.status_code == 400
    assert "before enabling" in resp.json()["detail"]


def test_enable_after_config_exists(user_email, _isolated_noob_configs):
    client.put("/noob-mode/config", json=VALID_CONFIG)
    resp = client.post("/noob-mode/enable")
    assert resp.status_code == 200
    assert resp.json() == {"enabled": True}

    resp = client.get("/noob-mode/config")
    assert resp.json()["enabled"] is True


def test_disable_with_no_config_is_a_noop(user_email):
    resp = client.delete("/noob-mode/enable")
    assert resp.status_code == 200
    assert resp.json() == {"enabled": False}


def test_disable_after_enabled(user_email):
    client.put("/noob-mode/config", json=VALID_CONFIG)
    client.post("/noob-mode/enable")
    resp = client.delete("/noob-mode/enable")
    assert resp.status_code == 200
    assert resp.json() == {"enabled": False}
    assert client.get("/noob-mode/config").json()["enabled"] is False


# ─── GET /pnl ──────────────────────────────────────────────────────────────────

def test_pnl_returns_reused_helper_result(user_email, mocker):
    # _get_broker (reused from app.api.execution) checks broker_enabled/
    # AlpacaBroker in that module's namespace, not noob_mode's.
    mocker.patch("app.api.execution.broker_enabled", return_value=True)
    mocker.patch("app.api.execution.AlpacaBroker", return_value=MagicMock())
    pnl = {"realized_pnl": 12.5, "unrealized_pnl": -3.0, "total_pnl": 9.5}
    mocked = mocker.patch("app.tasks.auto_trade_tasks._noob_mode_daily_pnl", return_value=pnl)
    resp = client.get("/noob-mode/pnl")
    assert resp.status_code == 200
    assert resp.json() == pnl
    mocked.assert_called_once()


def test_pnl_returns_503_when_broker_not_configured(user_email):
    resp = client.get("/noob-mode/pnl")
    assert resp.status_code == 503


# ─── Auth ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("method,path", [
    ("get", "/noob-mode/status"),
    ("get", "/noob-mode/config"),
    ("put", "/noob-mode/config"),
    ("post", "/noob-mode/enable"),
    ("delete", "/noob-mode/enable"),
    ("get", "/noob-mode/pnl"),
])
def test_unauthenticated_request_returns_401(method, path):
    resp = getattr(client, method)(path)
    assert resp.status_code == 401


def test_noob_mode_routes_reject_non_admin(user_email):
    """The tasks trade the one global broker account, so only the sole admin may configure noob mode."""
    with Session(sync_engine) as session:
        session.execute(text("UPDATE users SET is_admin = false WHERE email = :e"), {"e": user_email})
        session.commit()
    assert client.put("/noob-mode/config", json=VALID_CONFIG).status_code == 403
    assert client.post("/noob-mode/enable").status_code == 403
