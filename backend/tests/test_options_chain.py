from datetime import date, datetime, timezone

import pytest

from ingest.options_chain import _parse_contract


def _snapshot_time():
    return datetime(2024, 2, 1, 20, 0, 0, tzinfo=timezone.utc)


def _make_contract(call_put="call", strike=150.0, expiration="2024-03-15"):
    return {
        "details": {
            "contract_type": call_put,
            "strike_price": strike,
            "expiration_date": expiration,
        },
        "greeks": {"delta": 0.55, "gamma": 0.02, "theta": -0.03, "vega": 0.12},
        "day": {"close": 5.50, "volume": 1200},
        "last_quote": {"bid": 5.40, "ask": 5.60},
        "open_interest": 4500,
        "implied_volatility": 0.28,
    }


def test_parse_call_contract():
    row = _parse_contract("AAPL", _make_contract("call"), _snapshot_time())
    assert row is not None
    assert row["call_put"] == "C"
    assert float(row["strike"]) == 150.0
    assert row["expiration"] == date(2024, 3, 15)
    assert float(row["delta"]) == pytest.approx(0.55, rel=1e-4)
    assert row["volume"] == 1200
    assert row["open_interest"] == 4500


def test_parse_put_contract():
    row = _parse_contract("AAPL", _make_contract("put"), _snapshot_time())
    assert row is not None
    assert row["call_put"] == "P"


def test_missing_expiration_returns_none():
    contract = _make_contract()
    contract["details"]["expiration_date"] = ""
    assert _parse_contract("AAPL", contract, _snapshot_time()) is None


def test_invalid_call_put_returns_none():
    contract = _make_contract()
    contract["details"]["contract_type"] = "unknown"
    assert _parse_contract("AAPL", contract, _snapshot_time()) is None
