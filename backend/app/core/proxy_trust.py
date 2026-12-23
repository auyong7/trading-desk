"""ASGI middleware that resolves the real client IP from X-Forwarded-For,
but only when the immediate TCP peer is a configured trusted proxy.

Without this, request.client.host behind nginx is the nginx container's
address for every request (nginx never publishes the backend port directly —
see infra/docker-compose.prod.yml), which collapses the login/2FA rate
limiter's per-IP bucketing onto a single shared bucket. Unconditionally
trusting X-Forwarded-For instead would let any caller spoof that bucket, so
trust is scoped to TRUSTED_PROXY_CIDRS (audit 2026-09-25 M-11).

nginx appends via $proxy_add_x_forwarded_for rather than overwriting, so a
client-supplied X-Forwarded-For value survives as earlier, untrusted hops —
walk the header from the right and stop at the first hop that isn't itself
a trusted proxy, same algorithm as uvicorn's own ProxyHeadersMiddleware,
generalized from exact-host matching to CIDR membership.
"""
import ipaddress

from app.core.config import settings


def _parse_networks(cidrs: str) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    return [ipaddress.ip_network(cidr.strip(), strict=False)
            for cidr in cidrs.split(",") if cidr.strip()]


class TrustedProxyMiddleware:
    """Rewrites scope['client'] to the real client IP when the connecting
    peer is inside TRUSTED_PROXY_CIDRS. A no-op (as before) when unset."""

    def __init__(self, app, trusted_cidrs: str | None = None):
        self.app = app
        self.trusted_networks = _parse_networks(
            settings.TRUSTED_PROXY_CIDRS if trusted_cidrs is None else trusted_cidrs
        )

    def _is_trusted(self, host: str) -> bool:
        try:
            addr = ipaddress.ip_address(host)
        except ValueError:
            return False
        return any(addr in network for network in self.trusted_networks)

    def _resolve_client_host(self, peer_host: str | None, forwarded_for: bytes | None) -> str | None:
        if peer_host is None or not self._is_trusted(peer_host) or not forwarded_for:
            return None
        hosts = [h.strip() for h in forwarded_for.decode("latin1").split(",") if h.strip()]
        for host in reversed(hosts):
            if not self._is_trusted(host):
                return host
        return None  # every hop was itself a trusted proxy — nothing left to report

    async def __call__(self, scope, receive, send):
        if self.trusted_networks and scope["type"] in ("http", "websocket"):
            client = scope.get("client")
            peer_host = client[0] if client else None
            headers = dict(scope["headers"])
            resolved = self._resolve_client_host(peer_host, headers.get(b"x-forwarded-for"))
            if resolved:
                scope["client"] = (resolved, 0)
        await self.app(scope, receive, send)
