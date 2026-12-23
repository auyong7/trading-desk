from datetime import date
from datetime import datetime as real_datetime
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest


def _et(hour, minute=0):
    return real_datetime(2026, 9, 8, hour, minute, tzinfo=ZoneInfo("America/New_York"))  # a Tuesday


def test_detect_feed_staleness_skips_outside_market_hours(mocker):
    from app.tasks import ingest_tasks
    mocker.patch("app.tasks.ingest_tasks.ohlcv.datetime").now.return_value = _et(3)
    alert = mocker.patch("app.core.alerting.send_alert")
    ingest_tasks.detect_feed_staleness.run()
    alert.assert_not_called()


def test_detect_feed_staleness_skips_when_broker_disabled(mocker):
    from app.tasks import ingest_tasks
    mocker.patch("app.tasks.ingest_tasks.ohlcv.datetime").now.return_value = _et(10)
    mocker.patch("execution.broker.broker_enabled", return_value=False)
    alert = mocker.patch("app.core.alerting.send_alert")
    ingest_tasks.detect_feed_staleness.run()
    alert.assert_not_called()


def _feed_check(mocker, now, watched, stored):
    """Set up one detect_feed_staleness run; `stored` is what Redis holds."""
    mocker.patch("app.tasks.ingest_tasks.ohlcv.datetime").now.return_value = now
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    mocker.patch("app.core.watchlist_priority.get_priority_symbols", return_value={"AAPL"})
    mocker.patch("ingest.feed_interest.active_symbols", return_value=watched)
    redis = MagicMock()
    redis.get.side_effect = stored.get
    redis.setex.side_effect = lambda key, ttl, value: stored.__setitem__(key, value)
    mocker.patch("app.core.redis_client.redis_client", redis)
    return mocker.patch("app.core.alerting.send_alert")


def test_detect_feed_staleness_silent_when_nobody_is_watching(mocker):
    """The feed only streams symbols open on a screen, so with none open a
    missing heartbeat is normal — even with priority symbols configured."""
    from app.tasks import ingest_tasks
    alert = _feed_check(mocker, _et(10), watched=set(), stored={})
    ingest_tasks.detect_feed_staleness.run()
    ingest_tasks.detect_feed_staleness.run()
    alert.assert_not_called()


def test_detect_feed_staleness_waits_for_second_silent_check(mocker):
    """A page opened a moment ago has no quotes yet; that isn't a stall."""
    from app.tasks import ingest_tasks
    alert = _feed_check(mocker, _et(10), watched={"AAPL"}, stored={})
    ingest_tasks.detect_feed_staleness.run()
    alert.assert_not_called()
    ingest_tasks.detect_feed_staleness.run()
    alert.assert_called_once()
    assert "stalled" in alert.call_args.args[0].lower()
    ingest_tasks.detect_feed_staleness.run()
    alert.assert_called_once()  # one alert per 30 min


def test_detect_feed_staleness_silent_when_heartbeat_present(mocker):
    from app.tasks import ingest_tasks
    alert = _feed_check(mocker, _et(10), watched={"AAPL"},
                        stored={"feed:heartbeat:alpaca": "2026-09-08T14:00:00+00:00"})
    ingest_tasks.detect_feed_staleness.run()
    ingest_tasks.detect_feed_staleness.run()
    alert.assert_not_called()


def test_detect_feed_staleness_silent_on_market_holiday(mocker):
    from app.tasks import ingest_tasks
    christmas = real_datetime(2026, 12, 25, 10, tzinfo=ZoneInfo("America/New_York"))  # a Friday
    alert = _feed_check(mocker, christmas, watched={"AAPL"}, stored={})
    ingest_tasks.detect_feed_staleness.run()
    ingest_tasks.detect_feed_staleness.run()
    alert.assert_not_called()


def test_last_completed_trading_day_weekday_returns_previous_day():
    from app.tasks.ingest_tasks.ohlcv import _last_completed_trading_day
    assert _last_completed_trading_day(date(2026, 9, 4)) == date(2026, 9, 3)  # Fri -> Thu


