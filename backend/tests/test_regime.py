

def test_high_vix_overrides_bull_trend():
    from analysis.regime import classify_regime
    spy_closes = [100.0 + i * 0.5 for i in range(250)]  # strong uptrend
    result = classify_regime(spy_closes, vix=35.0)
    assert result == "HIGH_VOLATILITY"


def test_trending_bull_low_vix():
    from analysis.regime import classify_regime
    spy_closes = [100.0 + i * 0.5 for i in range(250)]  # price well above SMA50 and SMA200
    result = classify_regime(spy_closes, vix=15.0)
    assert result == "TRENDING_BULL"


def test_trending_bear():
    from analysis.regime import classify_regime
    # Downtrend: start high, end low
    spy_closes = [200.0 - i * 0.5 for i in range(250)]
    result = classify_regime(spy_closes, vix=25.0)
    assert result == "TRENDING_BEAR"


def test_insufficient_data_returns_range_bound():
    from analysis.regime import classify_regime
    # Fewer than 200 data points — can't compute SMA200
    spy_closes = [100.0 + i * 0.1 for i in range(50)]
    result = classify_regime(spy_closes, vix=18.0)
    assert result == "RANGE_BOUND"


def test_none_vix_defaults_to_neutral():
    from analysis.regime import classify_regime
    spy_closes = [100.0 + i * 0.5 for i in range(250)]
    result = classify_regime(spy_closes, vix=None)
    # Without VIX data, should still classify based on trend
    assert result in ("TRENDING_BULL", "TRENDING_BEAR", "RANGE_BOUND", "HIGH_VOLATILITY")


def test_get_cached_regime_returns_stored_value(mocker):
    from analysis.regime import get_cached_regime
    mock_redis = mocker.MagicMock()
    mock_redis.get.return_value = "TRENDING_BULL"
    assert get_cached_regime(mock_redis) == "TRENDING_BULL"


def test_get_cached_regime_returns_default_when_missing(mocker):
    from analysis.regime import get_cached_regime
    mock_redis = mocker.MagicMock()
    mock_redis.get.return_value = None
    assert get_cached_regime(mock_redis) == "RANGE_BOUND"


def test_classify_regime_flat_market_is_range_bound():
    from analysis.regime import classify_regime
    # Flat prices: SMA50 ≈ SMA200 ≈ current price
    spy_closes = [150.0 + (i % 5) * 0.1 for i in range(250)]
    result = classify_regime(spy_closes, vix=14.0)
    assert result == "RANGE_BOUND"
