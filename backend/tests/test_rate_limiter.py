from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def test_check_rate_limit_under_cap():
    mock_redis = MagicMock()
    mock_redis.get.return_value = b"3"
    with patch("app.core.rate_limiter.redis_client", mock_redis):
        from app.core.rate_limiter import check_rate_limit
        assert check_rate_limit("polygon", max_per_minute=5) is True


def test_check_rate_limit_at_cap():
    mock_redis = MagicMock()
    mock_redis.get.return_value = b"5"
    with patch("app.core.rate_limiter.redis_client", mock_redis):
        from app.core.rate_limiter import check_rate_limit
        assert check_rate_limit("polygon", max_per_minute=5) is False


def test_record_api_call_increments():
    mock_redis = MagicMock()
    mock_redis.incr.return_value = 1
    with patch("app.core.rate_limiter.redis_client", mock_redis):
        from app.core.rate_limiter import record_api_call
        count = record_api_call("polygon")
        assert count == 1
        mock_redis.incr.assert_called_once_with("rate_limit:polygon")
        mock_redis.expire.assert_called_once_with("rate_limit:polygon", 61)


def test_record_api_call_no_expire_on_subsequent():
    mock_redis = MagicMock()
    mock_redis.incr.return_value = 2  # second call
    with patch("app.core.rate_limiter.redis_client", mock_redis):
        from app.core.rate_limiter import record_api_call
        record_api_call("polygon")
        mock_redis.expire.assert_not_called()


def test_get_call_count_no_key():
    mock_redis = MagicMock()
    mock_redis.get.return_value = None
    with patch("app.core.rate_limiter.redis_client", mock_redis):
        from app.core.rate_limiter import get_call_count
        assert get_call_count("polygon") == 0


# ─── Daily cap (Alpha Vantage's 25/day free-tier budget) ──────────────────────

def test_check_daily_limit_under_cap():
    mock_redis = MagicMock()
    mock_redis.get.return_value = b"19"
    with patch("app.core.rate_limiter.redis_client", mock_redis):
        from app.core.rate_limiter import check_daily_limit
        assert check_daily_limit("alpha_vantage_news", max_per_day=20) is True


def test_check_daily_limit_at_cap():
    mock_redis = MagicMock()
    mock_redis.get.return_value = b"20"
    with patch("app.core.rate_limiter.redis_client", mock_redis):
        from app.core.rate_limiter import check_daily_limit
        assert check_daily_limit("alpha_vantage_news", max_per_day=20) is False


def test_check_daily_limit_at_cap_logs_warning(caplog):
    """A silent False here means sentiment/fundamentals data quietly stops
    updating for the rest of the UTC day with nothing in the logs to explain
    it — this budget-exhaustion event must be visible."""
    mock_redis = MagicMock()
    mock_redis.get.return_value = b"20"
    with patch("app.core.rate_limiter.redis_client", mock_redis), caplog.at_level("WARNING"):
        from app.core.rate_limiter import check_daily_limit
        check_daily_limit("alpha_vantage_news", max_per_day=20)
    assert "alpha_vantage_news" in caplog.text
    assert "budget exhausted" in caplog.text


def test_record_daily_api_call_sets_expiry_on_first_call():
    mock_redis = MagicMock()
    mock_redis.incr.return_value = 1
    with patch("app.core.rate_limiter.redis_client", mock_redis):
        from app.core.rate_limiter import record_daily_api_call
        count = record_daily_api_call("alpha_vantage_news")
        assert count == 1
        mock_redis.expire.assert_called_once()
        assert mock_redis.expire.call_args[0][1] == 90000


def test_record_daily_api_call_no_expire_on_subsequent():
    mock_redis = MagicMock()
    mock_redis.incr.return_value = 2
    with patch("app.core.rate_limiter.redis_client", mock_redis):
        from app.core.rate_limiter import record_daily_api_call
        record_daily_api_call("alpha_vantage_news")
        mock_redis.expire.assert_not_called()


# ─── Wiring: Polygon key pool — bulk lane + reserved on-demand lanes ──────────
#
# Polygon's free-tier cap is per-minute and tracked per key (unlike Alpha
# Vantage's per-day cap). acquire_polygon_key is the bulk/scheduled-ingest
# lane: it round-robins across both keys' "bulk" buckets, each capped at
# POLYGON_RATE_LIMIT_PER_MINUTE minus the 1/min reserved for that key's
# on-demand lane (acquire_ohlcv_ondemand_key pinned to key 1,
# acquire_news_ondemand_key pinned to key 2), so a frontend request never
# has to wait behind a scheduled ingest run saturating both keys. Each
# on-demand lane also falls back to borrowing the *other* lane's reserved
# slot if its own pinned key is unconfigured or saturated/rate-limited, so
# one dead or throttled key can't starve its on-demand lane outright.

