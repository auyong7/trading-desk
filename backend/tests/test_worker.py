import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def test_celery_app_importable():
    from app.worker import celery_app
    assert celery_app is not None
    assert celery_app.main == "trading_platform"


def test_nightly_sync_task_registered():
    from app.worker import celery_app
    task_names = list(celery_app.tasks.keys())
    assert any("nightly_universe_sync" in t for t in task_names)


def test_ohlcv_ingest_task_registered():
    from app.worker import celery_app
    task_names = list(celery_app.tasks.keys())
    assert any("scheduled_ohlcv_ingest" in t for t in task_names)


def test_p1_tasks_registered_with_beat_entries():
    import app.tasks.ingest_tasks  # noqa: F401 — force task registration
    from app.worker import celery_app
    task_names = list(celery_app.tasks.keys())
    for name in ("nightly_sector_refresh", "hourly_social_sentiment",
                 "options_flow_scan"):
        assert any(name in t for t in task_names), name
    beats = celery_app.conf.beat_schedule
    for entry in ("nightly-sector-refresh", "hourly-social-sentiment",
                  "options-flow-scan"):
        assert entry in beats, entry


def test_feed_staleness_task_registered_with_beat_entry():
    import app.tasks.ingest_tasks  # noqa: F401 — force task registration
    from app.worker import celery_app
    task_names = list(celery_app.tasks.keys())
    assert any("detect_feed_staleness" in t for t in task_names)
    assert "feed-staleness-check" in celery_app.conf.beat_schedule


def test_morning_historical_backfill_routed_to_backfill_queue():
    from app.worker import celery_app
    route = celery_app.conf.task_routes[
        "app.tasks.ingest_tasks.morning_historical_backfill"
    ]
    assert route == {"queue": "backfill"}


def test_bulk_beat_jobs_expire_stale_queued_copies():
    from app.worker import celery_app
    beats = celery_app.conf.beat_schedule
    expected = {
        "ohlcv-5min-ingest": 300,
        "options-flow-scan": 1800,
        "hourly-overview-priority-refresh": 3600,
        "hourly-news-sentiment": 3600,
    }
    for name, ttl in expected.items():
        assert beats[name]["options"]["expires"] == ttl, name


def test_trading_beat_jobs_expire_instead_of_running_late():
    """After a worker outage a 09:35 entry run must not start hours later."""
    from app.worker import celery_app
    beats = celery_app.conf.beat_schedule
    expected = {
        "execute-ai-setups": 900,
        "execute-noob-mode-setups": 900,
        "enforce-noob-mode-exits": 900,
        "sync-order-status": 120,
        "risk-monitor": 60,
    }
    for name, ttl in expected.items():
        assert beats[name].get("options", {}).get("expires") == ttl, name


TRADING_TASKS = (
    "app.tasks.ai_tasks.auto_trade_setups",
    "app.tasks.execution_tasks.execute_ai_setups",
    "app.tasks.execution_tasks.execute_noob_mode_setups",
    "app.tasks.execution_tasks.enforce_noob_mode_exits",
    "app.tasks.execution_tasks.daily_circuit_reset",
    "app.tasks.execution_tasks.sync_order_status",
    "app.tasks.execution_tasks.sync_single_order",
    "app.tasks.risk_tasks.risk_monitor",
)


def test_trading_tasks_routed_to_trading_queue():
    from app.worker import celery_app
    for name in TRADING_TASKS:
        assert celery_app.conf.task_routes.get(name) == {"queue": "trading"}, name


@pytest.mark.parametrize("rel", ["scripts/start-dev.sh", "infra/docker-compose.yml",
                                 "infra/docker-compose.prod.yml"])
def test_every_launcher_consumes_every_queue(rel):
    """A queue nobody consumes silently stops its tasks (external audit IN-5)."""
    from app.worker import celery_app
    lines = (REPO / rel).read_text().splitlines()
    code = "\n".join(ln for ln in lines if not ln.lstrip().startswith("#"))
    consumed = {q for group in re.findall(r'(?:--queues=|"-Q",\s*")([\w,]+)', code)
                for q in group.split(",")}
    routed = {route["queue"] for route in celery_app.conf.task_routes.values()}
    assert routed | {"celery"} <= consumed


# ── log files (external audit IN-4) ──────────────────────────────────────────
def test_the_image_logs_to_the_mounted_folder():
    assert "ENV LOG_DIR=/app/logs" in (REPO / "backend/Dockerfile").read_text()
    assert ":/app/logs" in (REPO / "infra/docker-compose.prod.yml").read_text()


def _worker_logs_to(tmp_path, *argv):
    """Which files a process started with `argv` writes to, and what is in them."""
    code = ("import sys, logging; sys.argv = ['celery', *sys.argv[1:]]\n"
            "from app import worker\n"
            "main, task = logging.getLogger('a'), logging.getLogger('b')\n"
            "worker._add_file_handler(main); worker._add_file_handler(task)\n"
            "main.warning('from main'); task.warning('from task')\n"
            "assert main.handlers == task.handlers, 'two handlers on one file break rotation'\n")
    subprocess.run([sys.executable, "-c", code, *argv], check=True, timeout=50,
                   cwd=REPO / "backend", env={**os.environ, "LOG_DIR": str(tmp_path / "logs")})
    return {f.name: f.read_text() for f in (tmp_path / "logs").iterdir()}


@pytest.mark.parametrize("argv,name", [
    (["worker"], "worker.log"),
    (["worker", "--hostname=trading@%h"], "trading.log"),
    (["beat"], "beat.log"),
])
def test_each_worker_writes_its_own_log_file_in_log_dir(tmp_path, argv, name):
    files = _worker_logs_to(tmp_path, *argv)
    assert list(files) == [name]
    assert "from main" in files[name] and "from task" in files[name]
