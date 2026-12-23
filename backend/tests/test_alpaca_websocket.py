"""AlpacaFeed quote processing and the feed-wide heartbeat (trading-audit 2026-09-05)."""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest


@pytest.mark.asyncio
async def test_process_quote_writes_to_redis():
    from ingest.alpaca_websocket import AlpacaFeed
    mock_redis = MagicMock()
    feed = AlpacaFeed(redis_client=mock_redis)
    await feed._process_quote({"T": "q", "S": "AAPL", "bp": 185.92, "ap": 185.94,
                               "bs": 1, "as": 2, "t": "2026-09-08T14:00:00Z"})
    quote_call = next(c for c in mock_redis.set.call_args_list if c.args[0] == "quote:AAPL")
    assert quote_call.kwargs["ex"] == 300


@pytest.mark.asyncio
async def test_process_quote_writes_a_global_heartbeat_regardless_of_symbol():
    from ingest.alpaca_websocket import AlpacaFeed
    mock_redis = MagicMock()
    feed = AlpacaFeed(redis_client=mock_redis)
    await feed._process_quote({"T": "q", "S": "AAPL", "bp": 1.0, "ap": 1.1})
    heartbeat_call = next(c for c in mock_redis.set.call_args_list
                          if c.args[0] == "feed:heartbeat:alpaca")
    assert heartbeat_call.kwargs["ex"] == 90


@pytest.mark.asyncio
async def test_process_quote_ignores_non_quote_messages():
    from ingest.alpaca_websocket import AlpacaFeed
    mock_redis = MagicMock()
    feed = AlpacaFeed(redis_client=mock_redis)
    await feed._process_quote({"T": "t", "S": "AAPL"})  # a trade message, not a quote
    mock_redis.set.assert_not_called()


async def test_ensure_started_is_idempotent_under_concurrent_subscribes(mocker):
    """/ws/quotes calls ensure_started() on every subscribe, so many clients
    can race to bring the feed up at once (e.g. right after Alpaca
    credentials are saved). Only one connect_with_retry task must ever be
    created, no matter how many subscribes land concurrently."""
    from ingest.alpaca_websocket import AlpacaFeed
    mocker.patch("execution.broker.broker_enabled", return_value=True)

    feed = AlpacaFeed(redis_client=MagicMock())
    never_finishes = asyncio.Event()

    async def fake_connect():
        await never_finishes.wait()

    feed.connect_with_retry = AsyncMock(side_effect=fake_connect)
    feed._ws = AsyncMock()  # pretend a connection is already up

    await asyncio.gather(*(feed.subscribe([f"SYM{i}"]) for i in range(20)))

    assert feed.connect_with_retry.call_count == 1
    assert feed._symbols == {f"SYM{i}" for i in range(20)}

    feed._task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await feed._task
