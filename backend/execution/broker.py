"""
Alpaca broker integration (master plan §8.1) — the only module that touches
the alpaca-py SDK.

Paper vs live is selected purely by config (ALPACA_PAPER): the TradingClient
constructor's `paper` flag points at paper-api.alpaca.markets or the live
endpoint. Zero code changes to switch (§8.8 toggle deliverable).
"""
import logging
from datetime import date, datetime

from alpaca.common.exceptions import APIError
from requests.adapters import HTTPAdapter
from tenacity import retry, retry_if_not_exception_type, stop_after_attempt, wait_exponential

logger = logging.getLogger(__name__)

_TIMEOUT_SECONDS = 10

# Alpaca order-status terminal states — an order in one of these will never
# change again, so app.tasks.execution_tasks.sync_order_status excludes them
# from its poll loop, and app.api.execution's GET /orders?open=true filters
# on the complement to list orders still working (queued, cancelable).
FINAL_ORDER_STATUSES = {"filled", "canceled", "expired", "rejected", "done_for_day"}


class _TimeoutHTTPAdapter(HTTPAdapter):
    """requests.Session has no session-level default timeout; this adapter
    injects one for every request that doesn't explicitly override it, so a
    stalled Alpaca API call fails fast instead of hanging the risk-monitor
    and order-sync Celery tasks (security audit 2026-07-17 H1, closed for
    the Alpaca client after M3 added broker.get_clock() to those hot paths)."""

    def __init__(self, *args, timeout: float, **kwargs):
        self._timeout = timeout
        super().__init__(*args, **kwargs)

    def send(self, request, **kwargs):
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = self._timeout
        return super().send(request, **kwargs)


def broker_configured() -> bool:
    """Whether Alpaca credentials are set. Raises if the settings can't be read."""
    from app.core.system_settings import get_effective_setting
    return bool(get_effective_setting("ALPACA_API_KEY") and get_effective_setting("ALPACA_SECRET_KEY"))


def broker_enabled() -> bool:
    """Historically a pure in-memory check that could never fail; callers
    across execution.py, risk.py, and Celery task guards rely on that (they
    return a clean "not configured" response rather than handling an
    exception). get_effective_setting is now DB-backed and can raise
    (OperationalError, RuntimeError, ValueError), so treat any failure to
    resolve the setting the same as "not configured" rather than crashing
    those callers — and app.main's startup lifespan, which calls this too.
    The risk monitor uses broker_configured() instead, to alert on it."""
    try:
        return broker_configured()
    except Exception:
        logger.warning("broker_enabled: could not resolve settings, treating as disabled", exc_info=True)
        return False


def broker_ready(task_name: str) -> bool:
    """broker_enabled() for scheduled tasks, with a log line when they skip."""
    if not broker_enabled():
        logger.info("%s skipped: Alpaca credentials not configured", task_name)
        return False
    return True


def _num(value) -> float | None:
    return float(value) if value is not None else None


