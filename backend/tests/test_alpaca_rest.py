from datetime import date, datetime, timezone
from types import SimpleNamespace

from ingest.alpaca_rest import fetch_daily_bars


def _bar(symbol, close, timestamp=datetime(2026, 9, 15, 4, 0, tzinfo=timezone.utc)):
    return SimpleNamespace(
        timestamp=timestamp,
        open=100.0, high=101.0, low=99.0, close=close, volume=1000.0, vwap=100.5,
    )


async def test_fetch_daily_bars_noop_when_broker_disabled(mocker):
    mocker.patch("execution.broker.broker_enabled", return_value=False)
    mock_upsert = mocker.patch("ingest.ohlcv_store.upsert_bars", mocker.AsyncMock())

    count = await fetch_daily_bars(["SPY"], date(2026, 9, 15), session=object())

    assert count == 0
    mock_upsert.assert_not_called()


async def test_fetch_daily_bars_noop_for_empty_symbol_list(mocker):
    mock_upsert = mocker.patch("ingest.ohlcv_store.upsert_bars", mocker.AsyncMock())

    count = await fetch_daily_bars([], date(2026, 9, 15), session=object())

    assert count == 0
    mock_upsert.assert_not_called()


async def test_fetch_daily_bars_normalizes_and_upserts(mocker):
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    mocker.patch("app.core.system_settings.get_effective_setting", return_value="test")
    mock_upsert = mocker.patch("ingest.ohlcv_store.upsert_bars", mocker.AsyncMock(return_value=2))

    bar_set = SimpleNamespace(data={"SPY": [_bar("SPY", 757.39)], "QQQ": [_bar("QQQ", 704.54)]})
    mock_client = mocker.Mock()
    mock_client.get_stock_bars.return_value = bar_set
    mocker.patch("alpaca.data.historical.StockHistoricalDataClient", return_value=mock_client)

    count = await fetch_daily_bars(["SPY", "QQQ"], date(2026, 9, 15), session=object())

    assert count == 2
    assert mock_upsert.call_args.kwargs["source"] == "alpaca"
    bars = mock_upsert.call_args.args[0]
    by_symbol = {b["symbol"]: b for b in bars}
    assert by_symbol["SPY"]["close"] == 757.39
    assert by_symbol["QQQ"]["close"] == 704.54
    for b in bars:
        assert b["timeframe"] == "1d"
        assert b["time"] == datetime(2026, 9, 15, 4, 0, tzinfo=timezone.utc)


async def test_fetch_daily_bars_drops_non_market_day_bars(mocker):
    # Nasdaq overnight session (from 2026-12-06 21:00 ET) must not yield a Sunday-dated row
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    mocker.patch("app.core.system_settings.get_effective_setting", return_value="test")
    mock_upsert = mocker.patch("ingest.ohlcv_store.upsert_bars", mocker.AsyncMock(return_value=1))

    sunday = _bar("SPY", 1.0, datetime(2026, 12, 6, 5, 0, tzinfo=timezone.utc))
    monday = _bar("SPY", 2.0, datetime(2026, 12, 7, 5, 0, tzinfo=timezone.utc))
    mock_client = mocker.Mock()
    mock_client.get_stock_bars.return_value = SimpleNamespace(data={"SPY": [sunday, monday]})
    mocker.patch("alpaca.data.historical.StockHistoricalDataClient", return_value=mock_client)

    await fetch_daily_bars(["SPY"], date(2026, 12, 7), session=object())

    assert [b["close"] for b in mock_upsert.call_args.args[0]] == [2.0]