def test_last_completed_trading_day_monday_skips_weekend():
    from app.tasks.ingest_tasks.ohlcv import _last_completed_trading_day
    assert _last_completed_trading_day(date(2026, 9, 7)) == date(2026, 9, 4)  # Mon -> Fri


def test_last_completed_trading_day_sunday_skips_back_to_friday():
    from app.tasks.ingest_tasks.ohlcv import _last_completed_trading_day
    assert _last_completed_trading_day(date(2026, 9, 6)) == date(2026, 9, 4)  # Sun -> Fri


def test_morning_backfill_runs_every_day_not_just_weekdays():
    """Regression for the real bug: Polygon flatly 403s "today" regardless
    of time of day (verified live), so the only way to close the gap left
    by a symbol's Friday close is for the 6am job to also run on Saturday
    (where _last_completed_trading_day already correctly resolves to
    Friday) instead of sitting on it until Monday."""
    from app.worker import celery_app
    entry = celery_app.conf.beat_schedule["morning-backfill"]
    assert entry["task"] == "app.tasks.ingest_tasks.morning_historical_backfill"
    assert entry["schedule"].hour == {6}
    assert entry["schedule"].minute == {0}
    assert entry["schedule"].day_of_week == set(range(7))  # every day, not "1-5"


def test_hourly_overview_priority_refresh_scheduled_every_hour_every_day():
    from app.worker import celery_app
    entry = celery_app.conf.beat_schedule["hourly-overview-priority-refresh"]
    assert entry["task"] == "app.tasks.ingest_tasks.hourly_overview_priority_refresh"
    assert entry["schedule"].minute == {0}
    assert entry["schedule"].hour == set(range(24))  # every hour
    assert entry["schedule"].day_of_week == set(range(7))  # every day


def test_no_after_close_daily_backfill_task():
    """Guard against reintroducing the after-close job: Polygon rejects a
    same-calendar-day request unconditionally (verified live: still 403s
    hours after close), so a job trying to fetch "today's" own close can
    never succeed no matter when in the evening it runs."""
    from app.worker import celery_app
    assert "after-close-daily-backfill" not in celery_app.conf.beat_schedule


def test_morning_historical_backfill_targets_previous_close(mocker):
    mocker.patch("app.tasks.ingest_tasks.ohlcv._eastern_today", return_value=date(2026, 9, 4))
    mocker.patch("ingest.universe.get_tradeable_universe", return_value=["AAPL"])
    mocker.patch("app.core.watchlist_priority.prioritize_symbols", return_value=["AAPL"])
    mock_backfill = mocker.patch("ingest.polygon_rest.backfill_symbol", mocker.AsyncMock(return_value=1))

    from app.tasks.ingest_tasks import morning_historical_backfill
    morning_historical_backfill()

    args = mock_backfill.call_args[0]
    assert args[0] == "AAPL"
    assert args[1] == "1d"
    assert args[2] == date(2026, 9, 3)  # from_date
    assert args[3] == date(2026, 9, 3)  # to_date


def _mock_priority_refresh_deps(mocker, watchlist=frozenset(), portfolio=frozenset(), reddit_top=()):
    mocker.patch("app.core.watchlist_priority.get_priority_symbols", return_value=set(watchlist))
    mocker.patch("app.tasks.ingest_tasks.ohlcv._get_portfolio_symbols", return_value=set(portfolio))
    mocker.patch("app.tasks.ingest_tasks.sentiment._get_reddit_top_symbols", mocker.AsyncMock(return_value=list(reddit_top)))
    return mocker.patch("ingest.alpaca_rest.fetch_daily_bars", mocker.AsyncMock(return_value=0))


def test_hourly_overview_priority_refresh_skips_already_fresh_symbols(mocker):
    """A normal hour where everything already has the freshest achievable
    bar must cost zero Polygon calls."""
    mocker.patch("app.tasks.ingest_tasks.ohlcv._eastern_today", return_value=date(2026, 9, 4))
    _mock_priority_refresh_deps(mocker)
    mocker.patch("app.tasks.ingest_tasks.ohlcv._has_fresh_daily_bar", return_value=True)
    mock_backfill = mocker.patch("ingest.polygon_rest.backfill_symbol", mocker.AsyncMock(return_value=1))

    from app.tasks.ingest_tasks import hourly_overview_priority_refresh
    hourly_overview_priority_refresh()

    mock_backfill.assert_not_called()


