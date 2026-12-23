"""add_ohlcv_sentiment_compression

Revision ID: 9914f42d5dda
Revises: d0d1825057a5
Create Date: 2026-09-18 19:06:23.469763

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9914f42d5dda'
down_revision: Union[str, None] = 'd0d1825057a5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    for table, segmentby in [("ohlcv", "symbol, timeframe"), ("sentiment", "symbol, source")]:
        try:
            conn.execute(sa.text("SAVEPOINT _ts_compress"))
            conn.execute(sa.text(f"""
                ALTER TABLE {table} SET (
                    timescaledb.compress,
                    timescaledb.compress_segmentby = '{segmentby}',
                    timescaledb.compress_orderby = 'time DESC'
                )
            """))
            conn.execute(sa.text(
                f"SELECT add_compression_policy('{table}', INTERVAL '30 days', if_not_exists => TRUE)"
            ))
            conn.execute(sa.text("RELEASE SAVEPOINT _ts_compress"))
        except Exception as exc:
            conn.execute(sa.text("ROLLBACK TO SAVEPOINT _ts_compress"))
            conn.execute(sa.text("RELEASE SAVEPOINT _ts_compress"))
            op.get_context().impl.static_output(f"-- WARNING: enable compression failed for {table}: {exc}")


def downgrade() -> None:
    conn = op.get_bind()

    for table in ("ohlcv", "sentiment"):
        try:
            conn.execute(sa.text("SAVEPOINT _ts_compress"))
            conn.execute(sa.text(
                f"SELECT remove_compression_policy('{table}', if_exists => TRUE)"
            ))
            conn.execute(sa.text(
                f"SELECT decompress_chunk(c, if_compressed => TRUE) FROM show_chunks('{table}') c"
            ))
            conn.execute(sa.text(f"ALTER TABLE {table} SET (timescaledb.compress = false)"))
            conn.execute(sa.text("RELEASE SAVEPOINT _ts_compress"))
        except Exception as exc:
            conn.execute(sa.text("ROLLBACK TO SAVEPOINT _ts_compress"))
            conn.execute(sa.text("RELEASE SAVEPOINT _ts_compress"))
            op.get_context().impl.static_output(f"-- WARNING: downgrade compress-disable failed for {table}: {exc}")
