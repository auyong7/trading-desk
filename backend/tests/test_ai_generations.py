"""Tests for app.core.ai_generations — the once-per-ET-day store for AI output.
DB tests run against the conftest scratch (`*_test`) database only."""
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.core.ai_generations import (
    _LOCK_TTL,
    GenerationInProgress,
    et_today,
    generation_lock,
    get_latest,
    get_today,
    save,
)


@pytest.fixture
def clean_rows(db_ok):
    from sqlalchemy.engine import make_url

    from app.core.config import settings
    from app.core.database import sync_engine
    assert make_url(settings.DATABASE_SYNC_URL).database.endswith("_test")

    def _wipe():
        with sync_engine.begin() as conn:
            conn.execute(text("DELETE FROM ai_generations"))
    _wipe()
    yield
    _wipe()


def test_et_today_uses_new_york_date():
    # 2026-11-14 03:30 UTC is still 2026-11-13 in New York (EST, UTC-5)
    assert et_today(datetime(2026, 11, 14, 3, 30, tzinfo=timezone.utc)) == date(2026, 11, 13)


def test_save_then_get_today_and_latest(clean_rows):
    row = save("daily_brief", "", "en", {"brief": "# B"}, "http", "a@x.com")
    assert row["brief"] == "# B" and row["generated_today"] is True
    assert row["generated_at"]
    assert get_today("daily_brief", "", "en")["brief"] == "# B"
    assert get_latest("daily_brief", "", "en")["brief"] == "# B"
    assert get_today("daily_brief", "", "zh-TW") is None


def test_save_conflict_returns_existing_row(clean_rows):
    save("trade_setup", "NVDA", "en", {"setup": {"thesis": "first"}}, "http", None)
    row = save("trade_setup", "NVDA", "en", {"setup": {"thesis": "second"}}, "http", None)
    assert row["setup"]["thesis"] == "first"


def test_get_latest_returns_older_day_with_generated_today_false(clean_rows):
    from app.core.database import sync_engine
    with sync_engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO ai_generations (kind, symbol, trade_date, language, payload, source)
            VALUES ('earnings_playbook', 'AAPL', :d, 'en', '{"playbook": "# old"}', 'http')
        """), {"d": et_today() - timedelta(days=1)})
    row = get_latest("earnings_playbook", "AAPL", "en")
    assert row["playbook"] == "# old" and row["generated_today"] is False
    assert get_today("earnings_playbook", "AAPL", "en") is None


def test_get_latest_judges_generated_today_by_given_day(clean_rows):
    yesterday = et_today() - timedelta(days=1)
    save("daily_brief", "", "en", {"brief": "late"}, "http", None, day=yesterday)
    # Request started yesterday (midnight ET passed mid-request): still "today".
    assert get_latest("daily_brief", "", "en", day=yesterday)["generated_today"] is True
    assert get_latest("daily_brief", "", "en")["generated_today"] is False


def test_get_latest_none_when_no_rows(clean_rows):
    assert get_latest("sector_rotation", "", "en") is None


def test_generation_lock_raises_when_held(mocker):
    redis = mocker.patch("app.core.ai_generations.redis_client")
    redis.set.return_value = None
    with pytest.raises(GenerationInProgress):
        with generation_lock("daily_brief", "", "en"):
            pass
    redis.delete.assert_not_called()


def test_save_and_get_today_use_given_day(clean_rows):
    """A click at 23:59 ET whose provider call ends after midnight is filed
    under the day the click started, the re-select uses that same day, and
    generated_today is judged against that day (Generate button doesn't flip)."""
    yesterday = et_today() - timedelta(days=1)
    row = save("daily_brief", "", "en", {"brief": "late"}, "http", None, day=yesterday)
    assert row["brief"] == "late" and row["generated_today"] is True
    assert get_today("daily_brief", "", "en", day=yesterday)["brief"] == "late"
    assert get_today("daily_brief", "", "en") is None


def test_save_raises_when_row_missing_after_insert(mocker):
    """Explicit error, not an assert (stripped under python -O)."""
    mocker.patch("app.core.ai_generations.sync_engine")
    mocker.patch("app.core.ai_generations.get_today", return_value=None)
    with pytest.raises(RuntimeError):
        save("daily_brief", "", "en", {"brief": "x"}, "http", None)


def test_lock_ttl_outlasts_provider_retries():
    # Anthropic/OpenAI SDK default: 600 s timeout x up to 3 attempts.
    assert _LOCK_TTL >= 1800


def test_generation_lock_releases_only_its_own_token(mocker):
    """Release is compare-and-delete: a lock that expired and was re-taken by
    another request must not be deleted by the first request's finally."""
    redis = mocker.patch("app.core.ai_generations.redis_client")
    redis.set.return_value = True
    with generation_lock("daily_brief", "", "en", day=date(2026, 11, 13)):
        pass
    key, token = redis.set.call_args.args
    assert key == "ai:gen_lock:daily_brief::2026-11-13:en"
    assert redis.set.call_args.kwargs == {"nx": True, "ex": _LOCK_TTL}
    redis.delete.assert_not_called()
    script, nkeys, ekey, etoken = redis.eval.call_args.args
    assert (nkeys, ekey, etoken) == (1, key, token)
    assert "get" in script and "del" in script


def test_generation_lock_releases_on_exception(mocker):
    redis = mocker.patch("app.core.ai_generations.redis_client")
    redis.set.return_value = True
    with pytest.raises(ValueError):
        with generation_lock("daily_brief", "", "en"):
            raise ValueError
    redis.eval.assert_called_once()