def test_hourly_overview_priority_refresh_backfills_stale_overview_symbols(mocker):
    mocker.patch("app.tasks.ingest_tasks.ohlcv._eastern_today", return_value=date(2026, 9, 4))
    _mock_priority_refresh_deps(mocker)
    mocker.patch("app.tasks.ingest_tasks.ohlcv._has_fresh_daily_bar", return_value=False)
    mock_backfill = mocker.patch("ingest.polygon_rest.backfill_symbol", mocker.AsyncMock(return_value=1))

    from app.tasks.ingest_tasks import hourly_overview_priority_refresh
    from app.tasks.ingest_tasks.ohlcv import _OVERVIEW_SYMBOLS
    hourly_overview_priority_refresh()

    called_symbols = {c.args[0] for c in mock_backfill.call_args_list}
    assert called_symbols == _OVERVIEW_SYMBOLS
    for c in mock_backfill.call_args_list:
        assert c.args[1] == "1d"
        assert c.args[2] == date(2026, 9, 3)  # from_date == to_date == last completed trading day
        assert c.args[3] == date(2026, 9, 3)


def test_hourly_overview_priority_refresh_includes_watchlist_symbols(mocker):
    """A symbol on a user's watchlist but not in the fixed Overview set
    (e.g. a stock in someone's Watchlist section) must also be kept fresh
    hourly, not just the hardcoded indices/sector ETFs."""
    mocker.patch("app.tasks.ingest_tasks.ohlcv._eastern_today", return_value=date(2026, 9, 4))
    _mock_priority_refresh_deps(mocker, watchlist={"ONDS"})
    mocker.patch("app.tasks.ingest_tasks.ohlcv._has_fresh_daily_bar",
                 side_effect=lambda symbol, _day: symbol != "ONDS")
    mock_backfill = mocker.patch("ingest.polygon_rest.backfill_symbol", mocker.AsyncMock(return_value=1))

    from app.tasks.ingest_tasks import hourly_overview_priority_refresh
    hourly_overview_priority_refresh()

    called_symbols = {c.args[0] for c in mock_backfill.call_args_list}
    assert called_symbols == {"ONDS"}


def test_hourly_overview_priority_refresh_includes_portfolio_symbols(mocker):
    mocker.patch("app.tasks.ingest_tasks.ohlcv._eastern_today", return_value=date(2026, 9, 4))
    _mock_priority_refresh_deps(mocker, portfolio={"TSLA"})
    mocker.patch("app.tasks.ingest_tasks.ohlcv._has_fresh_daily_bar",
                 side_effect=lambda symbol, _day: symbol != "TSLA")
    mock_backfill = mocker.patch("ingest.polygon_rest.backfill_symbol", mocker.AsyncMock(return_value=1))

    from app.tasks.ingest_tasks import hourly_overview_priority_refresh
    hourly_overview_priority_refresh()

    called_symbols = {c.args[0] for c in mock_backfill.call_args_list}
    assert called_symbols == {"TSLA"}


def test_hourly_overview_priority_refresh_includes_reddit_top_symbols(mocker):
    mocker.patch("app.tasks.ingest_tasks.ohlcv._eastern_today", return_value=date(2026, 9, 4))
    _mock_priority_refresh_deps(mocker, reddit_top=["GME"])
    mocker.patch("app.tasks.ingest_tasks.ohlcv._has_fresh_daily_bar",
                 side_effect=lambda symbol, _day: symbol != "GME")
    mock_backfill = mocker.patch("ingest.polygon_rest.backfill_symbol", mocker.AsyncMock(return_value=1))

    from app.tasks.ingest_tasks import hourly_overview_priority_refresh
    hourly_overview_priority_refresh()

    called_symbols = {c.args[0] for c in mock_backfill.call_args_list}
    assert called_symbols == {"GME"}


