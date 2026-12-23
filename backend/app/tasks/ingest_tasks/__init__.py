"""Celery ingest tasks, split by domain. Task names stay `app.tasks.ingest_tasks.<name>`
(beat schedule, queue routes and .delay() callers are unchanged); every task is re-exported here."""
from app.tasks.ingest_tasks.fundamentals import (  # noqa: F401
    nightly_fmp_ratios_cleanup,
    nightly_fundamentals_refresh,
    nightly_score_refresh,
    nightly_sector_refresh,
    weekly_company_tickers_refresh,
)
from app.tasks.ingest_tasks.macro import (  # noqa: F401
    hourly_regime_refresh,
    hourly_vix_refresh,
    hourly_yield_refresh,
    nightly_macro_refresh,
)
from app.tasks.ingest_tasks.ohlcv import (  # noqa: F401
    detect_candle_gaps,
    detect_feed_staleness,
    hourly_overview_priority_refresh,
    morning_historical_backfill,
    nightly_universe_sync,
    restate_split_history,
    same_day_close_backfill,
    scheduled_ohlcv_ingest,
)
from app.tasks.ingest_tasks.ondemand import (  # noqa: F401
    ondemand_fundamentals_backfill,
    ondemand_news_backfill,
    ondemand_ohlcv_backfill,
    ondemand_symbol_meta_backfill,
)
from app.tasks.ingest_tasks.scans import (  # noqa: F401
    evaluate_watch_alerts,
    nightly_insider_scan,
    nightly_options_chain,
    options_flow_scan,
    premarket_scan,
)
from app.tasks.ingest_tasks.sentiment import (  # noqa: F401
    daily_av_news_sentiment,
    hourly_marketaux_sentiment,
    hourly_news_sentiment,
    hourly_social_sentiment,
)
