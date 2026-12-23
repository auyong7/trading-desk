import { useEffect, useState } from "react";
import { api, errorText, isAbortError } from "../api/client";
import { FundamentalsResponse, OhlcvResponse, SentimentResponse, SymbolMetaResponse } from "../api/types";
import { Candle } from "../components/CandleChart";
import { pollWhileBackfilling } from "../lib/backfill";

/** Loads (and polls while the server backfills) everything StockDetail shows for a symbol
 *  except the on-demand AI sections. */
export function useStockData(sym: string) {
  const [candles, setCandles] = useState<Candle[] | null>(null);
  const [candlesAsOf, setCandlesAsOf] = useState<string | null>(null);
  const [candlesBackfilling, setCandlesBackfilling] = useState(false);
  const [meta, setMeta] = useState<SymbolMetaResponse | null>(null);
  const [fundamentals, setFundamentals] = useState<FundamentalsResponse | null>(null);
  const [sentiment, setSentiment] = useState<SentimentResponse | null>(null);
  const [refreshStatus, setRefreshStatus] = useState<"idle" | "busy" | "done">("idle");
  const [refreshError, setRefreshError] = useState<string | null>(null);


  // Returns whether the server is still filling this in via a background
  // Polygon backfill (see app/api/data/'s `backfilling` flag) — the caller
  // (the initial load effect, or the manual refresh button) decides whether
  // to keep polling.
  const loadCandles = (signal: AbortSignal): Promise<boolean> =>
    api.get<OhlcvResponse>(`/data/ohlcv?symbol=${sym}&timeframe=1d&limit=5000`, signal)
      .then((r) => {
        const withClose = r.candles.filter((c) => c.close !== null);
        // Show whatever we have so far even while `backfilling` is true —
        // a symbol can already have a few rows (e.g. today's EOD candle)
        // while the on-demand backfill is still filling in the rest of the
        // year, and stopping as soon as `filled` is non-empty would strand
        // the chart on that partial snapshot forever.
        setCandles(withClose as Candle[]);
        setCandlesAsOf(withClose.length ? withClose[withClose.length - 1].time : null);
        const backfilling = Boolean(r.backfilling);
        setCandlesBackfilling(backfilling);
        return backfilling;
      })
      .catch((err) => {
        if (isAbortError(err)) return false;  // symbol changed mid-request — a newer effect owns state now
        setCandles([]); setCandlesBackfilling(false); return false;
      });

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- intentional: clears the previous symbol's data immediately so the page doesn't show stale candles/meta/etc. while `sym` changes
    setCandles(null); setCandlesAsOf(null); setCandlesBackfilling(false);
    setMeta(null); setFundamentals(null); setSentiment(null);
    setRefreshError(null);

    // No onGiveUp needed: loadCandles already commits every poll's result,
    // so `candles` reflects the latest known state (even if backfilling
    // never finishes within the poll window) without a separate reset.
    const stopCandlePoll = pollWhileBackfilling(loadCandles);
    const stopMetaPoll = pollWhileBackfilling(
      (signal) => api.get<SymbolMetaResponse>(`/data/meta/${sym}`, signal)
        .then((r) => {
          const stillWaiting = !r.name && Boolean(r.backfilling);
          if (!stillWaiting) setMeta(r);
          return stillWaiting;
        })
        .catch(() => false),
      () => setMeta({
        symbol: sym, name: null, sector: null,
        sic_code: null, exchange: null, updated_at: null,
      }),
    );
    // Mirrors loadCandles/meta: a symbol the scheduled ingest hasn't reached
    // yet kicks off an on-demand SEC EDGAR backfill (see app/api/data/'s
    // `backfilling` flag on GET /data/fundamentals), so keep polling until
    // that settles instead of stranding the tab on an empty card forever.
    const stopFundamentalsPoll = pollWhileBackfilling(
      (signal) => api.get<FundamentalsResponse>(`/data/fundamentals/${sym}?limit=4`, signal)
        .then((r) => {
          setFundamentals(r);
          return Boolean(r.backfilling);
        })
        .catch(() => false),
    );

    // Mirrors loadCandles/meta: the server may kick off an on-demand Polygon
    // news backfill (see app/api/data/'s `backfilling` flag on
    // GET /data/sentiment) when its cached news has gone stale, so keep
    // polling until that settles instead of stranding the tab on the stale
    // snapshot the first response returned.
    const stopSentimentPoll = pollWhileBackfilling(
      (signal) => api.get<SentimentResponse>(`/data/sentiment/${sym}?days=30`, signal)
        .then((r) => {
          setSentiment(r);
          return Boolean(r.backfilling);
        })
        .catch(() => false),
    );

    return () => { stopCandlePoll(); stopMetaPoll(); stopFundamentalsPoll(); stopSentimentPoll(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- intentional: `loadCandles` is a fresh closure every render (over `sym`), so listing it here would re-run this whole poll-setup effect on every render instead of only when `sym` changes
  }, [sym]);

  const refreshOhlcv = async () => {
    if (refreshStatus !== "idle") return;
    setRefreshStatus("busy");
    setRefreshError(null);
    try {
      await api.post("/data/ohlcv/refresh", { symbol: sym, timeframe: "1d" });
      // A manual, one-shot refresh — nothing to cancel it against.
      await loadCandles(new AbortController().signal);
      setRefreshStatus("done");
    } catch (e) {
      setRefreshError(errorText(e));
      setRefreshStatus("idle");
    }
  };

  return {
    candles, candlesAsOf, candlesBackfilling, meta, fundamentals, sentiment,
    refreshStatus, refreshError, refreshOhlcv,
  };
}
