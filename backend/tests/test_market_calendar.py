"""US market-day calendar: weekends and NYSE full-day holidays are not market days."""
import logging
from datetime import date

from app.core import market_calendar
from app.core.market_calendar import (
    NYSE_HOLIDAYS,
    eastern_today,
    is_market_day,
    last_completed_trading_day,
)


def test_weekdays_are_market_days():
    assert is_market_day(date(2026, 11, 27))   # Friday after Thanksgiving (early close, still open)
    assert is_market_day(date(2026, 11, 30))   # Monday


def test_weekends_are_not_market_days():
    assert not is_market_day(date(2026, 11, 28))   # Saturday
    assert not is_market_day(date(2026, 11, 29))   # Sunday


def test_nyse_holidays_are_not_market_days():
    assert not is_market_day(date(2026, 11, 26))   # Thanksgiving
    assert not is_market_day(date(2026, 4, 3))     # Good Friday
    assert not is_market_day(date(2026, 7, 3))     # Independence Day observed (Jul 4 is a Saturday)
    assert not is_market_day(date(2027, 12, 24))   # Christmas observed (Dec 25 is a Saturday)


def test_holiday_list_covers_the_current_year():
    """Fails once the hard-coded list runs out — extend NYSE_HOLIDAYS for the new year."""
    year = eastern_today().year
    assert any(d.year == year for d in NYSE_HOLIDAYS), f"add NYSE holidays for {year}"


def test_last_completed_trading_day_skips_nyse_holidays():
    assert last_completed_trading_day(date(2026, 11, 27)) == date(2026, 11, 25)  # Fri after Thanksgiving -> Wed
    assert last_completed_trading_day(date(2026, 9, 8)) == date(2026, 9, 4)      # Tue after Labor Day -> Fri


def test_last_completed_trading_day_crosses_year_boundary_past_new_years():
    assert last_completed_trading_day(date(2027, 1, 2)) == date(2026, 12, 31)  # Sat -> skips Jan 1 holiday -> Thu


def test_last_completed_trading_day_monday_holiday_returns_prior_friday():
    assert last_completed_trading_day(date(2027, 1, 18)) == date(2027, 1, 15)  # MLK Day Mon -> Fri


def test_last_completed_trading_day_skips_monday_holiday():
    assert last_completed_trading_day(date(2027, 1, 19)) == date(2027, 1, 15)  # Tue after MLK Day -> Fri


def test_missing_holiday_year_logs_warning(mocker, caplog):
    market_calendar._warn_if_holidays_missing.cache_clear()
    mocker.patch.object(market_calendar, "eastern_today", return_value=date(2099, 6, 1))
    with caplog.at_level(logging.WARNING, logger="app.core.market_calendar"):
        is_market_day(date(2099, 6, 1))
        is_market_day(date(2099, 6, 2))
    assert [r.getMessage() for r in caplog.records] == [
        "NYSE_HOLIDAYS has no entries for 2099 — holidays will be treated as market days"
    ]
    market_calendar._warn_if_holidays_missing.cache_clear()


def test_listed_holiday_year_does_not_warn(mocker, caplog):
    market_calendar._warn_if_holidays_missing.cache_clear()
    mocker.patch.object(market_calendar, "eastern_today", return_value=date(2026, 6, 1))
    with caplog.at_level(logging.WARNING, logger="app.core.market_calendar"):
        is_market_day(date(2026, 6, 1))
    assert caplog.records == []
