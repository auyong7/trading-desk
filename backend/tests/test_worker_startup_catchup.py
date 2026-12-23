def test_light_refresh_catchup_dispatches_once(mocker):
    redis = mocker.patch("app.core.redis_client.redis_client")
    redis.set.side_effect = [True, None]  # second worker loses the NX lock
    mock_chain = mocker.patch("celery.chain")
    send = mocker.patch("app.worker.celery_app.send_task")

    from app.worker import _catchup_light_refreshes_on_startup
    _catchup_light_refreshes_on_startup()
    _catchup_light_refreshes_on_startup()

    mock_chain.return_value.apply_async.assert_called_once()
    assert send.call_count == 3


class _FakeRedis:
    """Atomic SET NX EX with a controllable clock."""

    def __init__(self):
        import threading

        self._lock = threading.Lock()
        self.now = 0.0
        self.store: dict[str, float] = {}  # key -> expiry time
        self.ex_seen: list[int] = []

    def set(self, key, value, nx=False, ex=None):
        with self._lock:
            self.ex_seen.append(ex)
            if nx and self.store.get(key, 0) > self.now:
                return None
            self.store[key] = self.now + (ex if ex is not None else float("inf"))
            return True


def test_light_refresh_catchup_only_one_of_n_concurrent_workers_dispatches(mocker):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    n = 8
    mocker.patch("app.core.redis_client.redis_client", _FakeRedis())
    mock_chain = mocker.patch("celery.chain")
    send = mocker.patch("app.worker.celery_app.send_task")
    from app.worker import _catchup_light_refreshes_on_startup

    barrier = Barrier(n)

    def handler():
        barrier.wait()
        _catchup_light_refreshes_on_startup()

    with ThreadPoolExecutor(n) as pool:
        for f in [pool.submit(handler) for _ in range(n)]:
            f.result()

    mock_chain.return_value.apply_async.assert_called_once()
    assert send.call_count == 3


def test_light_refresh_catchup_lock_expires_so_crashed_holder_cannot_block(mocker):
    fake = _FakeRedis()
    mocker.patch("app.core.redis_client.redis_client", fake)
    mock_chain = mocker.patch("celery.chain")
    mocker.patch("app.worker.celery_app.send_task")
    from app.worker import _catchup_light_refreshes_on_startup

    _catchup_light_refreshes_on_startup()  # holder claims, then "crashes" (never releases)
    ttl = fake.ex_seen[0]
    assert isinstance(ttl, int) and 0 < ttl <= 600  # has a bounded TTL

    fake.now += ttl - 1
    _catchup_light_refreshes_on_startup()  # still held
    assert mock_chain.return_value.apply_async.call_count == 1

    fake.now += 2
    _catchup_light_refreshes_on_startup()  # expired -> next start catches up
    assert mock_chain.return_value.apply_async.call_count == 2
