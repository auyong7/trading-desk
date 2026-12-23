"""
Go-live gate (external audit CO-1): what must hold before the platform may
switch from paper to live. Every figure comes from this platform's own records
or from the broker, never from the caller.
"""
import logging
from datetime import date

from sqlalchemy import text

from app.core.alerting import TEST_VALID_DAYS, verified_channels
from execution import circuit_breaker
from execution.validation import MIN_PAPER_DAYS

logger = logging.getLogger(__name__)

# Paper results from before the external-audit fixes don't count as evidence.
EVIDENCE_START = date(2026, 12, 23)
MIN_CLOSED_TRADES = 20


def paper_evidence(conn, since: date = EVIDENCE_START) -> dict:
    """Paper track record since `since`, from daily closing equity (weekdays, ET)."""
    rows = conn.execute(text("""
        SELECT DISTINCT ON (day) day, equity FROM (
            SELECT time, equity, (time AT TIME ZONE 'America/New_York')::date AS day
            FROM equity_snapshots WHERE paper AND equity > 0
        ) s
        WHERE day >= :since AND EXTRACT(ISODOW FROM day) < 6
        ORDER BY day, time DESC
    """), {"since": since}).fetchall()
    closed = conn.execute(text("""
        SELECT COUNT(*) FROM trades
        WHERE paper AND superseded_at IS NULL
          AND (entry_date AT TIME ZONE 'America/New_York')::date >= :since
    """), {"since": since}).scalar()

    equity = [float(r.equity) for r in rows]
    peak = drawdown = 0.0
    for value in equity:
        peak = max(peak, value)
        drawdown = max(drawdown, (peak - value) / peak * 100)
    return {
        "market_days": len(equity),
        "closed_trades": int(closed or 0),
        "return_pct": round((equity[-1] / equity[0] - 1) * 100, 2) if equity else 0.0,
        "max_drawdown_pct": round(drawdown, 2),
    }


def _check(name: str, passed: bool, detail: str) -> dict:
    return {"check": name, "passed": passed, "detail": detail}


def _book_check(label: str, api_key: str | None, secret_key: str | None, paper: bool) -> dict:
    """The account answers with these credentials and holds nothing."""
    name = f"{label} account reachable, with no positions or open orders"
    if not api_key or not secret_key:
        return _check(name, False, "credentials are not configured")
    from alpaca.trading.client import TradingClient

    from execution.broker import _TIMEOUT_SECONDS, _TimeoutHTTPAdapter
    try:
        client = TradingClient(api_key, secret_key, paper=paper)
        client._session.mount("https://", _TimeoutHTTPAdapter(timeout=_TIMEOUT_SECONDS))
        client.get_account()
        positions, orders = len(client.get_all_positions()), len(client.get_orders())
    except Exception:
        # The exception can quote the request, so it goes to the log only.
        logger.exception("Go-live check could not read the %s account", label.lower())
        return _check(name, False, "Alpaca rejected the credentials or did not answer; see server logs")
    return _check(name, not positions and not orders,
                  f"{positions} positions, {orders} open orders")


def readiness_checks(conn) -> list[dict]:
    """Every check that needs no live credentials."""
    from app.core.system_settings import get_effective_setting
    evidence = paper_evidence(conn)
    halted = circuit_breaker.is_halted()
    limit = circuit_breaker.DRAWDOWN_LIMIT_PCT
    channels = verified_channels()
    return [
        _check(f"At least {MIN_PAPER_DAYS} paper market days since {EVIDENCE_START}",
               evidence["market_days"] >= MIN_PAPER_DAYS, f"{evidence['market_days']} days"),
        _check(f"At least {MIN_CLOSED_TRADES} closed paper trades",
               evidence["closed_trades"] >= MIN_CLOSED_TRADES, f"{evidence['closed_trades']} trades"),
        _check("Positive paper return", evidence["return_pct"] > 0, f"{evidence['return_pct']}%"),
        _check(f"Paper drawdown below {limit}%", evidence["max_drawdown_pct"] < limit,
               f"{evidence['max_drawdown_pct']}%"),
        _check("Trading is not halted", halted is None, halted or "not halted"),
        _check(f"An alert channel tested in the last {TEST_VALID_DAYS} days (System Status page)",
               bool(channels), ", ".join(channels) or "none"),
        _book_check("Paper", get_effective_setting("ALPACA_API_KEY"),
                    get_effective_setting("ALPACA_SECRET_KEY"), paper=True),
    ]


def live_account_check(api_key: str, secret_key: str) -> dict:
    return _book_check("Live", api_key, secret_key, paper=False)
