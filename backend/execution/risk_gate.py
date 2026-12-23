"""
Pre-trade RiskGate (master plan §8.4 + §11.3): all 13 checks run on every
order intent before submission; any hard failure blocks the order.

Checks that depend on data the platform doesn't reliably have yet fail OPEN
with an explicit `data_unavailable` note (sector metadata for unmapped
symbols, live quotes for spread on LIMIT orders only — a market order with no
cached quote fails CLOSED, beta/correlation history) — everything else fails
CLOSED. Sector concentration is enforced whenever symbol_metadata has a
sector for the order symbol. Each check returns {name, passed, detail} so
rejections are fully explainable.
"""
import json
import logging
from datetime import date, datetime
from datetime import time as dt_time
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy import text

from analysis.returns import daily_returns_frame
from app.core.config import settings
from app.core.database import sync_engine
from app.core.redis_client import redis_client
from execution import circuit_breaker

logger = logging.getLogger(__name__)

MAX_POSITION_PCT = 10.0        # max 10% of portfolio per name
MAX_SECTOR_PCT = 40.0          # max 40% per sector
EARNINGS_BLACKOUT_DAYS = 2     # no new entries within 2 days of a report
MIN_AVG_VOLUME = 500_000       # shares/day, 20-day average
MAX_SPREAD_PCT = 0.5           # max bid-ask spread
# The live quote feed is Alpaca's IEX-only stream (ingest/alpaca_websocket.py),
# not the full SIP consolidated tape — IEX is a low-single-digit share of US
# equity volume, so its quoted spread can understate the true consolidated
# spread, especially in volatile conditions (compliance audit 2026-09-20
# P3-1 / ranking #6). Until the platform upgrades to a SIP-consolidated feed,
# scale the observed spread up by this margin before comparing it against
# MAX_SPREAD_PCT, so a market order isn't cleared on a reading that
# understates the real cost of crossing the spread.
IEX_SPREAD_SAFETY_MARGIN = 1.5
MAX_PORTFOLIO_BETA = 1.5
MAX_CORRELATION = 0.85

# A buy limit this far above the live price was priced off a stale level: it
# fills at once at market and the setup's stop/target geometry no longer holds
# (AAOI 2026-11-25: limit 38.20 vs a 34.60 fill, ~10% above).
MAX_LIMIT_ABOVE_PRICE_PCT = 3.0

WASH_SALE_WINDOW_DAYS = 30     # §11.3: no re-entry within 30 days of a loss exit

EARNINGS_CALENDAR_KEY = "earnings:calendar"   # Redis hash {symbol: report_date}
_RETURN_WINDOW = 60                           # days for beta / correlation


def _check(name: str, passed: bool, detail: str) -> dict:
    return {"name": name, "passed": bool(passed), "detail": detail,
            "checked": "data_unavailable" not in detail}


def _daily_returns(symbols: list[str], window: int = _RETURN_WINDOW) -> pd.DataFrame:
    return daily_returns_frame(symbols, window)


def _open_buy_exposure(open_orders: list[dict], account: dict, broker=None) -> list[dict]:
    """Unfilled buys in the shape of positions, so that exposure checks count them.
    A market order is priced at the last trade; if there is none it counts at
    the position cap, the most it could have been admitted at."""
    exposure = []
    for o in open_orders:
        if o["side"] != "buy":
            continue
        try:
            value = o["remaining_qty"] * (o["limit_price"] or broker.get_latest_price(o["symbol"]))
        except Exception as exc:
            logger.warning("Open buy in %s has no price, counting it at the cap: %s",
                           o["symbol"], exc)
            value = (account.get("equity") or 0) * MAX_POSITION_PCT / 100
        exposure.append({"symbol": o["symbol"], "market_value": value})
    return exposure


