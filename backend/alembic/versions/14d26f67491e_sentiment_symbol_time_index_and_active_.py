"""sentiment symbol time index and active alert partial index

Revision ID: 14d26f67491e
Revises: fc1d2e3f4a5b
Create Date: 2026-09-28 23:25:13.203725

Audit 2026-09-25 §4.5: sentiment's PK is ordered (time, symbol, source),
while the hot query pattern (ai/context.py, analysis/score_engine.py,
app/api/data.py's sentiment history) filters WHERE symbol = :sym AND
time > ... with no source predicate — the PK's leading `time` column can't
serve that as an index range scan on symbol. (symbol, source, time DESC)
was the audit's other candidate, but only two of the four cited call sites
(analysis/scanner.py's sweep count, the news-freshness MAX(time) check)
filter on source too, and a symbol-only benchmark of that shape wouldn't
use it as efficiently as (symbol, time DESC) — added just the one index
that serves the majority pattern, not both.

Benchmarked against the live dev DB (22k sentiment rows, 431 symbols, 2
TimescaleDB chunks) with EXPLAIN (ANALYZE, BUFFERS): no measurable win at
this scale — the PK-based ChunkAppend plan is already fast when each
chunk is small. That's expected; the audit's own methodology note says to
validate against production-like data, and this dataset isn't that. The
index is added on the standard time-series argument (symbol+time lookups
degrade as rows-per-chunk grow with more tracked symbols/sources) rather
than a demonstrated local win — re-benchmark before assuming it's still
earning its write cost once the table is meaningfully larger.

watch_alerts.active has no index; app/services/watch_alerts.evaluate_alerts
runs `WHERE active ORDER BY id` every cycle. Only 5 rows in dev (too small
for any index to show a difference) but a partial index costs nothing on
the (already small) inactive rows and skips them entirely as alert history
accumulates.
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '14d26f67491e'
down_revision: Union[str, None] = 'fc1d2e3f4a5b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # TimescaleDB propagates a hypertable index to every chunk automatically.
    op.create_index('ix_sentiment_symbol_time', 'sentiment', ['symbol', 'time'],
                    unique=False, postgresql_ops={'time': 'DESC'})
    op.create_index('ix_watch_alerts_active', 'watch_alerts', ['id'],
                    unique=False, postgresql_where='active')


def downgrade() -> None:
    op.drop_index('ix_watch_alerts_active', table_name='watch_alerts')
    op.drop_index('ix_sentiment_symbol_time', table_name='sentiment')
