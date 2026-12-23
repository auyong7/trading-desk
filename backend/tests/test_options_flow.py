from ingest.options_flow import detect_sweeps


def test_detect_large_call_sweep():
    trades = [{
        "sip_timestamp": 1706745600000000000,
        "size": 1000,
        "open_interest": 50,
        "details": {"contract_type": "call"},
    }]
    sweeps = detect_sweeps(trades)
    assert len(sweeps) == 1
    assert sweeps[0]["score"] == 1.0
    assert sweeps[0]["contract_type"] == "CALL"


def test_detect_large_put_sweep():
    trades = [{
        "sip_timestamp": 1706745600000000000,
        "size": 600,
        "open_interest": 200,
        "details": {"contract_type": "put"},
    }]
    sweeps = detect_sweeps(trades)
    assert len(sweeps) == 1
    assert sweeps[0]["score"] == 0.0


def test_small_trade_not_flagged():
    trades = [{
        "sip_timestamp": 1706745600000000000,
        "size": 10,
        "open_interest": 500,
        "details": {"contract_type": "call"},
    }]
    sweeps = detect_sweeps(trades)
    assert sweeps == []


def test_oi_multiplier_sweep():
    # size >= 10x OI → sweep even if size < 500
    trades = [{
        "sip_timestamp": 1706745600000000000,
        "size": 100,
        "open_interest": 5,  # 100 >= 50 (10x OI)
        "details": {"contract_type": "call"},
    }]
    sweeps = detect_sweeps(trades)
    assert len(sweeps) == 1


def test_empty_trades():
    assert detect_sweeps([]) == []
