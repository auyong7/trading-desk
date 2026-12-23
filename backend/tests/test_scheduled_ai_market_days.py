"""Scheduled AI jobs run only on US market days; the nightly setups run when
the score refresh finishes instead of at a fixed time."""
from unittest.mock import MagicMock


def _run_score_refresh(mocker, **kwargs):
    from app.tasks.ingest_tasks import fundamentals
    mocker.patch("analysis.regime.get_cached_regime", return_value="bull")
    mocker.patch("app.core.redis_client.redis_client")
    mocker.patch.object(fundamentals.asyncio, "run", side_effect=lambda coro: coro.close())
    send = mocker.patch.object(fundamentals.celery_app, "send_task")
    fundamentals.nightly_score_refresh.run(**kwargs)
    return send


def test_scheduled_score_refresh_chains_trade_setups(mocker):
    send = _run_score_refresh(mocker, chain_setups=True)
    send.assert_called_once_with("app.tasks.ai_tasks.auto_trade_setups")


def test_catchup_score_refresh_does_not_chain_trade_setups(mocker):
    send = _run_score_refresh(mocker)
    send.assert_not_called()


def test_startup_catchup_dispatches_score_refresh_without_chaining_setups(mocker):
    """A restart must never make paid AI calls: the worker_ready catch-up sends
    nightly_score_refresh without chain_setups, and nothing else."""
    from app.worker import _catchup_score_refresh_on_startup, celery_app
    engine = mocker.patch("app.core.database.sync_engine")
    engine.connect.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = None
    redis = mocker.patch("app.core.redis_client.redis_client")
    redis.set.return_value = True
    send = mocker.patch.object(celery_app, "send_task")

    _catchup_score_refresh_on_startup()

    send.assert_called_once_with("app.tasks.ingest_tasks.nightly_score_refresh")


def test_failed_score_refresh_does_not_chain_trade_setups(mocker):
    from app.tasks.ingest_tasks import fundamentals
    mocker.patch("analysis.regime.get_cached_regime", return_value="bull")
    mocker.patch("app.core.redis_client.redis_client")
    mocker.patch.object(fundamentals, "_on_failure")

    def boom(coro):
        coro.close()
        raise RuntimeError("db down")
    mocker.patch.object(fundamentals.asyncio, "run", side_effect=boom)
    send = mocker.patch.object(fundamentals.celery_app, "send_task")
    try:
        fundamentals.nightly_score_refresh.run(chain_setups=True)
    except RuntimeError:
        pass
    send.assert_not_called()


def test_weekly_digest_beat_runs_monday_morning():
    from app.worker import celery_app
    sched = celery_app.conf.beat_schedule["weekly-performance-digest"]["schedule"]
    assert sched.day_of_week == {1} and sched.hour == {6} and sched.minute == {0}


def _digest_mocks(mocker, market_day: bool):
    mocker.patch("ai.base.ai_enabled", return_value=True)
    mocker.patch("app.core.system_settings.get_effective_bool", return_value=True)
    mocker.patch("app.core.market_calendar.is_market_day", return_value=market_day)
    mocker.patch("app.core.redis_client.redis_client")
    mocker.patch("app.core.alerting.send_alert")
    mocker.patch("journal.repository.load_trades", return_value=[{"id": 1}])
    mocker.patch("journal.analytics.overall_stats",
                 return_value={"num_trades": 1, "win_rate_pct": 100, "total_pnl": 1})
    mocker.patch("journal.analytics.slice_pnl", return_value={})
    mocker.patch("journal.analytics.edge_report", return_value={"findings": []})
    analyst = MagicMock()
    analyst.weekly_digest.return_value = "digest"
    mocker.patch("ai.base.get_analyst", return_value=analyst)
    return analyst


def test_weekly_digest_skips_scheduled_run_on_non_market_day(mocker):
    from app.tasks.journal_tasks import weekly_performance_digest
    analyst = _digest_mocks(mocker, market_day=False)
    weekly_performance_digest.run()
    analyst.weekly_digest.assert_not_called()


def test_weekly_digest_manual_run_ignores_market_day(mocker):
    from app.tasks.journal_tasks import weekly_performance_digest
    analyst = _digest_mocks(mocker, market_day=False)
    weekly_performance_digest.run(manual=True, user_email="a@example.com")
    analyst.weekly_digest.assert_called_once()


def test_weekly_digest_scheduled_run_on_market_day(mocker):
    from app.tasks.journal_tasks import weekly_performance_digest
    analyst = _digest_mocks(mocker, market_day=True)
    weekly_performance_digest.run()
    analyst.weekly_digest.assert_called_once()
