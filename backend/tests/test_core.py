from app.core.config import settings
from app.core.redis_client import redis_client


def _connect_cparams(engine):
    """The merged DBAPI connect kwargs SQLAlchemy will actually use — the
    only reliable way to introspect connect_args after engine creation,
    since neither engine exposes them as a plain public attribute."""
    import inspect
    sync_engine = getattr(engine, "sync_engine", engine)  # unwrap AsyncEngine
    return inspect.getclosurevars(sync_engine.pool._creator).nonlocals["cparams"]


def test_settings_loads():
    assert settings.DATABASE_URL.startswith("postgresql")
    assert settings.REDIS_URL.startswith("redis://")
    assert settings.POLYGON_API_KEY != ""


def test_redis_ping(redis_ok):
    result = redis_client.ping()
    assert result is True


def test_redis_clients_have_connect_and_socket_timeouts():
    from app.core.redis_client import redis_async, redis_client
    for client in (redis_client, redis_async):
        opts = client.connection_pool.connection_kwargs
        assert opts.get("socket_connect_timeout") == 2
        assert opts.get("socket_timeout") == 5


def test_sync_engine_has_connect_timeout():
    from app.core.database import sync_engine
    assert _connect_cparams(sync_engine).get("connect_timeout") == 5


def test_async_engine_has_connect_timeout():
    from app.core.database import async_engine
    assert _connect_cparams(async_engine).get("timeout") == 5
