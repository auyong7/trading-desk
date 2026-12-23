"""Tests for Phase 3 AI Celery tasks: registration, scheduling, and selection logic."""
import json
from unittest.mock import MagicMock

from app.tasks.ai_tasks import select_auto_setup_symbols

_REMOVED_TASKS = ["premarket_daily_brief", "earnings_playbooks", "weekly_sector_rotation"]


def test_ai_tasks_registered():
    from app.worker import celery_app
    task_names = list(celery_app.tasks.keys())
    assert "app.tasks.ai_tasks.auto_trade_setups" in task_names
    for task in _REMOVED_TASKS:
        assert f"app.tasks.ai_tasks.{task}" not in task_names


def test_ai_beat_schedule_entries():
    """Only the nightly setups stay scheduled; brief, playbooks and sector
    rotation are click-only (generated from the UI, once per ET day)."""
    from app.worker import celery_app
    beat = celery_app.conf.beat_schedule
    # chained off the score refresh instead of a fixed slot, so it never
    # reads the previous night's scores while the refresh is still running
    assert "auto-trade-setups" not in beat
    assert beat["nightly-score-refresh"]["kwargs"] == {"chain_setups": True}
    for entry in ["premarket-daily-brief", "earnings-playbooks", "weekly-sector-rotation"]:
        assert entry not in beat


def test_select_auto_setup_symbols_threshold():
    scores = {"AAPL": 80.0, "MSFT": 70.0, "TSLA": 60.0, "NVDA": 90.0}
    selected = select_auto_setup_symbols(scores)
    assert selected == ["NVDA", "AAPL"]  # >70 only, sorted descending


def test_select_auto_setup_symbols_cap():
    scores = {f"SYM{i}": 76.0 + i for i in range(10)}
    selected = select_auto_setup_symbols(scores, cap=5)
    assert len(selected) == 5
    assert selected[0] == "SYM9"  # highest score first


def test_select_auto_setup_symbols_empty():
    assert select_auto_setup_symbols({}) == []
    assert select_auto_setup_symbols({"AAPL": 50.0}) == []


def test_tasks_skip_without_api_key(mocker):
    """auto_trade_setups returns cleanly (no crash, no API call) when the AI
    layer is not configured. Mocks ai_enabled() directly — patching the env
    key alone is a no-op when a DB-backed system_settings row exists — and
    redis_client as defense in depth against writing to the shared dev Redis."""
    from app.tasks import ai_tasks
    mocker.patch("ai.base.ai_enabled", return_value=False)
    mocker.patch("app.core.redis_client.redis_client")
    spy = mocker.patch("ai.base.get_analyst")
    ai_tasks.auto_trade_setups.run()
    spy.assert_not_called()


def test_ai_ready_respects_disabled_job_flag(mocker):
    from app.tasks.ai_tasks import _ai_ready
    mocker.patch("ai.base.ai_enabled", return_value=True)
    mocker.patch("app.core.system_settings.get_effective_bool", return_value=False)
    assert _ai_ready("auto_trade_setups") is False


def test_ai_ready_manual_bypasses_disabled_job_flag(mocker):
    from app.tasks.ai_tasks import _ai_ready
    mocker.patch("ai.base.ai_enabled", return_value=True)
    get_bool = mocker.patch("app.core.system_settings.get_effective_bool", return_value=False)
    assert _ai_ready("auto_trade_setups", manual=True) is True
    get_bool.assert_not_called()


def test_ai_ready_skips_scheduled_run_on_non_market_day(mocker):
    from app.tasks.ai_tasks import _ai_ready
    mocker.patch("ai.base.ai_enabled", return_value=True)
    mocker.patch("app.core.system_settings.get_effective_bool", return_value=True)
    mocker.patch("app.core.market_calendar.is_market_day", return_value=False)
    assert _ai_ready("auto_trade_setups") is False
    assert _ai_ready("auto_trade_setups", manual=True) is True