def test_hourly_overview_priority_refresh_dedupes_symbol_in_multiple_tiers(mocker):
    """A symbol that's e.g. both on the watchlist and in the portfolio must
    only be fetched once."""
    mocker.patch("app.tasks.ingest_tasks.ohlcv._eastern_today", return_value=date(2026, 9, 4))
    _mock_priority_refresh_deps(mocker, watchlist={"ONDS"}, portfolio={"ONDS"}, reddit_top=["ONDS"])
    mocker.patch("app.tasks.ingest_tasks.ohlcv._has_fresh_daily_bar",
                 side_effect=lambda symbol, _day: symbol != "ONDS")
    mock_backfill = mocker.patch("ingest.polygon_rest.backfill_symbol", mocker.AsyncMock(return_value=1))

    from app.tasks.ingest_tasks import hourly_overview_priority_refresh
    hourly_overview_priority_refresh()

    assert [c.args[0] for c in mock_backfill.call_args_list].count("ONDS") == 1


def test_hourly_overview_priority_refresh_fetches_same_day_alpaca_placeholder(mocker):
    """Every run also tries Alpaca for today's own bar across the whole
    priority list — the cheap, single-call path to today's price — before
    falling back to per-symbol Polygon backfill for the last completed day."""
    mocker.patch("app.tasks.ingest_tasks.ohlcv._eastern_today", return_value=date(2026, 9, 4))
    mock_fetch = _mock_priority_refresh_deps(mocker, watchlist={"ONDS"})
    mocker.patch("app.tasks.ingest_tasks.ohlcv._has_fresh_daily_bar", return_value=True)
    mocker.patch("ingest.polygon_rest.backfill_symbol", mocker.AsyncMock(return_value=1))

    from app.tasks.ingest_tasks import hourly_overview_priority_refresh
    from app.tasks.ingest_tasks.ohlcv import _OVERVIEW_SYMBOLS
    hourly_overview_priority_refresh()

    args = mock_fetch.call_args.args
    assert set(args[0]) == _OVERVIEW_SYMBOLS | {"ONDS"}
    assert args[1] == date(2026, 9, 4)  # today, not last completed trading day


def test_hourly_overview_priority_refresh_one_failure_does_not_stop_others(mocker):
    mocker.patch("app.tasks.ingest_tasks.ohlcv._eastern_today", return_value=date(2026, 9, 4))
    _mock_priority_refresh_deps(mocker)
    mocker.patch("app.tasks.ingest_tasks.ohlcv._has_fresh_daily_bar", return_value=False)
    mock_backfill = mocker.patch(
        "ingest.polygon_rest.backfill_symbol",
        mocker.AsyncMock(side_effect=RuntimeError("boom")),
    )

    from app.tasks.ingest_tasks import hourly_overview_priority_refresh
    from app.tasks.ingest_tasks.ohlcv import _OVERVIEW_SYMBOLS
    hourly_overview_priority_refresh()  # must not raise

    assert mock_backfill.call_count == len(_OVERVIEW_SYMBOLS)


def test_same_day_close_backfill_scheduled_after_close_weekdays():
    from app.worker import celery_app
    entry = celery_app.conf.beat_schedule["same-day-close-backfill"]
    assert entry["task"] == "app.tasks.ingest_tasks.same_day_close_backfill"
    assert entry["schedule"].hour == {16}
    assert entry["schedule"].minute == {15}
    assert entry["schedule"].day_of_week == {1, 2, 3, 4, 5}


