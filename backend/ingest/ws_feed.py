"""Shared lifecycle for the provider quote WebSocket feeds (AlpacaFeed):
reconnect/backoff loop, quote-to-Redis writes, and symbol-set
management. Subclasses supply only the protocol bits: URL, auth message,
subscribe/unsubscribe messages, and how to recognise a quote message."""
import asyncio
import json
import logging
from datetime import datetime, timezone

import websockets

logger = logging.getLogger(__name__)


class QuoteFeedBase:
    name: str
    url: str

    def __init__(self, symbols=(), redis_client=None):
        self.reconnect_delay = 1
        self._symbols: set[str] = set(symbols)
        self._ws = None
        self._task: asyncio.Task | None = None
        self._redis = redis_client
        if self._redis is None:
            from app.core.redis_client import redis_client as _rc
            self._redis = _rc

    # ── protocol hooks ──────────────────────────────────────────────────────
    async def _authenticate(self, ws) -> None:
        raise NotImplementedError

    def _subscribe_message(self, symbols: list[str]) -> str:
        raise NotImplementedError

    def _unsubscribe_message(self, symbols: list[str]) -> str:
        raise NotImplementedError

    def _quote_symbol(self, msg: dict) -> str | None:
        """Return the symbol if msg is a quote message, else None."""
        raise NotImplementedError

    def _can_start(self) -> bool:
        return True

    async def _after_quote(self) -> None:
        """Per-quote hook (e.g. a feed-wide liveness write)."""

    # ── lifecycle ───────────────────────────────────────────────────────────
    def ensure_started(self) -> None:
        """Start the connect-and-stream loop if it isn't already running."""
        if self._task is not None and not self._task.done():
            return
        if self._can_start():
            self._task = asyncio.create_task(self.connect_with_retry())

    def _increase_backoff(self) -> None:
        self.reconnect_delay = min(self.reconnect_delay * 2, 60)

    def _reset_backoff(self) -> None:
        self.reconnect_delay = 1

    async def _process_quote(self, msg: dict) -> None:
        symbol = self._quote_symbol(msg)
        if not symbol:
            return
        payload = json.dumps({
            "bid": msg.get("bp"),
            "ask": msg.get("ap"),
            "bid_size": msg.get("bs"),
            "ask_size": msg.get("as"),
            "timestamp": msg.get("t"),
            "updated_at": datetime.now(tz=timezone.utc).isoformat(),
        })
        # redis-py is synchronous. Run its bounded I/O outside the WebSocket
        # event loop so a Redis timeout cannot stall quote consumption.
        await asyncio.to_thread(self._redis.set, f"quote:{symbol}", payload, ex=300)
        await self._after_quote()

    async def _send(self, ws, message: str, symbols: list[str]) -> None:
        if symbols:
            await ws.send(message)

    async def set_symbols(self, desired) -> None:
        """Make the live subscription set equal `desired`, subscribing and
        unsubscribing only the difference. Safe to call repeatedly."""
        desired = set(desired)
        added = sorted(desired - self._symbols)
        removed = sorted(self._symbols - desired)
        self._symbols = desired
        if desired:
            self.ensure_started()
        if self._ws is None:
            return  # picked up by the next connect's full subscribe
        try:
            if added:
                await self._ws.send(self._subscribe_message(added))
            if removed:
                await self._ws.send(self._unsubscribe_message(removed))
        except websockets.ConnectionClosed:
            pass  # the reconnect resubscribes the full set

    async def subscribe(self, symbols: list[str]) -> None:
        """Add symbols to the live feed (never removes)."""
        await self.set_symbols(self._symbols | set(symbols))

    async def connect_with_retry(self) -> None:
        while True:
            try:
                async with websockets.connect(self.url) as ws:
                    await self._authenticate(ws)
                    self._ws = ws
                    await self._send(ws, self._subscribe_message(sorted(self._symbols)),
                                     list(self._symbols))
                    self._reset_backoff()
                    async for raw in ws:
                        try:
                            messages = json.loads(raw)
                        except (json.JSONDecodeError, ValueError) as exc:
                            logger.warning("Malformed message from %s: %s", self.name, exc)
                            continue
                        for msg in messages:
                            await self._process_quote(msg)
            except (websockets.ConnectionClosed, OSError) as exc:
                logger.warning("%s WebSocket disconnected: %s. Reconnecting in %ds",
                               self.name, exc, self.reconnect_delay)
                await asyncio.sleep(self.reconnect_delay)
                self._increase_backoff()
            finally:
                self._ws = None