def test_ai_ready_allows_scheduled_run_on_market_day(mocker):
    from app.tasks.ai_tasks import _ai_ready
    mocker.patch("ai.base.ai_enabled", return_value=True)
    mocker.patch("app.core.system_settings.get_effective_bool", return_value=True)
    mocker.patch("app.core.market_calendar.is_market_day", return_value=True)
    assert _ai_ready("auto_trade_setups") is True


def test_ai_ready_still_requires_api_key_when_manual(mocker):
    from app.tasks.ai_tasks import _ai_ready
    mocker.patch("ai.base.ai_enabled", return_value=False)
    assert _ai_ready("auto_trade_setups", manual=True) is False


def _setup_task_mocks(mocker, today_rows: dict):
    mocker.patch("app.tasks.ai_tasks._ai_ready", return_value=True)
    mocker.patch("app.core.score_cache.load_scores", return_value={"NVDA": 90.0, "AAPL": 80.0})
    mocker.patch("ai.context.build_symbol_context", side_effect=lambda s: {"symbol": s})
    mocker.patch("ai.base.response_language", return_value="en")
    analyst = MagicMock()
    analyst.get_trade_setup.side_effect = lambda s, ctx: {"thesis": f"new {s}"}
    mocker.patch("ai.base.get_analyst", return_value=analyst)
    get_today = mocker.patch("app.core.ai_generations.get_today",
                             side_effect=lambda kind, sym, lang: today_rows.get(sym))
    save = mocker.patch("app.core.ai_generations.save",
                        side_effect=lambda kind, sym, lang, payload, source, email: dict(payload))
    redis = mocker.patch("app.core.redis_client.redis_client")
    return analyst, get_today, save, redis


def test_auto_trade_setups_reuses_today_row(mocker):
    from app.tasks import ai_tasks
    analyst, get_today, save, redis = _setup_task_mocks(
        mocker, {"NVDA": {"setup": {"thesis": "clicked earlier"}, "generated_today": True}})

    ai_tasks.auto_trade_setups.run()

    assert [c.args[0] for c in analyst.get_trade_setup.call_args_list] == ["AAPL"]
    assert get_today.call_args_list[0].args == ("trade_setup", "NVDA", "en")
    assert [c.args[1] for c in save.call_args_list] == ["AAPL"]
    payload = json.loads(redis.setex.call_args.args[2])
    assert redis.setex.call_args.args[0] == "ai:trade_setups"
    by_sym = {s["symbol"]: s for s in payload["setups"]}
    assert by_sym["NVDA"]["setup"] == {"thesis": "clicked earlier"}
    assert by_sym["AAPL"]["setup"] == {"thesis": "new AAPL"}


def test_auto_trade_setups_saves_new_rows(mocker):
    from app.tasks import ai_tasks
    _, _, save, _ = _setup_task_mocks(mocker, {})

    ai_tasks.auto_trade_setups.run()

    args = save.call_args_list[0].args
    assert args[:3] == ("trade_setup", "NVDA", "en")
    assert args[3]["setup"] == {"thesis": "new NVDA"}
    assert args[3]["context"] == {"symbol": "NVDA"}
    assert "prompt_version" in args[3]
    assert args[4:] == ("celery_beat", None)


def test_auto_trade_setups_feeds_execution_from_saved_row(mocker):
    """If a concurrent click saved first, save() returns that row; the
    execution cache must carry the same setup the DB holds."""
    from app.tasks import ai_tasks
    _, _, save, redis = _setup_task_mocks(mocker, {})
    save.side_effect = lambda kind, sym, lang, payload, source, email: {
        "setup": {"thesis": f"winner {sym}"}, "generated_today": True}

    ai_tasks.auto_trade_setups.run()

    payload = json.loads(redis.setex.call_args.args[2])
    assert {s["symbol"]: s["setup"]["thesis"] for s in payload["setups"]} == {
        "NVDA": "winner NVDA", "AAPL": "winner AAPL"}
