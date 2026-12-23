"""Shared US-market calendar helpers — previously duplicated in
app/api/data/ and app/tasks/ingest_tasks/ (audit 2026-09-25 §3.3)."""
import logging
from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from app.core.config import settings

logger = logging.getLogger(__name__)


def eastern_today() -> date:
    """Today per the US market calendar, not the server's local/UTC clock.
    UTC crosses into a new date hours before US/Eastern does, which let
    last_completed_trading_day return a date Polygon still considers
    in-progress (403)."""
    return datetime.now(ZoneInfo(settings.TZ)).date()


# NYSE full-day closures (early closes are still market days). Extend each
# year — test_market_calendar fails once the current year isn't listed.
NYSE_HOLIDAYS = frozenset({
    date(2026, 1, 1), date(2026, 1, 19), date(2026, 2, 16), date(2026, 4, 3),
    date(2026, 5, 25), date(2026, 6, 19), date(2026, 7, 3), date(2026, 9, 7),
    date(2026, 11, 26), date(2026, 12, 25),
    date(2027, 1, 1), date(2027, 1, 18), date(2027, 2, 15), date(2027, 3, 26),
    date(2027, 5, 31), date(2027, 6, 18), date(2027, 7, 5), date(2027, 9, 6),
    date(2027, 11, 25), date(2027, 12, 24),
})


@lru_cache
def _warn_if_holidays_missing(year: int) -> None:
    """Once per year per process: a year absent from NYSE_HOLIDAYS treats every
    holiday as a market day, so ingestion requests closed dates (Polygon 403s)."""
    if not any(h.year == year for h in NYSE_HOLIDAYS):
        logger.warning("NYSE_HOLIDAYS has no entries for %d — holidays will be treated as market days", year)


def is_market_day(d: date) -> bool:
    """A weekday the NYSE is open (full or early-close session)."""
    _warn_if_holidays_missing(eastern_today().year)
    return d.weekday() < 5 and d not in NYSE_HOLIDAYS


def last_completed_trading_day(today: date) -> date:
    """Most recent market day before today (skips weekends and NYSE holidays).
    Our Polygon plan is EOD-only — it 403s on the current calendar date
    regardless of time of day (confirmed live: still 403s hours after
    close) — so ingestion must never request it."""
    d = today - timedelta(days=1)
    while not is_market_day(d):
        d -= timedelta(days=1)
    return d
