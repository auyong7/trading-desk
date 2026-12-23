"""Redis patching for the /data endpoints: app/api/data/ was split into several
modules that each bind their own `redis_client`, so a test patches all of them
with one shared mock."""
from contextlib import ExitStack, contextmanager
from unittest.mock import MagicMock, patch

_REDIS_MODULES = ("_backfill", "screener", "sentiment")


def patch_data_redis(mocker, mock=None):
    mock = mock if mock is not None else MagicMock()
    for name in _REDIS_MODULES:
        mocker.patch(f"app.api.data.{name}.redis_client", mock)
    return mock


@contextmanager
def data_redis(mock):
    with ExitStack() as stack:
        for name in _REDIS_MODULES:
            stack.enter_context(patch(f"app.api.data.{name}.redis_client", mock))
        yield mock