def test_same_day_close_backfill_targets_today_not_last_completed_day(mocker):
    """Unlike morning_historical_backfill/hourly_overview_priority_refresh
    (which deliberately stay one day behind for Polygon), this task exists
    specifically to fetch *today's* own close via Alpaca."""
    mocker.patch("app.tasks.ingest_tasks.ohlcv._eastern_today", return_value=date(2026, 9, 15))
    mocker.patch("app.core.watchlist_priority.get_priority_symbols", return_value=set())
    mock_fetch = mocker.patch("ingest.alpaca_rest.fetch_daily_bars", mocker.AsyncMock(return_value=1))

    from app.tasks.ingest_tasks import same_day_close_backfill
    from app.tasks.ingest_tasks.ohlcv import _OVERVIEW_SYMBOLS
    same_day_close_backfill()

    args = mock_fetch.call_args.args
    assert set(args[0]) == _OVERVIEW_SYMBOLS
    assert args[1] == date(2026, 9, 15)


def test_same_day_close_backfill_includes_watchlist_symbols(mocker):
    mocker.patch("app.tasks.ingest_tasks.ohlcv._eastern_today", return_value=date(2026, 9, 15))
    mocker.patch("app.core.watchlist_priority.get_priority_symbols", return_value={"ONDS"})
    mock_fetch = mocker.patch("ingest.alpaca_rest.fetch_daily_bars", mocker.AsyncMock(return_value=1))

    from app.tasks.ingest_tasks import same_day_close_backfill
    same_day_close_backfill()

    called_symbols = set(mock_fetch.call_args.args[0])
    assert "ONDS" in called_symbols


def test_same_day_close_backfill_swallows_failures(mocker):
    mocker.patch("app.tasks.ingest_tasks.ohlcv._eastern_today", return_value=date(2026, 9, 15))
    mocker.patch("app.core.watchlist_priority.get_priority_symbols", return_value=set())
    mocker.patch(
        "ingest.alpaca_rest.fetch_daily_bars",
        mocker.AsyncMock(side_effect=RuntimeError("boom")),
    )

    from app.tasks.ingest_tasks import same_day_close_backfill
    same_day_close_backfill()  # must not raise


def test_nightly_options_chain_stops_on_403(mocker):
    """Polygon's /v3/snapshot/options 403s permanently when the plan lacks
    options entitlement (verified live), so one symbol's 403 means every
    remaining symbol would 403 too — looping through all of them is a
    wasted call per symbol, every run, forever. Mirrors the same guard
    already in options_flow_scan for the sibling /v3/trades/options 403."""
    import httpx

    mock_result = mocker.MagicMock()
    mock_result.fetchall.return_value = [("AAPL", 100), ("MSFT", 90), ("GOOG", 80)]
    mock_session = mocker.AsyncMock()
    mock_session.execute = mocker.AsyncMock(return_value=mock_result)
    mock_ctx = mocker.MagicMock()
    mock_ctx.__aenter__ = mocker.AsyncMock(return_value=mock_session)
    mock_ctx.__aexit__ = mocker.AsyncMock(return_value=False)
    mocker.patch("app.core.database.AsyncSessionLocal", return_value=mock_ctx)
    mocker.patch("app.core.watchlist_priority.prioritize_symbols",
                 return_value=["AAPL", "MSFT", "GOOG"])

    request = httpx.Request("GET", "https://api.polygon.io/v3/snapshot/options/AAPL")
    response = httpx.Response(403, request=request)
    mock_ingest = mocker.patch(
        "ingest.options_chain.ingest_options_chain",
        mocker.AsyncMock(side_effect=httpx.HTTPStatusError(
            "403", request=request, response=response)),
    )

    from app.tasks.ingest_tasks import nightly_options_chain
    nightly_options_chain()

    assert mock_ingest.call_count == 1


def test_nightly_fmp_ratios_cleanup_deletes_via_session(mocker):
    """fmp_ratios_cache has no TTL and is only ever looked up by day == today
    (ingest/fmp_ratios.py), so this task is what keeps it from growing
    unbounded — confirm it runs delete_stale_fmp_ratios_cache inside an
    AsyncSessionLocal session and logs the count."""
    mock_session = mocker.AsyncMock()
    mock_ctx = mocker.MagicMock()
    mock_ctx.__aenter__ = mocker.AsyncMock(return_value=mock_session)
    mock_ctx.__aexit__ = mocker.AsyncMock(return_value=False)
    mocker.patch("app.core.database.AsyncSessionLocal", return_value=mock_ctx)
    delete = mocker.patch("ingest.fmp_ratios.delete_stale_fmp_ratios_cache",
                           mocker.AsyncMock(return_value=17))

    from app.tasks.ingest_tasks import nightly_fmp_ratios_cleanup
    nightly_fmp_ratios_cleanup()

    delete.assert_awaited_once_with(mock_session)