class AlpacaBroker:
    """Thin wrapper over alpaca-py's TradingClient with normalized dict outputs."""

    def __init__(self):
        if not broker_enabled():
            raise RuntimeError("Alpaca credentials are not configured")
        from alpaca.trading.client import TradingClient

        from app.core.system_settings import get_effective_bool, get_effective_setting
        self.paper = get_effective_bool("ALPACA_PAPER")
        self._client = TradingClient(
            get_effective_setting("ALPACA_API_KEY"),
            get_effective_setting("ALPACA_SECRET_KEY"),
            paper=self.paper,
        )
        # alpaca-py exposes no timeout param on TradingClient/RESTClient, and
        # its underlying requests.Session is a private attribute (no public
        # API for this) — reaching into SDK internals here is fragile but is
        # the only way to keep a stalled Alpaca call from hanging the
        # risk-monitor and order-sync Celery tasks (see H1).
        adapter = _TimeoutHTTPAdapter(timeout=_TIMEOUT_SECONDS)
        self._client._session.mount("https://", adapter)
        self._client._session.mount("http://", adapter)

    # ── account / positions ──────────────────────────────────────────────────

    def get_account(self) -> dict:
        acct = self._client.get_account()
        return {
            "account_id": str(acct.id),
            "equity": _num(acct.equity),
            "last_equity": _num(acct.last_equity),   # equity at prior close (daily P&L base)
            "cash": _num(acct.cash),
            "buying_power": _num(acct.buying_power),
            "portfolio_value": _num(acct.portfolio_value),
            "trading_blocked": bool(acct.trading_blocked),
            "paper": self.paper,
        }

    def get_positions(self) -> list[dict]:
        return [
            {
                "symbol": p.symbol,
                "qty": _num(p.qty),
                "avg_entry_price": _num(p.avg_entry_price),
                "current_price": _num(p.current_price),
                "market_value": _num(p.market_value),
                "unrealized_pl": _num(p.unrealized_pl),
                "unrealized_plpc": _num(p.unrealized_plpc),
            }
            for p in self._client.get_all_positions()
        ]

    def split_activity_symbols(self, since: date) -> set[str]:
        """Symbols with a SPLIT account activity booked on/after `since`."""
        activities = self._client.get("/account/activities", {
            "activity_types": "SPLIT", "after": since.isoformat(), "page_size": 100})
        return {a["symbol"] for a in activities or [] if a.get("symbol")}

    def get_latest_price(self, symbol: str) -> float:
        """Last trade price on the IEX feed (the free-plan feed the live quote
        stream also uses) — any symbol, unlike the quote:* cache, which only
        holds subscribed ones."""
        from alpaca.data.enums import DataFeed
        from alpaca.data.historical import StockHistoricalDataClient
        from alpaca.data.requests import StockLatestTradeRequest

        from app.core.system_settings import get_effective_setting
        client = StockHistoricalDataClient(
            get_effective_setting("ALPACA_API_KEY"), get_effective_setting("ALPACA_SECRET_KEY"))
        adapter = _TimeoutHTTPAdapter(timeout=_TIMEOUT_SECONDS)
        client._session.mount("https://", adapter)
        client._session.mount("http://", adapter)
        trades = client.get_stock_latest_trade(
            StockLatestTradeRequest(symbol_or_symbols=symbol, feed=DataFeed.IEX))
        return float(trades[symbol].price)

    def get_clock(self) -> dict:
        """Authoritative market-open state from Alpaca (accounts for holidays
        and early closes, unlike a local weekday+hours check)."""
        clock = self._client.get_clock()
        return {
            "is_open": bool(clock.is_open),
            "next_open": clock.next_open,
            "next_close": clock.next_close,
        }

    # ── order submission ─────────────────────────────────────────────────────

    def submit_market(self, symbol: str, qty: float, side: str,
                      client_order_id: str | None = None) -> dict:
        from alpaca.trading.enums import OrderSide, TimeInForce
        from alpaca.trading.requests import MarketOrderRequest
        req = MarketOrderRequest(
            symbol=symbol, qty=qty,
            side=OrderSide.BUY if side == "buy" else OrderSide.SELL,
            time_in_force=TimeInForce.DAY,
            client_order_id=client_order_id,
        )
        return self._submit_and_recover(req, client_order_id)

    def submit_limit(self, symbol: str, qty: float, side: str, limit_price: float,
                     client_order_id: str | None = None) -> dict:
        from alpaca.trading.enums import OrderSide, TimeInForce
        from alpaca.trading.requests import LimitOrderRequest
        req = LimitOrderRequest(
            symbol=symbol, qty=qty,
            side=OrderSide.BUY if side == "buy" else OrderSide.SELL,
            limit_price=round(limit_price, 2), time_in_force=TimeInForce.DAY,
            client_order_id=client_order_id,
        )
        return self._submit_and_recover(req, client_order_id)

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=0.5, max=2),
           retry=retry_if_not_exception_type(APIError), reraise=True)
    def _submit_order(self, req):
        """Transient-failure retry only (trading-audit 2026-09-05 fix round):
        an APIError is a business rejection or a recoverable duplicate
        client_order_id, and must surface to submit_bracket's except block
        immediately rather than being retried blindly."""
        return self._client.submit_order(req)

    def _submit_and_recover(self, req, client_order_id: str | None) -> dict:
        try:
            return self.fill_summary(self._submit_order(req))
        except APIError as exc:
            if client_order_id and "client order id" in str(exc).lower().replace("_", " "):
                return self.fill_summary(self._client.get_order_by_client_id(client_order_id))
            raise

    def submit_bracket(self, symbol: str, qty: float, side: str,
                       take_profit: float, stop_loss: float,
                       limit_price: float | None = None,
                       client_order_id: str | None = None) -> dict:
        """Entry + take-profit + stop-loss in one instruction (§8.2 bracket).

        client_order_id makes retries safe (trading-audit 2026-09-05): if a
        prior attempt actually reached Alpaca but the response was lost
        (timeout, dropped connection), Alpaca rejects the retry's duplicate
        client_order_id instead of placing a second order — that rejection
        is caught here and the already-placed order is looked up and
        returned instead of raising."""
        from alpaca.trading.enums import OrderClass, OrderSide, TimeInForce
        from alpaca.trading.requests import (
            LimitOrderRequest,
            MarketOrderRequest,
            StopLossRequest,
            TakeProfitRequest,
        )
        common = dict(
            symbol=symbol, qty=qty,
            side=OrderSide.BUY if side == "buy" else OrderSide.SELL,
            # The legs inherit this: DAY legs expire at the close and leave the
            # position without a stop. An entry still unfilled near the close is
            # canceled by sync_order_status instead.
            time_in_force=TimeInForce.GTC,
            order_class=OrderClass.BRACKET,
            client_order_id=client_order_id,
            take_profit=TakeProfitRequest(limit_price=round(take_profit, 2)),
            stop_loss=StopLossRequest(stop_price=round(stop_loss, 2)),
        )
        req: LimitOrderRequest | MarketOrderRequest
        if limit_price is not None:
            req = LimitOrderRequest(limit_price=round(limit_price, 2), **common)
        else:
            req = MarketOrderRequest(**common)
        return self._submit_and_recover(req, client_order_id)

    def submit_oco(self, symbol: str, qty: float, take_profit: float, stop_loss: float,
                   client_order_id: str | None = None) -> dict:
        """Stop-loss + take-profit on shares already held; one fill cancels the other."""
        from alpaca.trading.enums import OrderClass, OrderSide, TimeInForce
        from alpaca.trading.requests import LimitOrderRequest, StopLossRequest, TakeProfitRequest
        req = LimitOrderRequest(
            symbol=symbol, qty=qty, side=OrderSide.SELL,
            time_in_force=TimeInForce.GTC, order_class=OrderClass.OCO,
            limit_price=round(take_profit, 2),
            client_order_id=client_order_id,
            take_profit=TakeProfitRequest(limit_price=round(take_profit, 2)),
            stop_loss=StopLossRequest(stop_price=round(stop_loss, 2)),
        )
        return self._submit_and_recover(req, client_order_id)

    # ── lifecycle ────────────────────────────────────────────────────────────

    def get_order(self, broker_order_id: str) -> dict:
        return self.fill_summary(self._client.get_order_by_id(broker_order_id))

    def get_order_legs(self, broker_order_id: str) -> list[dict]:
        """A bracket's take-profit/stop-loss child orders, normalized, plus their
        broker timestamps (the exit's real submit/fill time for the audit row).
        An OCO's take-profit is the parent order itself, so it is included."""
        from alpaca.trading.requests import GetOrderByIdRequest
        order = self._client.get_order_by_id(broker_order_id, GetOrderByIdRequest(nested=True))
        return [{**self.fill_summary(leg), "submitted_at": leg.submitted_at,
                 "filled_at": leg.filled_at}
                for leg in [*([order] if self.fill_summary(order)["order_class"] == "oco" else []),
                            *(order.legs or [])]]

    def get_order_by_client_id(self, client_order_id: str) -> dict:
        return self.fill_summary(self._client.get_order_by_client_id(client_order_id))

    def list_open_orders(self) -> list[dict]:
        from alpaca.trading.enums import QueryOrderStatus
        from alpaca.trading.requests import GetOrdersRequest
        orders = self._client.get_orders(GetOrdersRequest(
            status=QueryOrderStatus.OPEN, nested=True, limit=500))
        return [self.fill_summary(o) for o in orders]

    def list_filled_orders(self, after: datetime) -> list[dict]:
        """Every closed broker order with a fill, submitted after `after`, oldest
        first; bracket legs come back as their own orders (nested=False)."""
        from alpaca.common.enums import Sort
        from alpaca.trading.enums import QueryOrderStatus
        from alpaca.trading.requests import GetOrdersRequest
        out: list[dict] = []
        while True:
            page = self._client.get_orders(GetOrdersRequest(
                status=QueryOrderStatus.CLOSED, after=after, limit=500,
                nested=False, direction=Sort.ASC))
            for o in page:
                summary = self.fill_summary(o)
                if summary["filled_qty"] > 0:
                    out.append({**summary, "submitted_at": o.submitted_at})
            if len(page) < 500:
                return out
            after = page[-1].submitted_at

    def cancel_order(self, broker_order_id: str) -> None:
        self._client.cancel_order_by_id(broker_order_id)

    def close_position(self, symbol: str) -> dict:
        return self.fill_summary(self._client.close_position(symbol))

    def close_all_positions(self) -> list[dict]:
        """Close everything; returns a fill summary per generated close order
        (responses without an order body — e.g. a per-symbol failure — are skipped)."""
        responses = self._client.close_all_positions(cancel_orders=True)
        bodies = (getattr(r, "body", None) for r in responses)
        return [self.fill_summary(b) for b in bodies if getattr(b, "id", None) is not None]

    # ── normalization ────────────────────────────────────────────────────────

    @staticmethod
    def fill_summary(order) -> dict:
        """Normalize an alpaca Order into a dict, incl. partial-fill state (§8.8)."""
        qty = _num(order.qty) or 0.0
        filled = _num(order.filled_qty) or 0.0
        status = str(order.status.value if hasattr(order.status, "value") else order.status)
        filled_at = getattr(order, "filled_at", None)
        if filled_at is None and filled:
            # partial fill of an order that then ended: when it ended is the
            # closest time available
            filled_at = getattr(order, "canceled_at", None) or getattr(order, "expired_at", None)
        return {
            "broker_order_id": str(order.id),
            "client_order_id": getattr(order, "client_order_id", None),
            "symbol": order.symbol,
            "side": str(order.side.value if hasattr(order.side, "value") else order.side),
            "qty": qty,
            "filled_qty": filled,
            "remaining_qty": max(qty - filled, 0.0),
            "partial_fill": 0.0 < filled < qty,
            "order_type": str(order.order_type.value if hasattr(order.order_type, "value")
                              else order.order_type),
            "order_class": str(getattr(order.order_class, "value", order.order_class) or ""),
            "limit_price": _num(order.limit_price),
            "stop_price": _num(order.stop_price),
            "filled_avg_price": _num(order.filled_avg_price),
            "filled_at": filled_at,
            "status": status,
        }
