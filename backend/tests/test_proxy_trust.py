"""TrustedProxyMiddleware: X-Forwarded-For trust scoped to a configured
proxy CIDR (audit 2026-09-25 M-11 — the rate limiter's client-IP bucketing
needs the real client IP, not nginx's, but only from a verified hop)."""
from app.core.proxy_trust import TrustedProxyMiddleware


def _middleware(trusted_cidrs: str, captured: dict):
    async def inner_app(scope, receive, send):
        captured["client"] = scope.get("client")
    return TrustedProxyMiddleware(inner_app, trusted_cidrs=trusted_cidrs)


def _scope(client_host: str | None, forwarded_for: str | None = None, scope_type: str = "http"):
    headers = []
    if forwarded_for is not None:
        headers.append((b"x-forwarded-for", forwarded_for.encode()))
    client = (client_host, 12345) if client_host is not None else None
    return {"type": scope_type, "client": client, "headers": headers}


async def _receive():
    return {"type": "http.request"}


async def _send(message):
    pass


async def test_disabled_by_default_leaves_client_untouched():
    captured: dict = {}
    middleware = _middleware("", captured)
    scope = _scope("172.28.0.2", forwarded_for="203.0.113.7")
    await middleware(scope, _receive, _send)
    assert captured["client"] == ("172.28.0.2", 12345)


async def test_untrusted_peer_leaves_client_untouched():
    captured: dict = {}
    middleware = _middleware("172.28.0.0/24", captured)
    scope = _scope("10.0.0.5", forwarded_for="203.0.113.7")  # peer outside the trusted CIDR
    await middleware(scope, _receive, _send)
    assert captured["client"] == ("10.0.0.5", 12345)


async def test_trusted_peer_resolves_client_from_forwarded_for():
    captured: dict = {}
    middleware = _middleware("172.28.0.0/24", captured)
    scope = _scope("172.28.0.2", forwarded_for="203.0.113.7")
    await middleware(scope, _receive, _send)
    assert captured["client"] == ("203.0.113.7", 0)


async def test_trusted_peer_without_forwarded_for_leaves_client_untouched():
    captured: dict = {}
    middleware = _middleware("172.28.0.0/24", captured)
    scope = _scope("172.28.0.2")
    await middleware(scope, _receive, _send)
    assert captured["client"] == ("172.28.0.2", 12345)


async def test_walks_past_chained_trusted_hops_to_the_real_client():
    """nginx appends via $proxy_add_x_forwarded_for; a second internal hop
    (e.g. a load balancer also inside the trusted CIDR) would append after
    it. The real, untrusted originating client is the first entry — reading
    from the right — that isn't itself a trusted proxy."""
    captured: dict = {}
    middleware = _middleware("172.28.0.0/24", captured)
    scope = _scope("172.28.0.9", forwarded_for="203.0.113.7, 172.28.0.5")
    await middleware(scope, _receive, _send)
    assert captured["client"] == ("203.0.113.7", 0)


async def test_all_hops_trusted_leaves_client_untouched():
    captured: dict = {}
    middleware = _middleware("172.28.0.0/24", captured)
    scope = _scope("172.28.0.9", forwarded_for="172.28.0.5")
    await middleware(scope, _receive, _send)
    assert captured["client"] == ("172.28.0.9", 12345)  # no untrusted hop found — left as-is


async def test_websocket_scope_also_resolved():
    captured: dict = {}
    middleware = _middleware("172.28.0.0/24", captured)
    scope = _scope("172.28.0.2", forwarded_for="203.0.113.7", scope_type="websocket")
    await middleware(scope, _receive, _send)
    assert captured["client"] == ("203.0.113.7", 0)


async def test_lifespan_scope_passed_through_unchanged():
    """Non-http/websocket scopes have no 'client' or 'headers' keys at all —
    must not be touched (or crash on a missing key)."""
    captured: dict = {}
    middleware = _middleware("172.28.0.0/24", captured)
    scope = {"type": "lifespan"}
    await middleware(scope, _receive, _send)
    assert captured["client"] is None


def test_frontend_nginx_forwards_only_the_resolved_client_ip():
    """Behind another TLS proxy: tpweb sits behind an outer nginx (172.18.0.0/16).
    tpweb must resolve the client from that hop's X-Forwarded-For and send the
    backend only that IP — appending ($proxy_add_x_forwarded_for) made the
    outer proxy the rightmost untrusted hop, collapsing every caller into
    one login rate-limit bucket (audit 2026-12-03 M3)."""
    from pathlib import Path
    conf = (Path(__file__).resolve().parents[2] / "frontend" / "nginx.conf").read_text()
    assert "set_real_ip_from 172.18.0.0/16;" in conf
    assert "real_ip_header X-Forwarded-For;" in conf
    assert "$proxy_add_x_forwarded_for" not in conf
    assert conf.count("proxy_set_header X-Forwarded-For $remote_addr;") == 5


async def test_single_hop_header_from_tpweb_resolves_to_client():
    captured: dict = {}
    middleware = _middleware("172.28.0.0/24", captured)
    await middleware(_scope("172.28.0.5", forwarded_for="203.0.113.7"), _receive, _send)
    assert captured["client"] == ("203.0.113.7", 0)


def test_frontend_csp_limits_websockets_to_same_host():
    """CSP connect-src must not allow sockets to arbitrary hosts (audit 2026-12-03 L5)."""
    import re
    from pathlib import Path
    conf = (Path(__file__).resolve().parents[2] / "frontend" / "nginx.conf").read_text()
    connect_src = re.search(r"connect-src ([^;]*);", conf).group(1).split()
    assert connect_src == ["'self'", "wss://$host", "ws://$host"]