def _mock_async_session(mocker):
    mock_session = mocker.AsyncMock()
    mock_ctx = mocker.MagicMock()
    mock_ctx.__aenter__ = mocker.AsyncMock(return_value=mock_session)
    mock_ctx.__aexit__ = mocker.AsyncMock(return_value=False)
    mocker.patch("app.core.database.AsyncSessionLocal", return_value=mock_ctx)
    return mock_session


def test_hourly_vix_refresh_scheduled_every_hour_every_day():
    from app.worker import celery_app
    entry = celery_app.conf.beat_schedule["hourly-vix-refresh"]
    assert entry["task"] == "app.tasks.ingest_tasks.hourly_vix_refresh"
    assert entry["schedule"].minute == {0}
    assert entry["schedule"].hour == set(range(24))
    assert entry["schedule"].day_of_week == set(range(7))


def test_hourly_vix_refresh_prefers_fmp_and_writes_redis_plus_db(mocker):
    _mock_async_session(mocker)
    mock_setex = mocker.patch("app.core.redis_client.redis_client.setex")
    mocker.patch("ingest.fmp_macro.fetch_vix_quote",
                  mocker.AsyncMock(return_value={"date": "2026-09-11", "series_id": "VIXCLS", "value": 15.75}))
    fred_fallback = mocker.patch("ingest.fred.fetch_series", mocker.AsyncMock())
    write = mocker.patch("ingest.fred.write_macro_observations", mocker.AsyncMock(return_value=1))

    from app.tasks.ingest_tasks import hourly_vix_refresh
    hourly_vix_refresh()

    fred_fallback.assert_not_called()  # FMP succeeded, FRED never touched
    write.assert_awaited_once_with(
        [{"date": "2026-09-11", "series_id": "VIXCLS", "value": 15.75}], mocker.ANY)
    assert mock_setex.call_args[0][0] == "macro:VIXCLS"


def test_hourly_vix_refresh_falls_back_to_fred_when_fmp_empty(mocker):
    _mock_async_session(mocker)
    mocker.patch("app.core.redis_client.redis_client.setex")
    mocker.patch("ingest.fmp_macro.fetch_vix_quote", mocker.AsyncMock(return_value=None))
    fred_fetch = mocker.patch(
        "ingest.fred.fetch_series",
        mocker.AsyncMock(return_value=[{"date": "2026-09-10", "series_id": "VIXCLS", "value": 17.84}]))
    write = mocker.patch("ingest.fred.write_macro_observations", mocker.AsyncMock(return_value=1))

    from app.tasks.ingest_tasks import hourly_vix_refresh
    hourly_vix_refresh()

    fred_fetch.assert_awaited_once()
    write.assert_awaited_once_with(
        [{"date": "2026-09-10", "series_id": "VIXCLS", "value": 17.84}], mocker.ANY)


def test_hourly_vix_refresh_falls_back_to_fred_when_fmp_raises(mocker):
    _mock_async_session(mocker)
    mocker.patch("app.core.redis_client.redis_client.setex")
    mocker.patch("ingest.fmp_macro.fetch_vix_quote", mocker.AsyncMock(side_effect=RuntimeError("FMP down")))
    fred_fetch = mocker.patch(
        "ingest.fred.fetch_series",
        mocker.AsyncMock(return_value=[{"date": "2026-09-10", "series_id": "VIXCLS", "value": 17.84}]))
    mocker.patch("ingest.fred.write_macro_observations", mocker.AsyncMock(return_value=1))

    from app.tasks.ingest_tasks import hourly_vix_refresh
    hourly_vix_refresh()

    fred_fetch.assert_awaited_once()


