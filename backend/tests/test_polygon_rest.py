import json
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock

import pytest

from ingest.polygon_rest import backfill_symbol, fetch_ohlcv, in_session, normalize_bar

_MON = datetime(2026, 12, 7, 5, tzinfo=timezone.utc)  # Polygon daily stamp: midnight ET


@pytest.fixture
def polygon_fixture():
    with open("tests/fixtures/polygon_ohlcv_AAPL_1d.json") as f:
        return json.load(f)


def test_normalize_bar_converts_milliseconds(polygon_fixture):
    raw = polygon_fixture["results"][0]
    bar = normalize_bar(raw, "AAPL", "1d")
    assert bar["symbol"] == "AAPL"
    assert bar["timeframe"] == "1d"
    assert bar["close"] == raw["c"]
    assert bar["volume"] == raw["v"]
    # timestamp in ms → datetime
    assert bar["time"].year == 2024


def test_normalize_bar_handles_index_ticker_with_no_volume():
    # Polygon index tickers (I:SPX, I:COMP, ...) aren't traded, so their
    # bars carry no "v"/"vw" keys at all — must not KeyError.
    raw = {"t": 1704067200000, "o": 4700.0, "h": 4720.0, "l": 4690.0, "c": 4710.0}
    bar = normalize_bar(raw, "I:SPX", "1d")
    assert bar["volume"] is None
    assert bar["vwap"] is None
    assert bar["close"] == 4710.0


@pytest.mark.asyncio
async def test_fetch_ohlcv_uses_fixture(polygon_fixture, mocker):
    mocker.patch("ingest.polygon_rest._call_polygon_api", return_value=polygon_fixture)
    bars = await fetch_ohlcv("AAPL", "1d", date(2024, 1, 1), date(2024, 1, 10))
    assert len(bars) == len(polygon_fixture["results"])
    assert bars[0]["symbol"] == "AAPL"


def _ms(iso: str) -> int:
    return int(datetime.fromisoformat(iso).timestamp() * 1000)


@pytest.mark.asyncio
async def test_fetch_ohlcv_drops_weekend_daily_bars(mocker):
    # Nasdaq overnight session opens Sun 21:00 ET; a Sunday-dated daily bar must not land
    raw = {"results": [
        {"t": _ms("2026-12-06T00:00:00-05:00"), "o": 1, "h": 1, "l": 1, "c": 1, "v": 10},  # Sun
        {"t": _ms("2026-12-07T00:00:00-05:00"), "o": 1, "h": 1, "l": 1, "c": 1, "v": 10},  # Mon
    ]}
    mocker.patch("ingest.polygon_rest._call_polygon_api", return_value=raw)
    bars = await fetch_ohlcv("AAPL", "1d", date(2026, 12, 4), date(2026, 12, 7))
    assert [b["time"].day for b in bars] == [7]


@pytest.mark.asyncio
async def test_fetch_ohlcv_drops_overnight_intraday_bars(mocker):
    times = ["2026-12-06T21:00:00-05:00",  # Sun overnight → drop
             "2026-12-07T03:55:00-05:00",  # overnight → drop
             "2026-12-07T04:00:00-05:00",  # pre-market → keep
             "2026-12-07T09:30:00-05:00",  # regular → keep
             "2026-12-07T19:55:00-05:00",  # post-market → keep
             "2026-12-07T20:00:00-05:00"]  # session break → drop
    raw = {"results": [{"t": _ms(t), "o": 1, "h": 1, "l": 1, "c": 1, "v": 10} for t in times]}
    mocker.patch("ingest.polygon_rest._call_polygon_api", return_value=raw)
    bars = await fetch_ohlcv("AAPL", "5m", date(2026, 12, 6), date(2026, 12, 7))
    assert [b["time"].timestamp() * 1000 for b in bars] == [_ms(t) for t in times[2:5]]


@pytest.mark.asyncio
async def test_fetch_ohlcv_drops_nyse_holiday_daily_bars(mocker):
    raw = {"results": [
        {"t": _ms("2027-01-18T00:00:00-05:00"), "o": 1, "h": 1, "l": 1, "c": 1, "v": 10},  # MLK Day
        {"t": _ms("2027-01-19T00:00:00-05:00"), "o": 1, "h": 1, "l": 1, "c": 1, "v": 10},
    ]}
    mocker.patch("ingest.polygon_rest._call_polygon_api", return_value=raw)
    bars = await fetch_ohlcv("AAPL", "1d", date(2027, 1, 15), date(2027, 1, 19))
    assert [b["time"].day for b in bars] == [19]


@pytest.mark.asyncio
async def test_fetch_ohlcv_unknown_timeframe_filtered_as_daily(mocker):
    # _call_polygon_api falls back to daily bars for unknown timeframes; the
    # 04:00-20:00 intraday window must not drop their midnight-ET stamps
    raw = {"results": [{"t": _ms("2026-12-07T00:00:00-05:00"), "o": 1, "h": 1, "l": 1, "c": 1, "v": 10}]}
    mocker.patch("ingest.polygon_rest._call_polygon_api", return_value=raw)
    bars = await fetch_ohlcv("AAPL", "1D", date(2026, 12, 7), date(2026, 12, 7))
    assert len(bars) == 1


@pytest.mark.asyncio
async def test_backfill_symbol_overnight_only_bars_skip_alias_lookup(mocker):
    """Bars that all fall outside the session still prove Polygon covers the
    symbol — no rename probe, and nothing is stored."""
    overnight = {"symbol": "AAPL", "timeframe": "5m",
                 "time": datetime(2026, 12, 7, 3, tzinfo=timezone.utc), "close": 1.0}  # 22:00 ET Sun
    mocker.patch("ingest.polygon_rest.fetch_ohlcv", AsyncMock(return_value=[overnight]))
    resolve = mocker.patch("ingest.ticker_aliases.resolve_renamed_ticker")
    upsert = mocker.patch("ingest.ohlcv_store.upsert_bars", AsyncMock(return_value=0))
    session = AsyncMock()

    await backfill_symbol("AAPL", "5m", date(2026, 12, 6), date(2026, 12, 7), session, ondemand=True)

    resolve.assert_not_called()
    upsert.assert_called_once_with([], session, source="polygon")


