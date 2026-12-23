"""Move every encrypted value to the current SETTINGS_ENCRYPTION_KEY.

    python -m app.core.key_rotation

Needs the old key in SETTINGS_ENCRYPTION_KEY_PREVIOUS. All or nothing: one
value that can't be read stops it and nothing is changed. Run again without
the old key, it proves that nothing needs that key any more.
"""
from sqlalchemy import Connection, text

from app.core import encryption
from app.core.database import sync_engine

_BATCH = 200


def _move(value: str | None, where: str) -> str | None:
    """`value` under the current key; the same string if it already is."""
    if value is None or encryption.uses_current_key(value):
        return value
    try:
        plain = encryption.decrypt(value)
    except ValueError as exc:
        raise ValueError(f"{where} can't be read with the configured keys; nothing was changed") from exc
    moved = encryption.encrypt(plain)
    assert encryption.decrypt(moved) == plain
    return moved


def _rotate_column(conn: Connection, table: str, key: str, column: str) -> int:
    changed = 0
    rows = conn.execute(text(
        f"SELECT {key}, {column} FROM {table} WHERE {column} IS NOT NULL FOR UPDATE")).fetchall()
    for row_key, value in rows:
        moved = _move(value, f"{table} {row_key}")
        if moved != value:
            conn.execute(text(f"UPDATE {table} SET {column} = :v WHERE {key} = :k"),
                         {"v": moved, "k": row_key})
            changed += 1
    return changed


def _rotate_ai_log(conn: Connection) -> int:
    changed = last_id = 0
    while rows := conn.execute(text("""
        SELECT id, request_data, response_data FROM ai_call_logs
        WHERE id > :last ORDER BY id LIMIT :n FOR UPDATE
    """), {"last": last_id, "n": _BATCH}).fetchall():
        for row_id, request, response in rows:
            moved = [_move(v, f"ai_call_logs {row_id}") for v in (request, response)]
            if moved != [request, response]:
                conn.execute(text("SELECT reencrypt_ai_call_log(:i, :q, :r)"),
                             {"i": row_id, "q": moved[0], "r": moved[1]})
                changed += 1
        last_id = rows[-1][0]
    return changed


def rotate(conn: Connection) -> dict[str, int]:
    """Rows changed per table, in the caller's transaction."""
    return {
        "system_settings": _rotate_column(conn, "system_settings", "key", "encrypted_value"),
        "users": _rotate_column(conn, "users", "id", "totp_secret_encrypted"),
        "ai_call_logs": _rotate_ai_log(conn),
    }


if __name__ == "__main__":
    with sync_engine.begin() as connection:
        counts = rotate(connection)
    for table_name, count in counts.items():
        print(f"{table_name}: {count} row(s) moved to the current key")
    print("Every stored value is now readable with SETTINGS_ENCRYPTION_KEY alone.")
