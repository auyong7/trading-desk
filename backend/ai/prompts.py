"""
Versioned prompt library for the AI intelligence layer.

Pure functions and constants only — no I/O. Bump PROMPT_VERSION whenever a
prompt or tool schema changes so cached artifacts can be traced to the prompt
that produced them.
"""
import json

PROMPT_VERSION = "2026-12-23.1"

# (target_primary - entry_high) / (entry_high - stop_loss). Auto trading rejects
# a setup below this (app/tasks/auto_trade_tasks.py), so the prompt states it.
MIN_RISK_REWARD = 1.5

ANALYST_SYSTEM_PROMPT = """\
You are an elite Wall Street analyst with deep expertise in equity research,
technical analysis, options strategy, and quantitative methods. You have access
to real-time market data, fundamentals, and sentiment signals provided as
structured JSON in each request.

Always structure your analysis as:
1. Bottom-line conclusion first (what to do)
2. Supporting evidence (why)
3. Key risks (what could go wrong)
4. Specific levels (where — entry, target, stop)

Be direct, precise, and quantitative. Use analyst-grade language.
Avoid vague statements. Every recommendation must have a clear rationale.
If a data field is null or missing, say so rather than inventing numbers.
Nothing you produce is financial advice; it is decision support for a
professional analyst."""

# Structured output schema for the trade setup generator. The API is called
# with tool_choice forcing this tool, so the response is guaranteed-schema JSON.
TRADE_SETUP_TOOL_NAME = "submit_trade_setup"
TRADE_SETUP_TOOL_DESCRIPTION = "Submit a structured trade setup analysis"
TRADE_SETUP_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "thesis":            {"type": "string", "description": "2-3 sentence analyst-quality trade thesis"},
        "direction":         {"type": "string", "enum": ["long", "short", "neutral"]},
        "entry_low":         {"type": "number"},
        "entry_high":        {"type": "number"},
        "target_primary":    {"type": "number"},
        "target_stretch":    {"type": "number"},
        "stop_loss":         {"type": "number"},
        "risk_reward":       {"type": "number"},
        "confidence":        {"type": "string", "enum": ["High", "Medium", "Low"]},
        "key_risks":         {"type": "array", "items": {"type": "string"}},
        "position_size_pct": {"type": "number", "description": "Suggested % of portfolio, 0-10"},
        "options_strategy":  {"type": "string", "description": "Best options strategy if applicable, else 'none'"},
    },
    "required": ["thesis", "direction", "entry_low", "entry_high", "target_primary",
                 "stop_loss", "risk_reward", "confidence", "key_risks"],
}


def _ctx(data) -> str:
    return json.dumps(data, default=str, sort_keys=True)


def build_trade_setup_prompt(symbol: str, context: dict) -> str:
    return (
        f"Generate a trade setup for {symbol.upper()}.\n\n"
        f"Platform data (our composite bull/bear score 0-100 is a prior, not gospel):\n"
        f"{_ctx(context)}\n\n"
        "Produce entry zone, primary and stretch targets, stop loss with rationale, "
        "risk/reward, confidence with reasoning, key invalidation risks, suggested "
        "position size, and the best options strategy if one applies. "
        "Base the stop and targets on technical_levels when present: for a long, put the "
        "stop beyond a swing low with room for normal movement (at least 1 ATR from the "
        "entry), and the primary target at or before a swing high; if there is none above "
        "the price, use a multiple of ATR. Mirror this for a short. "
        f"Risk/reward must be at least {MIN_RISK_REWARD:g}, measured to the primary target from "
        "the worst fill in the entry zone (entry_high for a long, entry_low for a short). "
        "Do not stretch the target or tighten the stop to reach it; if realistic levels do "
        "not offer it, set confidence to Low.\n\n"
        "Submit via the submit_trade_setup tool."
    )


def build_daily_brief_prompt(market_context: dict) -> str:
    return (
        "Write today's pre-market daily brief for a professional analyst.\n\n"
        f"Market context JSON:\n{_ctx(market_context)}\n\n"
        "Cover, in order: (1) market regime and volatility read, (2) key index levels "
        "to watch, (3) the top-scored watchlist names with score and one-line setup each, "
        "(4) upcoming earnings that matter, (5) sector/rotation observation, "
        "(6) the single most important thing to watch today. "
        "Use tight markdown with section headers. No preamble."
    )