def test_nightly_macro_refresh_prefers_fmp_treasury_rates(mocker):
    _mock_async_session(mocker)
    mocker.patch("app.core.redis_client.redis_client.setex")
    mocker.patch("ingest.fmp_macro.fetch_vix_quote", mocker.AsyncMock(return_value=None))
    mocker.patch("ingest.fred.fetch_series", mocker.AsyncMock(return_value=[]))
    fmp_rows = [{"date": "2026-09-10", "series_id": "DGS2", "value": 4.56}]
    mocker.patch("ingest.fmp_macro.fetch_treasury_rates", mocker.AsyncMock(return_value=fmp_rows))
    write = mocker.patch("ingest.fred.write_macro_observations", mocker.AsyncMock(return_value=1))
    fred_series_fallback = mocker.patch("ingest.fred.ingest_macro_series", mocker.AsyncMock())

    from app.tasks.ingest_tasks import nightly_macro_refresh
    nightly_macro_refresh()

    write.assert_awaited_once_with(fmp_rows, mocker.ANY)
    fred_series_fallback.assert_not_called()


def test_nightly_macro_refresh_falls_back_to_fred_yields_when_fmp_empty(mocker):
    _mock_async_session(mocker)
    mocker.patch("app.core.redis_client.redis_client.setex")
    mocker.patch("ingest.fmp_macro.fetch_vix_quote", mocker.AsyncMock(return_value=None))
    mocker.patch("ingest.fred.fetch_series", mocker.AsyncMock(return_value=[]))
    mocker.patch("ingest.fmp_macro.fetch_treasury_rates", mocker.AsyncMock(return_value=[]))
    fred_series_fallback = mocker.patch(
        "ingest.fred.ingest_macro_series", mocker.AsyncMock(return_value=3))

    from app.tasks.ingest_tasks import nightly_macro_refresh
    nightly_macro_refresh()

    fred_series_fallback.assert_awaited_once()
    args = fred_series_fallback.call_args[0]
    assert args[0] == ["DGS2", "DGS10", "DGS30"]


def test_hourly_yield_refresh_writes_fmp_treasury_rates(mocker):
    _mock_async_session(mocker)
    fmp_rows = [{"date": "2026-11-02", "series_id": "DGS10", "value": 4.94}]
    mocker.patch("ingest.fmp_macro.fetch_treasury_rates", mocker.AsyncMock(return_value=fmp_rows))
    write = mocker.patch("ingest.fred.write_macro_observations", mocker.AsyncMock(return_value=1))

    from app.tasks.ingest_tasks import hourly_yield_refresh
    hourly_yield_refresh()

    write.assert_awaited_once_with(fmp_rows, mocker.ANY)


def test_hourly_yield_refresh_scheduled_hourly_on_weekdays_only():
    from app.worker import celery_app
    entry = celery_app.conf.beat_schedule["hourly-yield-refresh"]
    assert entry["task"] == "app.tasks.ingest_tasks.hourly_yield_refresh"
    assert entry["schedule"].minute == {5}
    assert entry["schedule"].hour == set(range(24))
    assert entry["schedule"].day_of_week == {1, 2, 3, 4, 5}  # Mon-Fri, no weekends


def test_refresh_yields_falls_back_to_fred_when_fmp_raises(mocker):
    import asyncio
    from datetime import date
    mocker.patch("ingest.fmp_macro.fetch_treasury_rates",
                 mocker.AsyncMock(side_effect=RuntimeError("fmp down")))
    write = mocker.patch("ingest.fred.write_macro_observations", mocker.AsyncMock())
    fred = mocker.patch("ingest.fred.ingest_macro_series", mocker.AsyncMock(return_value=3))

    from app.tasks.ingest_tasks.macro import _refresh_yields
    assert asyncio.run(_refresh_yields(mocker.AsyncMock(), date(2026, 11, 1))) == 3

    write.assert_not_awaited()
    assert fred.call_args[0][0] == ["DGS2", "DGS10", "DGS30"]


