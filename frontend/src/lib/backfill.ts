const POLL_INTERVAL_MS = 3000;
// ~2 minutes of polling. Sized against the worst case, not the typical one:
// _acquire_polygon_slot (ingest/polygon_rest.py) waits up to 70s for a slot
// on the shared 5-calls/minute budget before it even makes the request, and
// that budget is often kept saturated by scheduled ingestion (confirmed
// live: a single on-demand backfill took ~60s end to end).
const MAX_POLL_ATTEMPTS = 40;

/**
 * Repeatedly calls `fetchOnce` while it reports data is still being filled
 * in by an on-demand background backfill (the `backfilling` flag on
 * GET /data/ohlcv and GET /data/meta responses — see app/api/data.py),
 * so a page updates on its own once Polygon's fetch lands instead of
 * needing a manual refresh.
 *
 * `fetchOnce` is responsible for applying its own state update and returns
 * whether to keep waiting (true = still backfilling, no usable data yet).
 * It receives an AbortSignal to pass to api.get/post — abort it (via the
 * signal firing) and skip the state update rather than committing a
 * response for a symbol the caller has already moved on from; without this
 * a slow request that outlives a symbol switch can still land and overwrite
 * newer state with stale data even though polling itself has stopped.
 * `onGiveUp` fires once, only if MAX_POLL_ATTEMPTS is exhausted without
 * `fetchOnce` ever reporting settled — callers use it to fall back to a
 * terminal "no data" state instead of polling forever.
 *
 * Returns a cleanup function; call it from a React effect's cleanup
 * (unmount / symbol change) to cancel any pending poll and abort whatever
 * request is currently in flight.
 */
export function pollWhileBackfilling(
  fetchOnce: (signal: AbortSignal) => Promise<boolean>,
  onGiveUp?: () => void,
): () => void {
  let cancelled = false;
  let attempts = 0;
  const controller = new AbortController();

  const tick = async () => {
    if (cancelled) return;
    const stillWaiting = await fetchOnce(controller.signal);
    if (cancelled || !stillWaiting) return;
    attempts += 1;
    if (attempts < MAX_POLL_ATTEMPTS) {
      setTimeout(tick, POLL_INTERVAL_MS);
    } else {
      onGiveUp?.();
    }
  };
  tick();

  return () => { cancelled = true; controller.abort(); };
}
