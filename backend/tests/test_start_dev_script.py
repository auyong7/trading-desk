"""Regression guard: start-dev.sh once omitted ingest.feed_service, so no live
quotes reached /ws/quotes. Static check that the script launches it, and that
stop-dev.sh stops it."""
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def test_start_dev_launches_quote_feed_service():
    lines = (SCRIPTS / "start-dev.sh").read_text().splitlines()
    assert any(
        "python -m ingest.feed_service" in ln and "exec" in ln and not ln.lstrip().startswith("#")
        for ln in lines
    )


def test_stop_dev_stops_quote_feed_service():
    assert "ingest.feed_service" in (SCRIPTS / "stop-dev.sh").read_text()