def test_hourly_yield_refresh_does_not_raise_when_every_provider_fails(mocker):
    """A raise here fails the VIX -> yields -> regime chain, so regime goes stale too."""
    _mock_async_session(mocker)
    mocker.patch("ingest.fmp_macro.fetch_treasury_rates",
                 mocker.AsyncMock(side_effect=RuntimeError("fmp down")))
    mocker.patch("ingest.fred.ingest_macro_series",
                 mocker.AsyncMock(side_effect=RuntimeError("fred down")))

    from app.tasks.ingest_tasks import hourly_yield_refresh
    hourly_yield_refresh()


def test_hourly_yield_refresh_does_not_raise_when_db_write_fails(mocker):
    _mock_async_session(mocker)
    mocker.patch("ingest.fmp_macro.fetch_treasury_rates", mocker.AsyncMock(
        return_value=[{"date": "2026-11-02", "series_id": "DGS10", "value": 4.94}]))
    mocker.patch("ingest.fred.write_macro_observations",
                 mocker.AsyncMock(side_effect=RuntimeError("db down")))

    from app.tasks.ingest_tasks import hourly_yield_refresh
    hourly_yield_refresh()


def test_get_portfolio_symbols_empty_when_broker_disabled(mocker):
    mocker.patch("execution.broker.broker_enabled", return_value=False)

    from app.tasks.ingest_tasks.ohlcv import _get_portfolio_symbols
    assert _get_portfolio_symbols() == set()


def test_get_portfolio_symbols_from_live_positions(mocker):
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    mock_broker = mocker.MagicMock()
    mock_broker.get_positions.return_value = [{"symbol": "AAPL"}, {"symbol": "TSLA"}]
    mocker.patch("execution.broker.AlpacaBroker", return_value=mock_broker)

    from app.tasks.ingest_tasks.ohlcv import _get_portfolio_symbols
    assert _get_portfolio_symbols() == {"AAPL", "TSLA"}


def test_get_portfolio_symbols_empty_on_broker_error(mocker):
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    mocker.patch("execution.broker.AlpacaBroker", side_effect=RuntimeError("boom"))

    from app.tasks.ingest_tasks.ohlcv import _get_portfolio_symbols
    assert _get_portfolio_symbols() == set()


def test_get_reddit_top_symbols_ranked_by_mentions_descending(mocker):
    import asyncio
    by_ticker = {
        "GME": {"ticker": "GME", "mentions": 500},
        "AMC": {"ticker": "AMC", "mentions": 900},
        "ONDS": {"ticker": "ONDS", "mentions": 10},
    }
    mocker.patch("ingest.social_sentiment.fetch_apewisdom", mocker.AsyncMock(return_value=by_ticker))

    from app.tasks.ingest_tasks.sentiment import _get_reddit_top_symbols
    result = asyncio.run(_get_reddit_top_symbols(2))

    assert result == ["AMC", "GME"]


def test_get_reddit_top_symbols_empty_on_fetch_error(mocker):
    import asyncio
    mocker.patch("ingest.social_sentiment.fetch_apewisdom", mocker.AsyncMock(side_effect=RuntimeError("boom")))

    from app.tasks.ingest_tasks.sentiment import _get_reddit_top_symbols
    assert asyncio.run(_get_reddit_top_symbols(50)) == []


def test_worker_ready_triggers_priority_refresh_on_startup(mocker):
    from app.worker import _run_priority_refresh_on_startup, celery_app
    mock_send = mocker.patch.object(celery_app, "send_task")

    _run_priority_refresh_on_startup()

    mock_send.assert_called_once_with("app.tasks.ingest_tasks.hourly_overview_priority_refresh")


def test_failed_universe_sync_alerts(mocker):
    """External audit DQ-3: a refused provider response must not pass silently."""
    mocker.patch("ingest.universe.sync_universe", mocker.AsyncMock(side_effect=ValueError("too few")))
    on_failure = mocker.patch("app.tasks.failure_handling._on_failure")
    from app.tasks.ingest_tasks import nightly_universe_sync
    with pytest.raises(ValueError):
        nightly_universe_sync()
    assert on_failure.call_args[0][0] == "nightly_universe_sync"
