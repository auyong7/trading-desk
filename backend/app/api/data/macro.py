"""/data endpoints: macro."""
import asyncio
import logging
from datetime import date, timedelta
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text

from app.api.data import _backfill
from app.core.auth import get_current_user
from app.core.config import settings
from app.core.database import sync_engine

router = APIRouter()
logger = logging.getLogger(__name__)


# ─── Macro / Fundamentals ────────────────────────────────────────────────────

def _backfill_missing_macro_series(series: str) -> None:
    """On first request for a FRED series with no rows yet, fetch and store
    it (app/tasks/ingest_tasks/'s nightly job otherwise only covers the
    4 series the Overview page needs, and only once a day)."""
    if not settings.FRED_API_KEY:
        return
    cooldown_key = f"macro_backfill_tried:{series}"
    if not _backfill._reserve_cooldown(cooldown_key, _backfill._BACKFILL_COOLDOWN_SECONDS):
        return

    from app.core.database import AsyncSessionLocal
    from ingest.fred import ingest_macro_series

    async def _run():
        async with AsyncSessionLocal() as session:
            await ingest_macro_series([series], session, observation_start=date.today() - timedelta(days=7))

    asyncio.run(_run())


@router.get("/macro")
def get_macro(
    series: str,
    from_date: date | None = Query(default=None, alias="from"),
    to_date: date | None = Query(default=None, alias="to"),
    limit: int = Query(default=500, le=2000),
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    Return FRED macro series from the fundamentals table.
    GET /data/macro?series=DGS10&from=2024-01-01
    """
    filters = ["symbol = :series", "period IS NOT NULL"]
    params: dict = {"series": series.upper(), "limit": limit}

    if from_date:
        filters.append("report_date >= :from_date")
        params["from_date"] = from_date.isoformat()
    if to_date:
        filters.append("report_date <= :to_date")
        params["to_date"] = to_date.isoformat()

    where = " AND ".join(filters)
    sql = text(f"""
        SELECT report_date, eps AS value
        FROM fundamentals
        WHERE {where}
        ORDER BY report_date ASC
        LIMIT :limit
    """)

    with sync_engine.connect() as conn:
        rows = conn.execute(sql, params).fetchall()

    # Mirrors /data/ohlcv's staleness check (line ~278): a series can have
    # rows yet still be stuck on a close from before an extended outage,
    # since nightly_macro_refresh/hourly_vix_refresh are the only things
    # that normally keep it current. Only applies to an unbounded "latest"
    # request (to_date is None) — a caller asking for a specific historical
    # range isn't asking for today's value, so staleness doesn't apply.
    stale = (
        to_date is None and bool(rows)
        and rows[-1][0] < _backfill._last_completed_trading_day(_backfill._eastern_today()) - timedelta(days=1)
    )

    if not rows or stale:
        try:
            _backfill_missing_macro_series(series.upper())
        except Exception as exc:
            logger.warning("On-demand macro backfill failed for %s: %s", series, exc)
        else:
            with sync_engine.connect() as conn:
                rows = conn.execute(sql, params).fetchall()

    return {
        "series": series.upper(),
        "count": len(rows),
        "observations": [
            {"date": str(r[0]), "value": float(r[1]) if r[1] is not None else None}
            for r in rows
        ],
    }