async def test_polygon_bulk_key_acquired_when_first_key_has_capacity():
    with patch("ingest.polygon_keys.settings") as mock_settings, \
         patch("ingest.polygon_keys.consume_rate_limit", return_value=True) as consume:
        mock_settings.POLYGON_API_KEY = "key1"
        mock_settings.POLYGON_API_KEY_2 = "key2"
        mock_settings.POLYGON_RATE_LIMIT_PER_MINUTE = 5
        from ingest.polygon_keys import acquire_polygon_key
        result = await acquire_polygon_key()
        assert result == "key1"
        consume.assert_called_once_with("polygon_key1_bulk", 4)  # 5 - 1 reserved


async def test_polygon_bulk_key_falls_back_to_second_key_when_first_saturated():
    with patch("ingest.polygon_keys.settings") as mock_settings, \
         patch("ingest.polygon_keys.consume_rate_limit", side_effect=[False, True]) as consume:
        mock_settings.POLYGON_API_KEY = "key1"
        mock_settings.POLYGON_API_KEY_2 = "key2"
        mock_settings.POLYGON_RATE_LIMIT_PER_MINUTE = 5
        from ingest.polygon_keys import acquire_polygon_key
        result = await acquire_polygon_key()
        assert result == "key2"
        assert consume.call_args_list[-1].args == ("polygon_key2_bulk", 4)


async def test_polygon_bulk_key_skips_unset_second_key():
    with patch("ingest.polygon_keys.settings") as mock_settings, \
         patch("ingest.polygon_keys.consume_rate_limit", return_value=True) as consume:
        mock_settings.POLYGON_API_KEY = "key1"
        mock_settings.POLYGON_API_KEY_2 = ""
        mock_settings.POLYGON_RATE_LIMIT_PER_MINUTE = 5
        from ingest.polygon_keys import acquire_polygon_key
        await acquire_polygon_key()
        consume.assert_called_once_with("polygon_key1_bulk", 4)


async def test_polygon_bulk_key_raises_when_both_saturated():
    with patch("ingest.polygon_keys.settings") as mock_settings, \
         patch("ingest.polygon_keys.consume_rate_limit", return_value=False), \
         patch("ingest.polygon_keys.asyncio.sleep", new=AsyncMock()):
        mock_settings.POLYGON_API_KEY = "key1"
        mock_settings.POLYGON_API_KEY_2 = "key2"
        mock_settings.POLYGON_RATE_LIMIT_PER_MINUTE = 5
        from ingest.polygon_keys import acquire_polygon_key
        with pytest.raises(RuntimeError, match="rate limit"):
            await acquire_polygon_key(max_wait_seconds=3)


async def test_ohlcv_ondemand_key_uses_reserved_bucket_on_key1():
    with patch("ingest.polygon_keys.settings") as mock_settings, \
         patch("ingest.polygon_keys.consume_rate_limit", return_value=True) as consume:
        mock_settings.POLYGON_API_KEY = "key1"
        mock_settings.POLYGON_API_KEY_2 = "key2"
        from ingest.polygon_keys import acquire_ohlcv_ondemand_key
        result = await acquire_ohlcv_ondemand_key()
        assert result == "key1"
        consume.assert_called_once_with("polygon_key1_ondemand_ohlcv", 1)


async def test_ohlcv_ondemand_key_falls_back_to_key2_when_key1_unconfigured():
    """Key 1 is what app/api/data.py's OHLCV backfill is pinned to, but a
    live key 2 should still serve the request rather than failing outright
    just because key 1 has no value configured."""
    with patch("ingest.polygon_keys.settings") as mock_settings, \
         patch("ingest.polygon_keys.consume_rate_limit", return_value=True) as consume:
        mock_settings.POLYGON_API_KEY = ""
        mock_settings.POLYGON_API_KEY_2 = "key2"
        from ingest.polygon_keys import acquire_ohlcv_ondemand_key
        result = await acquire_ohlcv_ondemand_key()
        assert result == "key2"
        consume.assert_called_once_with("polygon_key2_ondemand_news", 1)


async def test_ohlcv_ondemand_key_falls_back_to_key2_when_key1_saturated():
    """Key 1 is configured but its reserved slot is rate-limited this
    minute — must borrow key 2's reserved slot instead of waiting out the
    full timeout on a key that's demonstrably busy."""
    with patch("ingest.polygon_keys.settings") as mock_settings, \
         patch("ingest.polygon_keys.consume_rate_limit", side_effect=[False, True]) as consume:
        mock_settings.POLYGON_API_KEY = "key1"
        mock_settings.POLYGON_API_KEY_2 = "key2"
        from ingest.polygon_keys import acquire_ohlcv_ondemand_key
        result = await acquire_ohlcv_ondemand_key()
        assert result == "key2"
        assert consume.call_args_list[-1].args == ("polygon_key2_ondemand_news", 1)


