"""
WebSocket ingest: streams real-time IEX quotes from Alpaca's market data feed
into Redis (quote:{symbol} keys) — the same contract /ws/quotes reads from
(see app/api/ws.py). Raw websockets client, not the alpaca-py SDK: broker.py
is the only module meant to touch that SDK (see its docstring).

Runs in the dedicated feed service (ingest/feed_service.py), which keeps the
subscription set equal to the symbols API clients currently hold interest
leases on (ingest/feed_interest.py). Lifecycle shared with the Polygon feed
lives in ingest/ws_feed.py.
"""
import asyncio
import json
from datetime import datetime, timezone

from ingest.ws_feed import QuoteFeedBase

WS_URL = "wss://stream.data.alpaca.markets/v2/iex"


class AlpacaFeed(QuoteFeedBase):
    name = "Alpaca"
    url = WS_URL

    def __init__(self, redis_client=None):
        super().__init__(redis_client=redis_client)

    def _can_start(self) -> bool:
        # Also true the first time credentials become configured after boot
        # (e.g. via the Settings UI), since the feed service re-checks each tick.
        from execution.broker import broker_enabled
        return broker_enabled()

    def _quote_symbol(self, msg: dict) -> str | None:
        return msg.get("S") if msg.get("T") == "q" else None

    async def _after_quote(self) -> None:
        # Feed-wide liveness signal (trading-audit 2026-09-05): written on
        # every quote regardless of symbol, so detect_feed_staleness can
        # tell "the feed is down" apart from "no one is watching this
        # particular symbol."
        await asyncio.to_thread(
            self._redis.set, "feed:heartbeat:alpaca",
            datetime.now(tz=timezone.utc).isoformat(), ex=90,
        )

    async def _authenticate(self, ws) -> None:
        from app.core.system_settings import get_effective_setting
        await ws.send(json.dumps({
            "action": "auth",
            "key": get_effective_setting("ALPACA_API_KEY"),
            "secret": get_effective_setting("ALPACA_SECRET_KEY"),
        }))

    def _subscribe_message(self, symbols: list[str]) -> str:
        return json.dumps({"action": "subscribe", "quotes": symbols})

    def _unsubscribe_message(self, symbols: list[str]) -> str:
        return json.dumps({"action": "unsubscribe", "quotes": symbols})


feed = AlpacaFeed()
