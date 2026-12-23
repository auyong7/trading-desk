from app.core.watchlist_priority import prioritize_symbols


def test_prioritize_no_priority_set_just_truncates(mocker):
    mocker.patch("app.core.watchlist_priority.get_priority_symbols", return_value=set())
    result = prioritize_symbols(["AAPL", "MSFT", "NVDA"], 2)
    assert result == ["AAPL", "MSFT"]


def test_prioritize_force_include_adds_symbol_absent_from_candidates(mocker):
    mocker.patch("app.core.watchlist_priority.get_priority_symbols", return_value={"ONDS"})
    result = prioritize_symbols(["AAPL", "MSFT", "NVDA"], 3)
    assert result[0] == "ONDS"
    assert set(result) == {"ONDS", "AAPL", "MSFT"}  # NVDA bumped out by the cap


def test_prioritize_no_force_include_only_reorders_present_symbols(mocker):
    mocker.patch("app.core.watchlist_priority.get_priority_symbols", return_value={"ONDS", "MSFT"})
    result = prioritize_symbols(["AAPL", "MSFT", "NVDA"], 3, force_include=False)
    # ONDS never appears — it wasn't a candidate and force_include is off
    assert result == ["MSFT", "AAPL", "NVDA"]


def test_prioritize_respects_limit_with_force_include(mocker):
    mocker.patch("app.core.watchlist_priority.get_priority_symbols",
                 return_value={"A", "B", "C"})
    result = prioritize_symbols(["X", "Y"], 2)
    assert len(result) == 2
    assert all(s in {"A", "B", "C"} for s in result)


def test_restore_from_db_derives_from_watchlist_symbols(db_ok, redis_ok):
    """restore_priority_symbols_from_db() is the read side of the
    watchlists/watchlist_symbols tables (app/models/watchlist.py) — those,
    not a separate mirror table, are the source of truth it derives from."""
    from sqlalchemy import text

    from app.core.database import sync_engine
    from app.core.watchlist_priority import (
        _KEY,
        get_priority_symbols,
        redis_client,
        restore_priority_symbols_from_db,
    )

    with sync_engine.begin() as conn:
        conn.execute(text(
            "DELETE FROM watchlists WHERE user_email = 'watchlist-priority-test@example.com'"))
        wl = conn.execute(text("""
            INSERT INTO watchlists (user_email, name) VALUES (:u, 'Default') RETURNING id
        """), {"u": "watchlist-priority-test@example.com"}).fetchone()
        conn.execute(text("""
            INSERT INTO watchlist_symbols (watchlist_id, symbol, sort_order) VALUES (:wid, :s, :o)
        """), [{"wid": wl[0], "s": "NVDA", "o": 0}, {"wid": wl[0], "s": "ONDS", "o": 1}])

    try:
        redis_client.delete(_KEY)  # simulate a Redis wipe
        assert get_priority_symbols() == set()

        restore_priority_symbols_from_db()

        assert {"NVDA", "ONDS"} <= get_priority_symbols()
    finally:
        with sync_engine.begin() as conn:
            conn.execute(text(
                "DELETE FROM watchlists WHERE user_email = 'watchlist-priority-test@example.com'"))
        restore_priority_symbols_from_db()
