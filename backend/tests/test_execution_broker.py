"""AlpacaBroker wrapper with a mocked TradingClient — no live API calls."""
from types import SimpleNamespace

import pytest


def _fake_order(**overrides):
    base = dict(
        id="ord-123", client_order_id="cli-1", symbol="AAPL", side="buy",
        qty="10", filled_qty="0", order_type="market", order_class="bracket",
        limit_price=None, stop_price=None, filled_avg_price=None, status="new",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


@pytest.fixture
def broker(mocker, mock_effective_setting):
    """AlpacaBroker with a mocked TradingClient and fake credentials."""
    mock_effective_setting(setting="key")
    mock_client = mocker.MagicMock()
    mocker.patch("alpaca.trading.client.TradingClient", return_value=mock_client)
    from execution.broker import AlpacaBroker
    return AlpacaBroker(), mock_client


def test_broker_requires_credentials(mock_effective_setting):
    mock_effective_setting(setting="")
    from execution.broker import AlpacaBroker, broker_enabled
    assert broker_enabled() is False
    with pytest.raises(RuntimeError):
        AlpacaBroker()


def test_paper_flag_is_read_through_get_effective_bool(broker):
    """AlpacaBroker.paper comes from get_effective_bool("ALPACA_PAPER"),
    not a direct settings read — the broker fixture mocks that resolver
    call, and this checks the result actually reaches wrapper.paper."""
    wrapper, _ = broker
    assert wrapper.paper is True


def test_get_account_normalized(broker):
    wrapper, client = broker
    client.get_account.return_value = SimpleNamespace(id="acct-1",
        equity="100000.5", last_equity="99000", cash="50000",
        buying_power="200000", portfolio_value="100000.5", trading_blocked=False)
    account = wrapper.get_account()
    assert account["equity"] == 100000.5
    assert account["last_equity"] == 99000.0
    assert account["paper"] is True


def test_submit_bracket_builds_bracket_request(broker):
    wrapper, client = broker
    client.submit_order.return_value = _fake_order()
    summary = wrapper.submit_bracket("AAPL", 10, "buy", take_profit=120.0, stop_loss=93.0)
    assert summary["broker_order_id"] == "ord-123"
    req = client.submit_order.call_args.args[0]
    assert str(req.order_class.value) == "bracket"
    assert float(req.take_profit.limit_price) == 120.0
    assert float(req.stop_loss.stop_price) == 93.0
    # DAY legs would expire at the close and leave the position without a stop
    assert req.time_in_force.value == "gtc"


def test_submit_oco_builds_gtc_sell_pair(broker):
    wrapper, client = broker
    client.submit_order.return_value = _fake_order(side="sell", order_class="oco")
    wrapper.submit_oco("AAPL", 6, take_profit=120.0, stop_loss=93.0)
    req = client.submit_order.call_args.args[0]
    assert (req.side.value, req.order_class.value, req.time_in_force.value) == ("sell", "oco", "gtc")
    assert float(req.take_profit.limit_price) == 120.0
    assert float(req.stop_loss.stop_price) == 93.0


def test_get_order_legs_includes_the_oco_parent(broker):
    wrapper, client = broker
    leg = _fake_order(id="stop", side="sell", order_type="stop", submitted_at=None, filled_at=None)
    client.get_order_by_id.return_value = _fake_order(
        id="tp", side="sell", order_class="oco", submitted_at=None, filled_at=None, legs=[leg])
    assert [o["broker_order_id"] for o in wrapper.get_order_legs("tp")] == ["tp", "stop"]


def test_fill_summary_partial_fill_detection(broker):
    wrapper, _ = broker
    summary = wrapper.fill_summary(_fake_order(qty="10", filled_qty="4",
                                               status="partially_filled"))
    assert summary["partial_fill"] is True
    assert summary["remaining_qty"] == 6.0
    full = wrapper.fill_summary(_fake_order(qty="10", filled_qty="10", status="filled"))
    assert full["partial_fill"] is False
    assert full["remaining_qty"] == 0.0


def test_get_positions_normalized(broker):
    wrapper, client = broker
    client.get_all_positions.return_value = [SimpleNamespace(
        symbol="AAPL", qty="10", avg_entry_price="100", current_price="105",
        market_value="1050", unrealized_pl="50", unrealized_plpc="0.05")]
    positions = wrapper.get_positions()
    assert positions[0]["symbol"] == "AAPL"
    assert positions[0]["market_value"] == 1050.0


def test_cancel_and_close_all(broker):
    wrapper, client = broker
    wrapper.cancel_order("ord-123")
    client.cancel_order_by_id.assert_called_once_with("ord-123")
    client.close_all_positions.return_value = [SimpleNamespace(body=SimpleNamespace(id="o1")), SimpleNamespace(body=None)]
    wrapper.fill_summary = lambda o: {"broker_order_id": o.id}
    assert wrapper.close_all_positions() == [{"broker_order_id": "o1"}]
    client.close_all_positions.assert_called_once_with(cancel_orders=True)


def test_session_has_timeout_adapter_mounted(mock_effective_setting):
    # Uses a real TradingClient (construction makes no network calls, just
    # builds a requests.Session) so the mounted adapter can be inspected.
    mock_effective_setting(setting="key")
    from execution.broker import AlpacaBroker, _TimeoutHTTPAdapter
    wrapper = AlpacaBroker()
    adapter = wrapper._client._session.get_adapter("https://")
    assert isinstance(adapter, _TimeoutHTTPAdapter)
    assert adapter._timeout == 10


def test_get_clock_normalizes_alpaca_clock(broker):
    wrapper, client = broker
    clock = SimpleNamespace(is_open=True, next_open="2026-07-20T09:30:00-04:00",
                            next_close="2026-07-17T16:00:00-04:00")
    client.get_clock.return_value = clock
    result = wrapper.get_clock()
    assert result == {"is_open": True,
                      "next_open": "2026-07-20T09:30:00-04:00",
                      "next_close": "2026-07-17T16:00:00-04:00"}


def test_submit_bracket_passes_client_order_id(broker):
    wrapper, client = broker
    client.submit_order.return_value = _fake_order(client_order_id="exec-abc123")
    wrapper.submit_bracket("AAPL", 10, "buy", take_profit=120.0, stop_loss=93.0,
                           client_order_id="exec-abc123")
    req = client.submit_order.call_args.args[0]
    assert req.client_order_id == "exec-abc123"


def test_submit_bracket_retries_transient_failure_then_succeeds(broker):
    wrapper, client = broker
    client.submit_order.side_effect = [ConnectionError("blip"), _fake_order()]
    summary = wrapper.submit_bracket("AAPL", 10, "buy", take_profit=120.0, stop_loss=93.0,
                                     client_order_id="exec-retry")
    assert summary["broker_order_id"] == "ord-123"
    assert client.submit_order.call_count == 2


def test_submit_bracket_recovers_duplicate_client_order_id_via_lookup(broker):
    from alpaca.common.exceptions import APIError
    wrapper, client = broker
    client.submit_order.side_effect = APIError(
        "client_order_id must be unique for 7 days")
    client.get_order_by_client_id.return_value = _fake_order(client_order_id="exec-dup")
    summary = wrapper.submit_bracket("AAPL", 10, "buy", take_profit=120.0, stop_loss=93.0,
                                     client_order_id="exec-dup")
    assert summary["broker_order_id"] == "ord-123"
    client.get_order_by_client_id.assert_called_once_with("exec-dup")


def test_submit_bracket_recovers_duplicate_client_order_id_spaced_variant(broker):
    from alpaca.common.exceptions import APIError
    wrapper, client = broker
    client.submit_order.side_effect = APIError(
        "client order id must be unique for 7 days")
    client.get_order_by_client_id.return_value = _fake_order(client_order_id="exec-dup2")
    summary = wrapper.submit_bracket("AAPL", 10, "buy", take_profit=120.0, stop_loss=93.0,
                                     client_order_id="exec-dup2")
    assert summary["broker_order_id"] == "ord-123"


def test_submit_bracket_reraises_unrelated_api_errors(broker):
    from alpaca.common.exceptions import APIError
    wrapper, client = broker
    client.submit_order.side_effect = APIError("insufficient buying power")
    with pytest.raises(APIError):
        wrapper.submit_bracket("AAPL", 10, "buy", take_profit=120.0, stop_loss=93.0,
                               client_order_id="exec-x")
    client.get_order_by_client_id.assert_not_called()
    assert client.submit_order.call_count == 1  # not retried — this is a permanent rejection


def test_list_open_orders_requests_nested_and_max_limit(broker):
    wrapper, client = broker
    client.get_orders.return_value = [_fake_order()]
    wrapper.list_open_orders()
    req = client.get_orders.call_args.args[0]
    assert req.nested is True
    assert req.limit == 500


def test_get_order_by_client_id_normalizes(broker):
    wrapper, client = broker
    client.get_order_by_client_id.return_value = _fake_order()
    result = wrapper.get_order_by_client_id("exec-1")
    assert result["broker_order_id"] == "ord-123"


def test_get_latest_price_reads_iex_latest_trade(broker, mocker):
    wrapper, _ = broker
    data_client = mocker.MagicMock()
    data_client.get_stock_latest_trade.return_value = {"AAOI": SimpleNamespace(price=34.6)}
    mocker.patch("alpaca.data.historical.StockHistoricalDataClient", return_value=data_client)
    assert wrapper.get_latest_price("AAOI") == 34.6
    req = data_client.get_stock_latest_trade.call_args.args[0]
    assert req.symbol_or_symbols == "AAOI"
    assert str(getattr(req.feed, "value", req.feed)) == "iex"


def test_get_order_legs_requests_nested_and_normalizes_with_timestamps(broker):
    from datetime import datetime, timezone
    wrapper, client = broker
    filled_at = datetime(2026, 11, 25, 14, 37, tzinfo=timezone.utc)
    leg = _fake_order(id="leg-stop", side="sell", qty="240", filled_qty="240",
                      order_type="stop", order_class="bracket", stop_price="34.8",
                      filled_avg_price="34.29", status="filled",
                      submitted_at=filled_at, filled_at=filled_at)
    client.get_order_by_id.return_value = _fake_order(legs=[leg])
    legs = wrapper.get_order_legs("ord-123")
    assert client.get_order_by_id.call_args.args[0] == "ord-123"
    assert client.get_order_by_id.call_args.args[1].nested is True
    assert legs == [{**wrapper.fill_summary(leg), "submitted_at": filled_at, "filled_at": filled_at}]
    client.get_order_by_id.return_value = _fake_order(legs=None)
    assert wrapper.get_order_legs("ord-123") == []


def test_fill_summary_carries_broker_fill_time(broker):
    from datetime import datetime, timezone
    wrapper, _ = broker
    ts = datetime(2026, 11, 6, 15, 4, 47, tzinfo=timezone.utc)
    assert wrapper.fill_summary(_fake_order(status="filled", filled_at=ts))["filled_at"] == ts
    assert wrapper.fill_summary(_fake_order())["filled_at"] is None


def test_list_filled_orders_keeps_only_fills_and_pages(broker):
    from datetime import datetime, timezone
    wrapper, client = broker
    t = datetime(2026, 9, 11, tzinfo=timezone.utc)
    filled = _fake_order(id="f", filled_qty="1", status="filled", submitted_at=t, filled_at=t)
    canceled = _fake_order(id="c", filled_qty="0", status="canceled", submitted_at=t, filled_at=None)
    client.get_orders.side_effect = [[filled] * 250 + [canceled] * 250, [filled]]
    out = wrapper.list_filled_orders(t)
    assert len(out) == 251 and client.get_orders.call_count == 2
    assert out[0]["submitted_at"] == t and out[0]["filled_at"] == t


def test_split_activity_symbols(broker):
    from datetime import date
    wrapper, client = broker
    client.get.return_value = [{"symbol": "SNDK", "activity_type": "SPLIT"}, {"symbol": None}]
    assert wrapper.split_activity_symbols(date(2026, 11, 1)) == {"SNDK"}
    assert client.get.call_args.args[1]["activity_types"] == "SPLIT"


def test_fill_summary_dates_a_canceled_partial_fill(broker):
    from datetime import datetime, timezone
    wrapper, _ = broker
    canceled_at = datetime(2026, 6, 1, 20, 0, tzinfo=timezone.utc)
    partial = wrapper.fill_summary(_fake_order(
        qty="10", filled_qty="4", status="canceled", filled_at=None, canceled_at=canceled_at))
    assert partial["filled_at"] == canceled_at
    unfilled = wrapper.fill_summary(_fake_order(
        qty="10", filled_qty="0", status="canceled", filled_at=None, canceled_at=canceled_at))
    assert unfilled["filled_at"] is None


def test_account_carries_its_id(broker):
    wrapper, client = broker
    client.get_account.return_value = SimpleNamespace(
        id="acct-1", equity="1", last_equity="1", cash="1", buying_power="1",
        portfolio_value="1", trading_blocked=False)
    assert wrapper.get_account()["account_id"] == "acct-1"