def test_outlier_detection_flags_large_move():
    from ingest.polygon_rest import is_outlier
    # 25% single-candle move → outlier
    bar = {"open": 100.0, "close": 126.0, "high": 127.0, "low": 99.0}
    assert is_outlier(bar) is True


def test_outlier_detection_passes_normal():
    from ingest.polygon_rest import is_outlier
    bar = {"open": 100.0, "close": 103.0, "high": 104.0, "low": 99.5}
    assert is_outlier(bar) is False


@pytest.mark.asyncio
async def test_backfill_symbol_retries_via_resolved_alias_when_empty(mocker):
    """A renamed symbol (e.g. RE -> EG) comes back with zero bars under its
    old ticker — must retry with the resolved current ticker and store the
    result under the originally-requested symbol, not the resolved one."""
    fetch = mocker.patch(
        "ingest.polygon_rest.fetch_ohlcv",
        AsyncMock(side_effect=[[], [{"symbol": "EG", "timeframe": "1d", "time": _MON, "close": 1.0}]]))
    mocker.patch("ingest.ticker_aliases.resolve_renamed_ticker", AsyncMock(return_value="EG"))
    upsert = mocker.patch("ingest.ohlcv_store.upsert_bars", AsyncMock(return_value=1))
    session = AsyncMock()

    count = await backfill_symbol("RE", "1d", date(2024, 1, 1), date(2024, 1, 10), session, ondemand=True)

    assert count == 1
    assert fetch.call_args_list[0].args[0] == "RE"
    assert fetch.call_args_list[1].args[0] == "EG"
    stored_bars = upsert.call_args.args[0]
    assert stored_bars[0]["symbol"] == "RE"  # relabeled back to the requested symbol


@pytest.mark.asyncio
async def test_backfill_symbol_skips_alias_lookup_when_not_ondemand(mocker):
    """Scheduled bulk ingest must not spend extra Polygon calls probing for
    renames — only the on-demand path does."""
    mocker.patch("ingest.polygon_rest.fetch_ohlcv", AsyncMock(return_value=[]))
    resolve = mocker.patch("ingest.ticker_aliases.resolve_renamed_ticker")
    upsert = mocker.patch("ingest.ohlcv_store.upsert_bars", AsyncMock(return_value=0))
    session = AsyncMock()

    count = await backfill_symbol("RE", "1d", date(2024, 1, 1), date(2024, 1, 10), session, ondemand=False)

    assert count == 0
    resolve.assert_not_called()
    upsert.assert_called_once_with([], session, source="polygon")


@pytest.mark.asyncio
async def test_backfill_symbol_no_alias_found_upserts_empty(mocker):
    """A genuinely uncovered/bogus symbol — the alias lookup runs but finds
    nothing, so no retry happens and the result is still an empty upsert,
    not an error."""
    fetch = mocker.patch("ingest.polygon_rest.fetch_ohlcv", AsyncMock(return_value=[]))
    mocker.patch("ingest.ticker_aliases.resolve_renamed_ticker", AsyncMock(return_value=None))
    upsert = mocker.patch("ingest.ohlcv_store.upsert_bars", AsyncMock(return_value=0))
    session = AsyncMock()

    count = await backfill_symbol("BOGUS", "1d", date(2024, 1, 1), date(2024, 1, 10), session, ondemand=True)

    assert count == 0
    fetch.assert_called_once()  # never retried
    upsert.assert_called_once_with([], session, source="polygon")


@pytest.mark.asyncio
async def test_backfill_symbol_nonempty_bars_skip_alias_lookup(mocker):
    """The common case — real bars came back on the first try — must never
    touch the alias-discovery path at all."""
    mocker.patch("ingest.polygon_rest.fetch_ohlcv",
                 AsyncMock(return_value=[{"symbol": "AAPL", "timeframe": "1d", "time": _MON, "close": 1.0}]))
    resolve = mocker.patch("ingest.ticker_aliases.resolve_renamed_ticker")
    mocker.patch("ingest.ohlcv_store.upsert_bars", AsyncMock(return_value=1))
    session = AsyncMock()

    await backfill_symbol("AAPL", "1d", date(2024, 1, 1), date(2024, 1, 10), session, ondemand=True)

    resolve.assert_not_called()


@pytest.mark.parametrize("stamp, keep", [
    # EDT (UTC-4), incl. the 2027-03-15 Monday after spring-forward
    ("2027-03-15T07:55:00+00:00", False),  # 03:55 EDT
    ("2027-03-15T08:00:00+00:00", True),   # 04:00 EDT
    ("2027-03-15T23:55:00+00:00", True),   # 19:55 EDT
    ("2027-03-16T00:00:00+00:00", False),  # 20:00 EDT
    # EST (UTC-5), the 2027-11-08 Monday after fall-back
    ("2027-11-08T08:55:00+00:00", False),  # 03:55 EST
    ("2027-11-08T09:00:00+00:00", True),   # 04:00 EST
    ("2027-11-09T00:55:00+00:00", True),   # 19:55 EST
    ("2027-11-09T01:00:00+00:00", False),  # 20:00 EST
])
def test_in_session_intraday_cutoffs_track_dst(stamp, keep):
    assert in_session({"timeframe": "5m", "time": datetime.fromisoformat(stamp)}) is keep
