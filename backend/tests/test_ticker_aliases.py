"""Mocked unit tests for ingest/ticker_aliases.py's CIK-based rename
resolution. This path only runs after a Polygon fetch has already come back
empty (see polygon_rest.backfill_symbol / news_sentiment.ingest_news_sentiment)
and resolve_renamed_ticker() is documented to "never raise" — so a bug here
degrades silently to "symbol stays uncovered forever" with no error anywhere,
which is exactly what makes it worth pinning down with tests."""
import httpx
import pytest

from ingest.ticker_aliases import (
    _PROBE_YEARS_AGO,
    _fetch_rename_history,
    _find_cik,
    _find_current_ticker,
    resolve_renamed_ticker,
)


def _response(status_code, json=None):
    """raise_for_status() requires a request to be attached even on a 200,
    on the httpx version this repo pins."""
    return httpx.Response(
        status_code, json=json,
        request=httpx.Request("GET", "https://api.polygon.io/v3/reference/tickers"),
    )


def _mock_client(mocker, responses):
    """responses: a single httpx.Response reused for every call, or a list
    consumed in order."""
    mock_client = mocker.AsyncMock()
    mock_client.get = mocker.AsyncMock(
        side_effect=responses if isinstance(responses, list) else None,
        return_value=responses if not isinstance(responses, list) else None,
    )
    mock_client.__aenter__ = mocker.AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = mocker.AsyncMock(return_value=False)
    mocker.patch("ingest.ticker_aliases.httpx.AsyncClient", return_value=mock_client)
    return mock_client


# --- _find_cik -----------------------------------------------------------

@pytest.mark.asyncio
async def test_find_cik_returns_cik_from_first_successful_probe(mocker):
    """Stops probing as soon as a past date resolves the old ticker — no
    reason to burn the remaining probe budget once the CIK is known."""
    mocker.patch("ingest.ticker_aliases.acquire_polygon_key", mocker.AsyncMock(return_value="key1"))
    mock_client = _mock_client(mocker, [
        httpx.Response(404),
        _response(200, json={"results": {"cik": "0001095073"}}),
    ])

    assert await _find_cik("RE") == "0001095073"
    assert mock_client.get.call_count == 2


@pytest.mark.asyncio
async def test_find_cik_returns_none_when_every_probe_404s(mocker):
    """A ticker that's simply never been covered by Polygon (not renamed,
    just unknown) must resolve to None after exhausting every probe date,
    not raise."""
    mocker.patch("ingest.ticker_aliases.acquire_polygon_key", mocker.AsyncMock(return_value="key1"))
    mock_client = _mock_client(mocker, httpx.Response(404))

    assert await _find_cik("ZZZZ") is None
    assert mock_client.get.call_count == len(_PROBE_YEARS_AGO)


# --- _find_current_ticker --------------------------------------------------

@pytest.mark.asyncio
async def test_find_current_ticker_returns_active_ticker_for_cik(mocker):
    mocker.patch("ingest.ticker_aliases.acquire_polygon_key", mocker.AsyncMock(return_value="key1"))
    _mock_client(mocker, _response(200, json={"results": [{"ticker": "EG"}]}))

    assert await _find_current_ticker("0001095073") == "EG"


@pytest.mark.asyncio
async def test_find_current_ticker_returns_none_when_cik_has_no_active_ticker(mocker):
    mocker.patch("ingest.ticker_aliases.acquire_polygon_key", mocker.AsyncMock(return_value="key1"))
    _mock_client(mocker, _response(200, json={"results": []}))

    assert await _find_current_ticker("0000000000") is None


# --- _fetch_rename_history --------------------------------------------------

@pytest.mark.asyncio
async def test_fetch_rename_history_pairs_old_names_with_their_supersede_date(mocker):
    """Polygon lists ticker_change events newest-first, each naming the
    ticker that took effect on that date. The function must sort oldest-first
    and pair every prior name with the date the *next* entry replaced it
    (not the date the prior name itself started) — get this backwards and
    every cached alias effective date is silently wrong."""
    mocker.patch("ingest.ticker_aliases.acquire_polygon_key", mocker.AsyncMock(return_value="key1"))
    payload = {
        "results": {
            "events": [
                {"type": "ticker_change", "date": "2023-08-02", "ticker_change": {"ticker": "EG"}},
                {"type": "ticker_change", "date": "2010-01-01", "ticker_change": {"ticker": "RE"}},
            ]
        }
    }
    _mock_client(mocker, _response(200, json=payload))

    assert await _fetch_rename_history("EG") == [("RE", "2023-08-02")]


@pytest.mark.asyncio
async def test_fetch_rename_history_pairs_multi_hop_chain(mocker):
    """A -> B -> C: with three names in the chain, each older name must be
    paired with the date it was *individually* superseded, not every entry
    collapsing onto the final (most recent) date — a single-pair test can't
    distinguish a correct pairing from one that just reuses the last date
    for everything."""
    mocker.patch("ingest.ticker_aliases.acquire_polygon_key", mocker.AsyncMock(return_value="key1"))
    payload = {
        "results": {
            "events": [
                {"type": "ticker_change", "date": "2022-01-01", "ticker_change": {"ticker": "C"}},
                {"type": "ticker_change", "date": "2015-01-01", "ticker_change": {"ticker": "B"}},
                {"type": "ticker_change", "date": "2000-01-01", "ticker_change": {"ticker": "A"}},
            ]
        }
    }
    _mock_client(mocker, _response(200, json=payload))

    assert await _fetch_rename_history("C") == [("A", "2015-01-01"), ("B", "2022-01-01")]


