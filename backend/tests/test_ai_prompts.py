"""Tests for the AI prompt library: builders and the trade-setup tool schema."""
from ai.prompts import (
    MIN_RISK_REWARD,
    PROMPT_VERSION,
    TRADE_SETUP_SCHEMA,
    TRADE_SETUP_TOOL_NAME,
    build_daily_brief_prompt,
    build_earnings_playbook_prompt,
    build_portfolio_risk_prompt,
    build_sector_rotation_prompt,
    build_trade_setup_prompt,
)


def test_prompt_version_set():
    assert isinstance(PROMPT_VERSION, str) and PROMPT_VERSION


def test_trade_setup_tool_schema():
    schema = TRADE_SETUP_SCHEMA
    assert TRADE_SETUP_TOOL_NAME == "submit_trade_setup"
    for field in ["thesis", "entry_low", "entry_high", "target_primary",
                  "stop_loss", "risk_reward", "confidence", "key_risks"]:
        assert field in schema["required"]
        assert field in schema["properties"]
    assert schema["properties"]["confidence"]["enum"] == ["High", "Medium", "Low"]


def test_trade_setup_prompt_embeds_symbol_and_context():
    prompt = build_trade_setup_prompt("nvda", {"composite_score": 82.5})
    assert "NVDA" in prompt
    assert "82.5" in prompt
    assert "submit_trade_setup" in prompt


def test_trade_setup_prompt_states_the_enforced_risk_reward():
    prompt = build_trade_setup_prompt("nvda", {})
    assert f"at least {MIN_RISK_REWARD:g}" in prompt
    assert "technical_levels" in prompt


def test_daily_brief_prompt_embeds_context():
    prompt = build_daily_brief_prompt({"market_regime": "TRENDING_BULL", "vix": 14.2})
    assert "TRENDING_BULL" in prompt
    assert "14.2" in prompt


def test_earnings_playbook_prompt_embeds_event():
    prompt = build_earnings_playbook_prompt(
        "aapl", {"composite_score": 70}, {"report_date": "2026-07-11", "eps_estimate": 2.1}
    )
    assert "AAPL" in prompt
    assert "2026-07-11" in prompt


def test_portfolio_risk_prompt_embeds_positions():
    prompt = build_portfolio_risk_prompt(
        [{"symbol": "AAPL", "quantity": 100}], {"market_regime": "RANGE_BOUND"}
    )
    assert "AAPL" in prompt
    assert "RANGE_BOUND" in prompt


def test_sector_rotation_prompt_embeds_context():
    prompt = build_sector_rotation_prompt({"top_scores": [{"symbol": "XLE", "score": 81}]})
    assert "XLE" in prompt
    assert "GICS" in prompt