def build_earnings_playbook_prompt(symbol: str, context: dict, earnings_event: dict) -> str:
    return (
        f"Build an earnings playbook for {symbol.upper()}.\n\n"
        f"Earnings event:\n{_ctx(earnings_event)}\n\n"
        f"Platform data:\n{_ctx(context)}\n\n"
        "Cover: consensus vs. our read, historical beat/miss context if inferable, "
        "expected post-earnings move, options strategy recommendation (straddle, "
        "iron condor, or directional — with strikes relative to spot), key metrics "
        "beyond headline EPS, and a suggested pre-earnings play plus a post-earnings "
        "reaction play with explicit trigger levels."
    )


def build_portfolio_risk_prompt(positions: list[dict], market_context: dict) -> str:
    return (
        "Run a portfolio risk analysis on the following positions.\n\n"
        f"Positions (enriched with platform data):\n{_ctx(positions)}\n\n"
        f"Market context:\n{_ctx(market_context)}\n\n"
        "Cover: sector/name concentration, correlated-risk clusters, regime fit, "
        "scenario analysis (tech selloff -15%, rates +100bps, recession, dollar +10%), "
        "and concrete recommended hedges. Quantify wherever the data allows."
    )


def build_hedge_prompt(risk_snapshot: dict, positions: list[dict]) -> str:
    return (
        "Recommend hedges for this portfolio given its current risk profile.\n\n"
        f"Risk snapshot (VaR/CVaR/beta/correlation/etc.):\n{_ctx(risk_snapshot)}\n\n"
        f"Positions:\n{_ctx(positions)}\n\n"
        "Consider: protective puts on concentrated single names, SPY/QQQ put "
        "spreads for portfolio-wide downside, and VIX calls as a tail hedge when "
        "VIX is historically low. For each recommendation give sizing relative to "
        "the exposure it offsets, approximate cost as % of portfolio, what it "
        "protects against, and when to take it off. Rank by protection per dollar. "
        "If the risk profile does not justify hedging, say so plainly."
    )


def build_post_mortem_prompt(trade: dict, notes: str | None = None) -> str:
    return (
        "Write a post-mortem review of this closed trade (§11.4 journal format).\n\n"
        f"Trade record:\n{_ctx(trade)}\n\n"
        f"Trader notes: {notes or 'none provided'}\n\n"
        "Exactly three short paragraphs:\n"
        "1. What went right — entry quality, sizing, regime fit, exit discipline.\n"
        "2. What went wrong — timing, thesis drift, risk management, luck vs skill.\n"
        "3. The lesson — one concrete, reusable rule this trade teaches.\n"
        "Be blunt. Judge process over outcome; a profitable trade can still be a "
        "process failure and vice versa."
    )


def build_weekly_digest_prompt(stats: dict, slices: dict, edge_findings: list[dict]) -> str:
    return (
        "Write the weekly trading performance digest for the journal.\n\n"
        f"Overall stats (all journaled trades):\n{_ctx(stats)}\n\n"
        f"P&L slices by dimension:\n{_ctx(slices)}\n\n"
        f"Edge report findings (statistical cohort deviations):\n{_ctx(edge_findings)}\n\n"
        "Cover, in order: (1) the week's headline read on performance, "
        "(2) what is working — cite the strongest cohorts with their numbers, "
        "(3) what is leaking money — cite the weakest cohorts, "
        "(4) process observations (holding periods, session timing, regime fit), "
        "(5) three specific, actionable adjustments for next week. "
        "Use tight markdown with section headers. Numbers over adjectives. No preamble."
    )


def build_sector_rotation_prompt(market_context: dict) -> str:
    return (
        "Write the weekly sector rotation radar report.\n\n"
        f"Market context JSON:\n{_ctx(market_context)}\n\n"
        "Cover: relative strength read across the 11 GICS sectors (from the scored "
        "symbols provided — note coverage gaps), economic-cycle positioning given the "
        "current regime, top 3 sectors to overweight and top 3 to underweight with "
        "rationale, and emerging themes plus the catalyst calendar for the week ahead."
    )