class RiskGate:
    """Runs the 13 pre-trade checks (§8.4, the §11.3 wash-sale guard, and the
    stop-vs-live-price guard)."""

    def check_all(self, intent: dict, account: dict, positions: list[dict],
                  broker=None, open_orders: list[dict] | None = None) -> dict:
        """
        intent: {symbol, side, notional, entry_price}
        open_orders: broker order dicts; unfilled buys count as exposure in the
        size, sector and beta checks.
        account: broker account dict; positions: broker position dicts.
        broker: optional AlpacaBroker — when given, check_market_hours uses
        its authoritative clock instead of a local weekday+hours guess.
        """
        exposure = positions + _open_buy_exposure(open_orders or [], account, broker)
        symbols = sorted({intent["symbol"], *(p["symbol"] for p in exposure), "SPY"})
        returns = _daily_returns(symbols)
        checks = [
            self.check_halt(),
            self.check_position_size(intent, account, exposure),
            self.check_buying_power(intent, account),
            self.check_sector_concentration(intent, exposure, account),
            self.check_earnings_blackout(intent),
            self.check_market_hours(intent, broker=broker),
            self.check_liquidity(intent),
            self.check_spread(intent),
            self.check_portfolio_beta(intent, exposure, account, returns=returns),
            self.check_correlation(intent, positions, returns=returns),
            self.check_drawdown(account, broker=broker),
            self.check_wash_sale(intent, account),
            self.check_stop_below_price(intent, broker=broker),
        ]
        return {"passed": all(c["passed"] for c in checks), "checks": checks}

    # 1 — daily loss / manual halt (fail closed)
    def check_halt(self) -> dict:
        reason = circuit_breaker.is_halted()
        return _check("automation_halt", reason is None,
                      f"halted: {reason}" if reason else "no active halt")

    # 2 — max position size incl. what is already held or on order (fail closed)
    def check_position_size(self, intent: dict, account: dict,
                            positions: list[dict] | None = None) -> dict:
        equity = account.get("equity") or 0
        if equity <= 0:
            return _check("position_size", False, "account equity unavailable")
        existing = sum(float(p.get("market_value") or 0) for p in positions or []
                       if p["symbol"] == intent["symbol"])
        pct = (existing + intent["notional"]) / equity * 100
        return _check("position_size", pct <= MAX_POSITION_PCT,
                      f"{intent['symbol']} is {pct:.2f}% of equity incl. order "
                      f"(limit {MAX_POSITION_PCT}%)")

    # 3 — buying power (fail closed): position sizing caps against equity
    # alone can still exceed actual purchasing power once margin used by
    # other positions/pending orders is accounted for — reject before the
    # broker does instead of relying on its rejection (trading-audit 2026-09-05)
    def check_buying_power(self, intent: dict, account: dict) -> dict:
        buying_power = account.get("buying_power")
        if buying_power is None:
            return _check("buying_power", False, "account buying power unavailable")
        return _check("buying_power", intent["notional"] <= buying_power,
                      f"order notional ${intent['notional']:,.2f} exceeds "
                      f"buying power ${buying_power:,.2f}")

    # 4 — sector concentration (fails open only for symbols without metadata)
    def check_sector_concentration(self, intent: dict, positions: list[dict],
                                   account: dict) -> dict:
        from ingest.sectors import get_sectors
        equity = account.get("equity") or 0
        if equity <= 0:
            return _check("sector_concentration", False, "account equity unavailable")
        symbols = [p["symbol"] for p in positions] + [intent["symbol"]]
        with sync_engine.connect() as conn:
            sectors = get_sectors(conn, symbols)
        order_sector = sectors.get(intent["symbol"])
        if order_sector is None:
            return _check("sector_concentration", True,
                          f"data_unavailable: no sector metadata for {intent['symbol']}; "
                          f"limit {MAX_SECTOR_PCT}% unenforced")
        exposure = intent["notional"] + sum(
            float(p.get("market_value") or 0) for p in positions
            if sectors.get(p["symbol"]) == order_sector
        )
        pct = exposure / equity * 100
        return _check("sector_concentration", pct <= MAX_SECTOR_PCT,
                      f"{order_sector} exposure {pct:.2f}% incl. order "
                      f"(limit {MAX_SECTOR_PCT}%)")

    # 5 — earnings blackout (fails open with note when the calendar is uncached)
    def check_earnings_blackout(self, intent: dict) -> dict:
        raw = redis_client.hget(EARNINGS_CALENDAR_KEY, intent["symbol"])
        if raw is None:
            return _check("earnings_blackout", True,
                          "data_unavailable: no cached earnings date for symbol")
        try:
            report = date.fromisoformat(raw if isinstance(raw, str) else raw.decode())
        except ValueError:
            return _check("earnings_blackout", True, "data_unavailable: unparseable date")
        days_until = (report - date.today()).days
        if 0 <= days_until <= EARNINGS_BLACKOUT_DAYS:
            return _check("earnings_blackout", False,
                          f"earnings in {days_until} day(s) ({report}) — blackout window")
        return _check("earnings_blackout", True, f"next earnings {report}")

    # 6 — market hours for market orders (fail closed); prefers the broker's
    # authoritative clock (accounts for holidays) and falls back to a local
    # weekday+hours guess if no broker is given or its clock call fails
    def check_market_hours(self, intent: dict, broker=None) -> dict:
        if intent.get("order_type", "market") != "market":
            return _check("market_hours", True, "limit order — off-hours allowed")
        if broker is not None:
            try:
                is_open = broker.get_clock()["is_open"]
                return _check("market_hours", is_open,
                              f"market {'open' if is_open else 'closed'} (broker clock)")
            except Exception as exc:
                logger.warning("Broker clock check failed, falling back to local "
                               "calendar: %s", exc)
        now_et = datetime.now(ZoneInfo(settings.TZ))
        is_open = (now_et.weekday() < 5
                   and dt_time(9, 30) <= now_et.time() <= dt_time(16, 0))
        return _check("market_hours", is_open,
                      f"market {'open' if is_open else 'closed'} "
                      f"({now_et.strftime('%a %H:%M')} ET)")

    # 7 — minimum liquidity (fail closed)
    def check_liquidity(self, intent: dict) -> dict:
        with sync_engine.connect() as conn:
            row = conn.execute(text("""
                SELECT AVG(volume) FROM ohlcv
                WHERE symbol = :sym AND timeframe = '1d'
                  AND time > NOW() - INTERVAL '20 days'
            """), {"sym": intent["symbol"]}).fetchone()
        avg_volume = float(row[0]) if row and row[0] is not None else 0.0
        return _check("liquidity", avg_volume >= MIN_AVG_VOLUME,
                      f"20d avg volume {avg_volume:,.0f} (min {MIN_AVG_VOLUME:,})")

    # 8 — bid/ask spread. Skipped for limit orders (their limit price is
    # its own protection); fails CLOSED for market orders with no live quote
    # — trading blind on spread for a market order is exactly the risk a
    # stalled feed creates (trading-audit 2026-09-05)
    def check_spread(self, intent: dict) -> dict:
        if intent.get("order_type", "market") != "market":
            return _check("spread", True, "skipped: limit order")

        def _unavailable(reason: str) -> dict:
            return _check("spread", False,
                          f"{reason} — blocking market order (spread risk unknown)")

        raw = redis_client.get(f"quote:{intent['symbol']}")
        if raw is None:
            return _unavailable("no live quote cached")
        try:
            quote = json.loads(raw)
            bid, ask = float(quote["bid"]), float(quote["ask"])
        except (KeyError, ValueError, TypeError, json.JSONDecodeError):
            return _unavailable("malformed quote")
        if bid <= 0 or ask <= 0:
            return _unavailable("empty quote")
        spread_pct = (ask - bid) / ((ask + bid) / 2) * 100
        adjusted_pct = spread_pct * IEX_SPREAD_SAFETY_MARGIN
        return _check("spread", adjusted_pct <= MAX_SPREAD_PCT,
                      f"spread {spread_pct:.3f}% (IEX feed; x{IEX_SPREAD_SAFETY_MARGIN} "
                      f"safety margin = {adjusted_pct:.3f}%, max {MAX_SPREAD_PCT}%)")

    # 9 — beta-weighted exposure (fails open without enough history)
    def check_portfolio_beta(self, intent: dict, positions: list[dict],
                             account: dict, returns: pd.DataFrame | None = None) -> dict:
        equity = account.get("equity") or 0
        if equity <= 0:
            return _check("portfolio_beta", False, "account equity unavailable")
        if returns is None:
            symbols = sorted({intent["symbol"], *(p["symbol"] for p in positions), "SPY"})
            returns = _daily_returns(symbols)
        if "SPY" not in returns.columns or len(returns) < 20:
            return _check("portfolio_beta", True,
                          "data_unavailable: insufficient history for beta")
        spy = returns["SPY"]
        spy_var = float(spy.var())
        if spy_var == 0:
            return _check("portfolio_beta", True, "data_unavailable: flat SPY series")

        def beta_of(symbol: str) -> float:
            if symbol not in returns.columns:
                return 1.0  # neutral assumption for missing names
            return float(returns[symbol].cov(spy) / spy_var)

        weighted = intent["notional"] / equity * beta_of(intent["symbol"])
        for p in positions:
            weighted += (p.get("market_value") or 0) / equity * beta_of(p["symbol"])
        return _check("portfolio_beta", weighted <= MAX_PORTFOLIO_BETA,
                      f"beta-weighted exposure {weighted:.2f} (max {MAX_PORTFOLIO_BETA})")

    # 10 — pairwise correlation vs existing holdings (fails open without history)
    def check_correlation(self, intent: dict, positions: list[dict],
                          returns: pd.DataFrame | None = None) -> dict:
        held = [p["symbol"] for p in positions if p["symbol"] != intent["symbol"]]
        if not held:
            return _check("correlation", True, "no existing positions")
        if returns is None:
            returns = _daily_returns([intent["symbol"], *held])
        if intent["symbol"] not in returns.columns or len(returns) < 20:
            return _check("correlation", True,
                          "data_unavailable: insufficient history for correlation")
        candidate = returns[intent["symbol"]]
        worst_symbol, worst_corr = None, 0.0
        for symbol in held:
            if symbol not in returns.columns:
                continue
            corr = float(candidate.corr(returns[symbol]))
            if abs(corr) > abs(worst_corr):
                worst_symbol, worst_corr = symbol, corr
        if worst_symbol is None:
            return _check("correlation", True, "data_unavailable: no comparable history")
        missing = [s for s in held if s not in returns.columns]
        return _check("correlation", abs(worst_corr) <= MAX_CORRELATION,
                      f"max correlation {worst_corr:.2f} vs {worst_symbol} "
                      f"(limit {MAX_CORRELATION})"
                      + (f"; data_unavailable for {', '.join(missing)}" if missing else ""))

    # 11 — portfolio drawdown halt (fail closed; also updates the peak).
    # Flattening is left to the risk monitor's own readings.
    def check_drawdown(self, account: dict, broker=None) -> dict:
        breached = circuit_breaker.check_drawdown(account, broker=broker, pre_trade=True)
        return _check("portfolio_drawdown", not breached,
                      "drawdown limit breached — halted" if breached
                      else f"within {circuit_breaker.DRAWDOWN_LIMIT_PCT}% of peak")

    # 12 — §11.3 wash-sale guard: no buys in a symbol sold at a loss within
    # 30 days (fails open with a note if the trades table is unavailable)
    def check_wash_sale(self, intent: dict, account: dict | None = None) -> dict:
        if intent.get("side", "buy") != "buy":
            return _check("wash_sale", True, "not a buy — wash-sale rule n/a")
        try:
            with sync_engine.connect() as conn:
                row = conn.execute(text("""
                    SELECT MAX(exit_date) FROM trades
                    WHERE symbol = :sym AND realized_pnl < 0
                      AND paper = :paper AND superseded_at IS NULL
                      AND exit_date > NOW() - make_interval(days => :days)
                """), {"sym": intent["symbol"],
                       "paper": bool((account or {}).get("paper", True)),
                       "days": WASH_SALE_WINDOW_DAYS}).fetchone()
        except Exception as exc:
            logger.warning("wash-sale check unavailable: %s", exc)
            return _check("wash_sale", True,
                          "data_unavailable: trades journal not readable")
        if row and row[0] is not None:
            return _check("wash_sale", False,
                          f"loss exit in {intent['symbol']} on {row[0]:%Y-%m-%d} — "
                          f"repurchase within {WASH_SALE_WINDOW_DAYS} days would "
                          f"trigger a wash sale")
        return _check("wash_sale", True,
                      f"no loss exits in the last {WASH_SALE_WINDOW_DAYS} days")

    # 13 — the bracket stop must sit below the live price, and a buy limit must
    # not sit more than MAX_LIMIT_ABOVE_PRICE_PCT above it (fails CLOSED when
    # the price can't be fetched). A setup priced off a stale close can have
    # its stop above where the stock now trades: the marketable limit then
    # fills and the stop triggers at once (AAOI 2026-11-25: limit 38.20,
    # stop 34.80, filled 34.60, stopped out a minute later).
    def check_stop_below_price(self, intent: dict, broker=None) -> dict:
        stop = intent.get("stop_loss")
        limit = intent.get("limit_price")
        if intent.get("side", "buy") != "buy" or (stop is None and limit is None):
            return _check("stop_below_price", True, "no buy-side stop or limit — n/a")
        if broker is None:
            return _check("stop_below_price", True, "skipped: no broker to price against")
        try:
            price = broker.get_latest_price(intent["symbol"])
        except Exception as exc:
            logger.warning("stop-vs-price check: latest price unavailable for %s: %s",
                           intent["symbol"], exc)
            return _check("stop_below_price", False,
                          f"live price unavailable ({type(exc).__name__}) — blocking "
                          f"entry (stop/limit placement unverifiable)")
        problems = []
        if stop is not None and price <= float(stop):
            problems.append(f"stop {float(stop):.2f} already hit")
        if limit is not None:
            above_pct = (float(limit) - price) / price * 100
            if above_pct > MAX_LIMIT_ABOVE_PRICE_PCT:
                problems.append(f"limit {float(limit):.2f} is {above_pct:.1f}% above "
                                f"(max {MAX_LIMIT_ABOVE_PRICE_PCT:g}%)")
        return _check("stop_below_price", not problems,
                      f"last trade {price:.2f}"
                      + (f" vs stop {float(stop):.2f}" if stop is not None else "")
                      + (" — " + "; ".join(problems) if problems else ""))
