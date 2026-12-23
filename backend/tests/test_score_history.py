"""Per-day score history for score-driven backtests (audit roadmap P2-16)."""

import pandas as pd
import pytest
from sqlalchemy import text

from backtest.data import attach_score_history
from backtest.strategies import _composite_or_technical
from tests.backtest_fixtures import trending_frame


@pytest.fixture
def history_rows(db_ok):
    from app.core.database import sync_engine
    with sync_engine.begin() as conn:
        conn.execute(text("DELETE FROM score_history WHERE symbol = 'TSTSH'"))
    yield sync_engine
    with sync_engine.begin() as conn:
        conn.execute(text("DELETE FROM score_history WHERE symbol = 'TSTSH'"))


def test_attach_score_history_ffills_and_leaves_prehistory_nan(history_rows):
    engine = history_rows
    df = trending_frame(n=60)
    days = list(df.index)
    # write scores for two mid-frame days only
    with engine.begin() as conn:
        for day, comp in [(days[30], 80.0), (days[40], 30.0)]:
            conn.execute(text("""
                INSERT INTO score_history (day, symbol, composite)
                VALUES (:d, 'TSTSH', :c)
            """), {"d": day.date(), "c": comp})

    out = attach_score_history(df, "TSTSH")
    assert pd.isna(out["composite_score"].iloc[10])       # before history
    assert out["composite_score"].iloc[30] == 80.0
    assert out["composite_score"].iloc[35] == 80.0        # forward-filled
    assert out["composite_score"].iloc[45] == 30.0


def test_attach_score_history_without_rows_is_all_nan(history_rows):
    out = attach_score_history(trending_frame(n=30), "TSTSH")
    assert out["composite_score"].isna().all()


def test_strategies_prefer_composite_and_fall_back():
    df = trending_frame(n=80)
    # no column at all → technical fallback (a real Series, not NaN)
    fallback = _composite_or_technical(df)
    assert fallback.notna().any()

    df2 = df.copy()
    df2["composite_score"] = float("nan")
    df2.loc[df2.index[50]:, "composite_score"] = 90.0
    blended = _composite_or_technical(df2)
    assert (blended.iloc[55:] == 90.0).all()              # persisted wins
    assert blended.iloc[:50].equals(fallback.iloc[:50])   # pre-history falls back
