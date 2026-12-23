"""Shared feed base class, interest leases, and the feed-service reconcile loop.
Fully in-memory: no Redis, no network."""
import json
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from ingest import feed_interest
from ingest.alpaca_websocket import AlpacaFeed
from ingest.feed_service import reconcile_once


class FakeRedis:
    """Just the ZSET commands feed_interest uses (sync and async flavours)."""
    def __init__(self):
        self.z: dict[str, float] = {}

    def zadd(self, key, mapping):
        self.z.update(mapping)

    def zrem(self, key, *members):
        for m in members:
            self.z.pop(m, None)

    def zremrangebyscore(self, key, lo, hi):
        for m in [m for m, s in self.z.items() if s <= hi]:
            del self.z[m]

    def zrange(self, key, start, stop):
        return list(self.z)


class AsyncFake:
    def __init__(self, fake):
        self._f = fake

    async def zadd(self, key, mapping):
        self._f.zadd(key, mapping)

    async def zrem(self, key, *members):
        self._f.zrem(key, *members)


def _feed_with_ws(cls, **kw):
    feed = cls(redis_client=MagicMock(), **kw)
    feed.ensure_started = MagicMock()
    feed._ws = AsyncMock()
    return feed


@pytest.mark.parametrize("cls,quote,ignored", [
    (AlpacaFeed, {"T": "q", "S": "AAPL"}, {"T": "t", "S": "AAPL"}),
])
def test_each_feed_recognises_only_its_own_quote_messages(cls, quote, ignored):
    feed = cls(redis_client=MagicMock())
    assert feed._quote_symbol(quote) == "AAPL"
    assert feed._quote_symbol(ignored) is None


@pytest.mark.asyncio
async def test_set_symbols_sends_only_the_difference():
    feed = _feed_with_ws(AlpacaFeed)
    await feed.set_symbols({"AAPL", "MSFT"})
    await feed.set_symbols({"MSFT", "NVDA"})
    sent = [json.loads(c.args[0]) for c in feed._ws.send.call_args_list]
    assert sent == [
        {"action": "subscribe", "quotes": ["AAPL", "MSFT"]},
        {"action": "subscribe", "quotes": ["NVDA"]},
        {"action": "unsubscribe", "quotes": ["AAPL"]},
    ]
    assert feed._symbols == {"MSFT", "NVDA"}


def test_reconnect_delay_doubles_up_to_a_minute_and_resets():
    feed = AlpacaFeed(redis_client=MagicMock())
    delays = [feed.reconnect_delay]
    for _ in range(7):
        feed._increase_backoff()
        delays.append(feed.reconnect_delay)
    assert delays == [1, 2, 4, 8, 16, 32, 60, 60]
    feed._reset_backoff()
    assert feed.reconnect_delay == 1


def test_lease_refcount_survives_one_of_two_connections_leaving():
    import asyncio
    fake = FakeRedis()
    r = AsyncFake(fake)
    asyncio.run(feed_interest.touch(r, "c1", ["AAPL", "MSFT"]))
    asyncio.run(feed_interest.touch(r, "c2", ["AAPL"]))
    asyncio.run(feed_interest.release(r, "c1", ["AAPL", "MSFT"]))
    assert feed_interest.active_symbols(fake) == {"AAPL"}
    asyncio.run(feed_interest.release(r, "c2", ["AAPL"]))
    assert feed_interest.active_symbols(fake) == set()


def test_expired_leases_from_a_crashed_worker_are_pruned():
    fake = FakeRedis()
    fake.z["AAPL|dead"] = time.time() - 1
    fake.z["MSFT|live"] = time.time() + 20
    assert feed_interest.active_symbols(fake) == {"MSFT"}


@pytest.mark.asyncio
async def test_reconcile_subscribes_new_interest_then_unsubscribes_when_gone():
    fake = FakeRedis()
    feed = _feed_with_ws(AlpacaFeed)
    fake.z["AAPL|c1"] = time.time() + 20
    await reconcile_once(feed, fake)
    assert feed._symbols == {"AAPL"}
    fake.z.clear()
    await reconcile_once(feed, fake)
    assert feed._symbols == set()
    assert json.loads(feed._ws.send.call_args.args[0]) == {
        "action": "unsubscribe", "quotes": ["AAPL"]}


def test_ws_records_interest_on_subscribe_and_releases_on_disconnect(mocker):
    from fastapi.testclient import TestClient

    from app.main import app

    touch = mocker.patch("app.api.ws.feed_interest.touch", new_callable=AsyncMock)
    release = mocker.patch("app.api.ws.feed_interest.release", new_callable=AsyncMock)
    mocker.patch("app.api.ws.redis_async", MagicMock(mget=AsyncMock(return_value=[])))

    mocker.patch("app.api.ws.get_current_user", return_value="ws@example.com")
    token = "any"
    with TestClient(app).websocket_connect("/ws/quotes", subprotocols=[token]) as ws:
        ws.send_json({"subscribe": ["aapl", "msft"]})
        ws.send_json({"unsubscribe": ["msft"]})
        ws.send_json({"subscribe": ["nvda"]})  # ordering barrier: reader has processed prior messages
        while touch.await_count < 2:
            time.sleep(0.01)
    assert sorted(touch.await_args_list[0].args[2]) == ["AAPL", "MSFT"]
    released = [sorted(c.args[2]) for c in release.await_args_list]
    assert ["MSFT"] in released
    conn_ids = {c.args[1] for c in release.await_args_list} | {c.args[1] for c in touch.await_args_list}
    assert len(conn_ids) == 1
    deadline = time.time() + 2
    while sorted(release.await_args_list[-1].args[2]) != ["AAPL", "NVDA"] and time.time() < deadline:
        time.sleep(0.01)
    assert sorted(release.await_args_list[-1].args[2]) == ["AAPL", "NVDA"]
