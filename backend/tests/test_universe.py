from datetime import date
from unittest.mock import MagicMock

import pytest


@pytest.fixture
def events(db_ok):
    """Returns add(symbol, date, type, ...); rows are removed afterwards."""
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from app.core.database import sync_engine
    assert sync_engine.url.database.endswith("_test")

    def clean():
        with sync_engine.begin() as conn:
            conn.execute(text("DELETE FROM universe_events WHERE symbol LIKE 'ZZU%'"))

    clean()
    with Session(sync_engine) as session:
        def add(symbol, *history):
            for day, event_type in history:
                session.execute(text("""
                    INSERT INTO universe_events (event_date, symbol, event_type, processed)
                    VALUES (:d, :s, :t, false)"""), {"d": day, "s": symbol, "t": event_type})
            session.commit()
            return session
        yield add
    clean()


# (history, listed on 2024-01-01)
LISTING_CASES = [
    ([("2020-01-01", "added")], True),
    ([], False),
    ([("2020-01-01", "added"), ("2021-01-01", "removed")], False),
    ([("2020-01-01", "added"), ("2021-01-01", "removed"), ("2022-01-01", "added")], True),
    ([("2020-01-01", "added"), ("2024-06-01", "removed")], True),
    ([("2020-01-01", "added"), ("2021-01-01", "removed"), ("2024-06-01", "added")], False),
    # same day: the later row counts
    ([("2020-01-01", "added"), ("2021-01-01", "removed"), ("2021-01-01", "added")], True),
    # other event types say nothing about being listed
    ([("2020-01-01", "added"), ("2021-01-01", "split")], True),
]


@pytest.mark.parametrize("history,listed", LISTING_CASES)
def test_latest_listing_event_decides(events, history, listed):
    """External audit DQ-3: one 'removed' event excluded a symbol for good."""
    from ingest.universe import get_tradeable_universe, is_tradeable_symbol
    session = events("ZZUA", *history)
    assert is_tradeable_symbol("ZZUA", date(2024, 1, 1), session) is listed
    assert ("ZZUA" in get_tradeable_universe(date(2024, 1, 1), session)) is listed


def test_stored_active_symbols_include_a_relisted_one(events):
    from ingest.universe import _get_stored_active_symbols
    events("ZZUA", ("2020-01-01", "added"), ("2021-01-01", "removed"), ("2022-01-01", "added"))
    session = events("ZZUB", ("2020-01-01", "added"), ("2021-01-01", "removed"))
    stored = _get_stored_active_symbols(session)
    assert "ZZUA" in stored and "ZZUB" not in stored


def test_record_split_writes_event(mocker):
    from ingest.universe import record_split
    mock_session = MagicMock()

    record_split("NVDA", ratio=10, event_date=date(2024, 6, 10), session=mock_session)

    mock_session.add.assert_called_once()
    event = mock_session.add.call_args[0][0]
    assert event.symbol == "NVDA"
    assert event.event_type == "split"
    assert event.detail["ratio"] == 10


def test_record_ticker_change_writes_alias(mocker):
    from ingest.universe import record_ticker_change
    mock_session = MagicMock()

    record_ticker_change("FB", "META", date(2021, 10, 28), mock_session)

    assert mock_session.add.call_count == 2
    calls = mock_session.add.call_args_list
    # First call: TickerAlias
    alias = calls[0][0][0]
    assert alias.old_symbol == "FB"
    assert alias.new_symbol == "META"
    # Second call: UniverseEvent
    event = calls[1][0][0]
    assert event.event_type == "ticker_change"
    assert event.detail == {"new_symbol": "META"}


@pytest.mark.asyncio
async def test_sync_universe_marks_new_symbols(mocker):
    from ingest.universe import sync_universe
    mock_session = MagicMock()

    mocker.patch(
        "ingest.universe._fetch_polygon_active_tickers",
        return_value={"AAPL", "MSFT", "NEWCO"}
    )
    mocker.patch(
        "ingest.universe._get_stored_active_symbols",
        return_value={"AAPL", "MSFT"}
    )

    await sync_universe(mock_session)

    # One UniverseEvent "added" for NEWCO
    added_events = [
        call[0][0] for call in mock_session.add.call_args_list
        if hasattr(call[0][0], "event_type") and call[0][0].event_type == "added"
    ]
    assert any(e.symbol == "NEWCO" for e in added_events)


@pytest.mark.asyncio
@pytest.mark.parametrize("returned", [0, 89])
async def test_sync_universe_rejects_an_implausibly_small_response(mocker, returned):
    """External audit DQ-3: an empty provider response could delist everything."""
    from ingest.universe import sync_universe
    mock_session = MagicMock()
    stored = [f"S{i}" for i in range(100)]
    mocker.patch("ingest.universe._get_stored_active_symbols", return_value=set(stored))
    mocker.patch("ingest.universe._fetch_polygon_active_tickers", return_value=set(stored[:returned]))

    with pytest.raises(ValueError, match="nothing was changed"):
        await sync_universe(mock_session)
    mock_session.add.assert_not_called()
    mock_session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_sync_universe_still_records_ordinary_delistings(mocker):
    from ingest.universe import sync_universe
    mock_session = MagicMock()
    stored = [f"S{i}" for i in range(100)]
    mocker.patch("ingest.universe._get_stored_active_symbols", return_value=set(stored))
    mocker.patch("ingest.universe._fetch_polygon_active_tickers", return_value=set(stored[:95]))

    await sync_universe(mock_session)
    assert {c[0][0].event_type for c in mock_session.add.call_args_list} == {"removed"}
    assert mock_session.add.call_count == 5