@pytest.mark.asyncio
async def test_fetch_rename_history_returns_empty_when_never_renamed(mocker):
    mocker.patch("ingest.ticker_aliases.acquire_polygon_key", mocker.AsyncMock(return_value="key1"))
    _mock_client(mocker, httpx.Response(404))

    assert await _fetch_rename_history("AAPL") == []


# --- resolve_renamed_ticker orchestration -----------------------------------

@pytest.mark.asyncio
async def test_resolve_renamed_ticker_returns_cached_alias_without_any_network_call(mocker):
    mocker.patch("ingest.ticker_aliases._lookup_cached_alias", mocker.AsyncMock(return_value="EG"))
    find_cik = mocker.patch("ingest.ticker_aliases._find_cik")
    session = mocker.AsyncMock()

    assert await resolve_renamed_ticker("RE", session) == "EG"
    find_cik.assert_not_called()


@pytest.mark.asyncio
async def test_resolve_renamed_ticker_follows_multi_hop_cache_chain(mocker):
    """A symbol can have been renamed more than once (A->B->C); the cache
    lookup must keep following old_symbol->new_symbol links to the end of
    the chain, not stop at the first hop."""
    lookup = mocker.patch(
        "ingest.ticker_aliases._lookup_cached_alias",
        mocker.AsyncMock(side_effect=["B", "C", None]),
    )
    session = mocker.AsyncMock()

    assert await resolve_renamed_ticker("A", session) == "C"
    assert lookup.call_args_list == [
        mocker.call("A", session), mocker.call("B", session), mocker.call("C", session),
    ]


@pytest.mark.asyncio
async def test_resolve_renamed_ticker_stops_after_max_hops_on_cyclic_chain(mocker):
    """Guards against a corrupt/cyclic alias chain in the table — must not
    loop forever following the cache."""
    lookup = mocker.patch(
        "ingest.ticker_aliases._lookup_cached_alias",
        mocker.AsyncMock(side_effect=["B", "A", "B", "A", "B"]),
    )
    session = mocker.AsyncMock()

    assert await resolve_renamed_ticker("A", session) == "B"
    assert lookup.call_count == 5  # _MAX_ALIAS_HOPS


@pytest.mark.asyncio
async def test_resolve_renamed_ticker_full_discovery_persists_and_returns_new_ticker(mocker):
    """The RE -> EG scenario from the module docstring: nothing cached yet,
    so it must probe for the CIK, resolve the live ticker, and cache the
    full rename history so future lookups (and repeats of this one) never
    re-probe."""
    mocker.patch("ingest.ticker_aliases._lookup_cached_alias", mocker.AsyncMock(return_value=None))
    mocker.patch("ingest.ticker_aliases._find_cik", mocker.AsyncMock(return_value="0001095073"))
    mocker.patch("ingest.ticker_aliases._find_current_ticker", mocker.AsyncMock(return_value="EG"))
    mocker.patch(
        "ingest.ticker_aliases._fetch_rename_history",
        mocker.AsyncMock(return_value=[("RE", "2023-08-02")]),
    )
    persist = mocker.patch("ingest.ticker_aliases._persist_aliases", mocker.AsyncMock())
    session = mocker.AsyncMock()

    assert await resolve_renamed_ticker("RE", session) == "EG"
    persist.assert_awaited_once_with([("RE", "2023-08-02")], "EG", session)


@pytest.mark.asyncio
async def test_resolve_renamed_ticker_returns_none_when_cik_lookup_fails(mocker):
    """A ticker that's genuinely uncovered (not renamed) 404s at every probe
    date — must return None without ever attempting the current-ticker
    lookup."""
    mocker.patch("ingest.ticker_aliases._lookup_cached_alias", mocker.AsyncMock(return_value=None))
    mocker.patch("ingest.ticker_aliases._find_cik", mocker.AsyncMock(return_value=None))
    find_current = mocker.patch("ingest.ticker_aliases._find_current_ticker")
    session = mocker.AsyncMock()

    assert await resolve_renamed_ticker("ZZZZ", session) is None
    find_current.assert_not_called()


@pytest.mark.asyncio
async def test_resolve_renamed_ticker_returns_none_when_current_ticker_unchanged(mocker):
    """CIK resolves but its active ticker is the same symbol we started
    with — there's no rename to report, and nothing should be persisted."""
    mocker.patch("ingest.ticker_aliases._lookup_cached_alias", mocker.AsyncMock(return_value=None))
    mocker.patch("ingest.ticker_aliases._find_cik", mocker.AsyncMock(return_value="cik123"))
    mocker.patch("ingest.ticker_aliases._find_current_ticker", mocker.AsyncMock(return_value="AAPL"))
    persist = mocker.patch("ingest.ticker_aliases._persist_aliases", mocker.AsyncMock())
    session = mocker.AsyncMock()

    assert await resolve_renamed_ticker("AAPL", session) is None
    persist.assert_not_called()


@pytest.mark.asyncio
async def test_resolve_renamed_ticker_swallows_network_errors_and_returns_none(mocker):
    """resolve_renamed_ticker is documented as "never raises" — a Polygon
    timeout partway through discovery must degrade to None so the caller
    (an on-demand backfill) keeps treating the symbol as uncovered instead
    of crashing."""
    mocker.patch("ingest.ticker_aliases._lookup_cached_alias", mocker.AsyncMock(return_value=None))
    mocker.patch(
        "ingest.ticker_aliases._find_cik",
        mocker.AsyncMock(side_effect=httpx.ReadTimeout("timed out")),
    )
    session = mocker.AsyncMock()

    assert await resolve_renamed_ticker("RE", session) is None