async def test_ohlcv_ondemand_key_raises_when_neither_key_configured():
    with patch("ingest.polygon_keys.settings") as mock_settings:
        mock_settings.POLYGON_API_KEY = ""
        mock_settings.POLYGON_API_KEY_2 = ""
        from ingest.polygon_keys import acquire_ohlcv_ondemand_key
        with pytest.raises(RuntimeError, match="POLYGON_API_KEY"):
            await acquire_ohlcv_ondemand_key()


async def test_ohlcv_ondemand_key_raises_when_both_keys_saturated():
    with patch("ingest.polygon_keys.settings") as mock_settings, \
         patch("ingest.polygon_keys.consume_rate_limit", return_value=False), \
         patch("ingest.polygon_keys.asyncio.sleep", new=AsyncMock()):
        mock_settings.POLYGON_API_KEY = "key1"
        mock_settings.POLYGON_API_KEY_2 = "key2"
        from ingest.polygon_keys import acquire_ohlcv_ondemand_key
        with pytest.raises(RuntimeError, match="rate limit"):
            await acquire_ohlcv_ondemand_key(max_wait_seconds=3)


async def test_news_ondemand_key_uses_reserved_bucket_on_key2():
    with patch("ingest.polygon_keys.settings") as mock_settings, \
         patch("ingest.polygon_keys.consume_rate_limit", return_value=True) as consume:
        mock_settings.POLYGON_API_KEY = "key1"
        mock_settings.POLYGON_API_KEY_2 = "key2"
        from ingest.polygon_keys import acquire_news_ondemand_key
        result = await acquire_news_ondemand_key()
        assert result == "key2"
        consume.assert_called_once_with("polygon_key2_ondemand_news", 1)


async def test_news_ondemand_key_falls_back_to_key1_when_key2_unconfigured():
    with patch("ingest.polygon_keys.settings") as mock_settings, \
         patch("ingest.polygon_keys.consume_rate_limit", return_value=True) as consume:
        mock_settings.POLYGON_API_KEY = "key1"
        mock_settings.POLYGON_API_KEY_2 = ""
        from ingest.polygon_keys import acquire_news_ondemand_key
        result = await acquire_news_ondemand_key()
        assert result == "key1"
        consume.assert_called_once_with("polygon_key1_ondemand_ohlcv", 1)


async def test_news_ondemand_key_falls_back_to_key1_when_key2_saturated():
    with patch("ingest.polygon_keys.settings") as mock_settings, \
         patch("ingest.polygon_keys.consume_rate_limit", side_effect=[False, True]) as consume:
        mock_settings.POLYGON_API_KEY = "key1"
        mock_settings.POLYGON_API_KEY_2 = "key2"
        from ingest.polygon_keys import acquire_news_ondemand_key
        result = await acquire_news_ondemand_key()
        assert result == "key1"
        assert consume.call_args_list[-1].args == ("polygon_key1_ondemand_ohlcv", 1)


async def test_news_ondemand_key_raises_when_neither_key_configured():
    """Confirms the on-demand news lane still degrades gracefully when
    neither key is configured, rather than hanging or crashing —
    app/api/data.py's _run_news_backfill_task catches this and just logs,
    it doesn't crash the request."""
    with patch("ingest.polygon_keys.settings") as mock_settings:
        mock_settings.POLYGON_API_KEY = ""
        mock_settings.POLYGON_API_KEY_2 = ""
        from ingest.polygon_keys import acquire_news_ondemand_key
        with pytest.raises(RuntimeError, match="POLYGON_API_KEY"):
            await acquire_news_ondemand_key()


async def test_news_ondemand_key_raises_when_both_keys_saturated():
    with patch("ingest.polygon_keys.settings") as mock_settings, \
         patch("ingest.polygon_keys.consume_rate_limit", return_value=False), \
         patch("ingest.polygon_keys.asyncio.sleep", new=AsyncMock()):
        mock_settings.POLYGON_API_KEY = "key1"
        mock_settings.POLYGON_API_KEY_2 = "key2"
        from ingest.polygon_keys import acquire_news_ondemand_key
        with pytest.raises(RuntimeError, match="rate limit"):
            await acquire_news_ondemand_key(max_wait_seconds=3)


def test_consume_daily_limit_uses_daily_key_and_ttl():
    mock_redis = MagicMock()
    mock_redis.eval.return_value = 1
    with patch("app.core.rate_limiter.redis_client", mock_redis):
        from app.core.rate_limiter import _daily_key, consume_daily_limit
        assert consume_daily_limit("ai:u", 300) is True
        args = mock_redis.eval.call_args.args
        assert args[1:] == (1, _daily_key("ai:u"), 90000, 300)
