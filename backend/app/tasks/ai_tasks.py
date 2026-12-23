"""
Phase 3 AI layer scheduled tasks: nightly auto-triggered trade setups.

The daily brief, earnings playbooks and sector rotation report are click-only
(generated from the UI via the /ai routes, at most once per ET day — see
app/core/ai_generations.py). The nightly setups also count as that ticker's
setup for the day, and still feed the ai:trade_setups execution cache.
Tasks skip cleanly (log + return) when the AI layer is not configured.
"""
import json
import logging
from datetime import datetime, timezone

from app.tasks.failure_handling import _on_failure
from app.worker import celery_app

logger = logging.getLogger(__name__)

AUTO_SETUP_THRESHOLD = 70.0 # composite score that auto-triggers a setup
AUTO_SETUP_CAP = 5           # max Sonnet calls per nightly run (cost control)


_JOB_ENABLED_KEYS = {
    "auto_trade_setups": "AI_JOB_AUTO_TRADE_SETUPS_ENABLED",
}


def _ai_ready(task_name: str, manual: bool = False) -> bool:
    from ai.base import ai_enabled
    if not ai_enabled():
        logger.info("%s skipped: ANTHROPIC_API_KEY not configured", task_name)
        return False
    if not manual:
        from app.core import market_calendar
        today = market_calendar.eastern_today()
        if not market_calendar.is_market_day(today):
            logger.info("%s skipped: %s is not a US market day", task_name, today)
            return False
        key = _JOB_ENABLED_KEYS.get(task_name)
        if key:
            from app.core.system_settings import get_effective_bool
            if not get_effective_bool(key):
                logger.info("%s skipped: %s is disabled", task_name, key)
                return False
    return True


def select_auto_setup_symbols(
    scores: dict[str, float],
    threshold: float = AUTO_SETUP_THRESHOLD,
    cap: int = AUTO_SETUP_CAP,
) -> list[str]:
    """Top `cap` symbols whose composite score crosses the bullish threshold."""
    qualifying = [(sym, s) for sym, s in scores.items() if s > threshold]
    qualifying.sort(key=lambda x: x[1], reverse=True)
    return [sym for sym, _ in qualifying[:cap]]


@celery_app.task(name="app.tasks.ai_tasks.auto_trade_setups")
def auto_trade_setups(manual: bool = False, user_email: str | None = None):
    """
    Generate structured trade setups for symbols whose nightly composite
    score crossed the bullish threshold. Runs after nightly_score_refresh.
    """
    if not _ai_ready("auto_trade_setups", manual=manual):
        return
    from ai.base import get_analyst, response_language
    from ai.context import build_symbol_context
    from ai.prompts import PROMPT_VERSION
    from app.core.ai_generations import get_today, save
    from app.core.redis_client import redis_client
    from app.core.score_cache import load_scores

    scores = load_scores()

    symbols = select_auto_setup_symbols(scores)
    if not symbols:
        logger.info("auto_trade_setups: no symbols above %.0f", AUTO_SETUP_THRESHOLD)
        return

    try:
        analyst_email = user_email if manual else None
        source = "manual_run" if manual else "celery_beat"
        analyst = get_analyst(user_email=analyst_email, source=source)
        language = response_language(analyst_email)
        setups = []
        for symbol in symbols:
            try:
                # Once per ET day: a setup already generated today (e.g. from
                # the stock page) is reused rather than paid for again.
                row = get_today("trade_setup", symbol, language)
                if row:
                    setup = row["setup"]
                else:
                    context = build_symbol_context(symbol)
                    setup = analyst.get_trade_setup(symbol, context)
                    # save() returns the stored row — a concurrent click's if
                    # it won the race — so execution trades what the DB holds.
                    setup = save("trade_setup", symbol, language,
                                 {"setup": setup, "context": context, "prompt_version": PROMPT_VERSION},
                                 source, analyst_email)["setup"]
                setups.append({"symbol": symbol, "score": scores[symbol], "setup": setup})
            except Exception as exc:
                logger.warning("Trade setup failed for %s: %s", symbol, exc)

        payload = {"setups": setups, "prompt_version": PROMPT_VERSION,
                   "generated_at": datetime.now(timezone.utc).isoformat()}
        redis_client.setex("ai:trade_setups", 60 * 60 * 26, json.dumps(payload, default=str))
        logger.info("Auto trade setups generated for %d symbols", len(setups))
    except Exception as exc:
        _on_failure("auto_trade_setups", exc)
        raise
