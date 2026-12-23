"""
WebSocket endpoint: /ws/quotes

Pushes live Redis quote data to connected clients.
Connections must present a valid access token via the Sec-WebSocket-Protocol
header (not a query param — query strings land in proxy/access logs):
  new WebSocket("wss://host/ws/quotes", [accessToken])
Clients can subscribe to one or more symbols by sending a JSON message:
  {"subscribe": ["AAPL", "TSLA"]}

The server pushes updates every second for subscribed symbols, one batched
Redis MGET per tick. Quote data comes from the dedicated feed service (ingest/feed_service.py)
(quote:{symbol} Redis keys). A Redis hiccup degrades a single tick (logged,
skipped) rather than killing the push loop.
"""
import asyncio
import json
import logging
import re
import uuid

import redis.exceptions
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from app.core.auth import get_current_user
from app.core.redis_client import redis_async
from ingest import feed_interest

router = APIRouter(tags=["websocket"])
logger = logging.getLogger(__name__)

_PUSH_INTERVAL = 1.0  # seconds between quote pushes
_WS_UNAUTHORIZED = 4401  # app-specific close code (WS has no 401)
_MAX_SUBSCRIPTIONS = 50  # per-connection symbol cap
_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,9}$")  # ticker syntax, max 10 chars
_LEASE_REFRESH_TICKS = int(feed_interest.REFRESH_EVERY / _PUSH_INTERVAL)
_REAUTH_TICKS = 10  # re-validate the token every ~10s: expiry, logout/password-change cutoff, disabled account


def _authorized(token: str) -> bool:
    """Same check as every HTTP route (get_current_user): valid, unexpired,
    not cut off by a session-wide reset, and the account still active."""
    try:
        get_current_user(token)
    except HTTPException:
        return False
    return True


def _valid_symbols(raw) -> list[str]:
    """Uppercased, syntactically valid, de-duplicated symbols; anything else is dropped."""
    if not isinstance(raw, list):
        return []
    seen: dict[str, None] = {}
    for item in raw:
        if isinstance(item, str) and len(item) <= 10:
            sym = item.upper()
            if _SYMBOL_RE.match(sym):
                seen[sym] = None
    return list(seen)


@router.websocket("/ws/quotes")
async def quotes_ws(websocket: WebSocket):
    token = websocket.headers.get("sec-websocket-protocol", "")
    if not await asyncio.to_thread(_authorized, token):
        await websocket.close(code=_WS_UNAUTHORIZED)
        return
    await websocket.accept(subprotocol=token)
    subscribed: set[str] = set()
    conn_id = uuid.uuid4().hex
    logger.info("WebSocket client connected: %s", websocket.client)

    async def _reader():
        """Read subscription messages from the client."""
        try:
            async for raw in websocket.iter_text():
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if "subscribe" in msg:
                    symbols = [s for s in _valid_symbols(msg["subscribe"]) if s not in subscribed]
                    room = _MAX_SUBSCRIPTIONS - len(subscribed)
                    if room < len(symbols):
                        logger.debug("Subscription cap reached for %s, dropping %d symbols",
                                    websocket.client, len(symbols) - max(room, 0))
                    accepted = symbols[:max(room, 0)]
                    subscribed.update(accepted)
                    await feed_interest.touch(redis_async, conn_id, accepted)
                if "unsubscribe" in msg:
                    symbols = _valid_symbols(msg["unsubscribe"])
                    dropped = subscribed.intersection(symbols)
                    subscribed.difference_update(symbols)
                    await feed_interest.release(redis_async, conn_id, dropped)
        except WebSocketDisconnect:
            pass

    async def _writer():
        """Push quote snapshots for subscribed symbols every second."""
        try:
            ticks = 0
            auth_ticks = 0
            while True:
                await asyncio.sleep(_PUSH_INTERVAL)
                auth_ticks += 1
                if auth_ticks % _REAUTH_TICKS == 0 and not await asyncio.to_thread(_authorized, token):
                    # A long-lived socket must not outlive its token or the account.
                    await websocket.close(code=_WS_UNAUTHORIZED)
                    return
                if not subscribed:
                    continue
                ticks += 1
                if ticks % _LEASE_REFRESH_TICKS == 0:
                    await feed_interest.touch(redis_async, conn_id, subscribed)
                symbols = list(subscribed)
                try:
                    raw_values = await redis_async.mget([f"quote:{s}" for s in symbols])
                except redis.exceptions.RedisError as exc:
                    logger.warning("Quote fetch failed, skipping this tick: %s", exc)
                    continue
                payload = {}
                for symbol, raw in zip(symbols, raw_values):
                    if raw:
                        try:
                            payload[symbol] = json.loads(raw)
                        except json.JSONDecodeError:
                            pass
                if payload:
                    await websocket.send_json({"quotes": payload})
        except (WebSocketDisconnect, RuntimeError):
            pass

    reader_task = asyncio.create_task(_reader())
    writer_task = asyncio.create_task(_writer())
    done, pending = await asyncio.wait(
        [reader_task, writer_task],
        return_when=asyncio.FIRST_COMPLETED,
    )
    for task in pending:
        task.cancel()
    await feed_interest.release(redis_async, conn_id, subscribed)
    logger.info("WebSocket client disconnected: %s", websocket.client)
