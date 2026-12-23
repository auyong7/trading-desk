import { useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Check, Loader2, Maximize2, Plus, RefreshCw, ShoppingCart } from "lucide-react";
import CandleChart, { Candle, CandleChartHandle, MIN_CANDLES_TO_AUTOFIT } from "../components/CandleChart";
import ModuleGuide from "../components/ModuleGuide";
import AiTradeSetupPanel from "../components/stock/AiTradeSetupPanel";
import EarningsPlaybookPanel from "../components/stock/EarningsPlaybookPanel";
import FundamentalsPanel from "../components/stock/FundamentalsPanel";
import SentimentPanel from "../components/stock/SentimentPanel";
import { Empty, ErrorNote, Section, Spinner, fmt } from "../components/ui";
import { Glossy } from "../components/Glossy";
import { useMediaQuery } from "../hooks/useMediaQuery";
import { useQuotes } from "../hooks/useQuotes";
import { useStockData } from "../hooks/useStockData";
import { AsOfFooter } from "../lib/asOf";
import { useWatchlists } from "../stores/watchlist";
import { useT } from "../i18n";

const CHART_RANGES = ["1M", "6M", "1Y", "YTD"] as const;
type ChartRange = typeof CHART_RANGES[number];

/** Slice daily candles down to the selected range, relative to the last loaded candle. */
function filterByRange(candles: Candle[], range: ChartRange): Candle[] {
  if (candles.length === 0) return candles;

  const last = new Date(candles[candles.length - 1].time);
  const cutoff = new Date(last);
  if (range === "YTD") {
    cutoff.setUTCMonth(0, 1);
  } else {
    cutoff.setUTCDate(cutoff.getUTCDate() - (range === "1M" ? 30 : range === "6M" ? 182 : 365));
  }
  return candles.filter((c) => new Date(c.time) >= cutoff);
}


export default function StockDetail() {
  const dict = useT();
  const t = dict.stockDetailPage;
  const { symbol = "" } = useParams();
  const sym = symbol.toUpperCase();
  const quotes = useQuotes([sym]);
  const {
    candles, candlesAsOf, candlesBackfilling, meta, fundamentals, sentiment,
    refreshStatus, refreshError, refreshOhlcv,
  } = useStockData(sym);
  const [showEma, setShowEma] = useState(true);
  const [showLevels, setShowLevels] = useState(true);
  const narrow = useMediaQuery("(max-width: 639px)");
  // Lazy initializer only — reflects the viewport at mount, doesn't keep
  // overriding a manual range pick if the window is later resized.
  const [chartRange, setChartRange] = useState<ChartRange>(() => (narrow ? "1M" : "1Y"));
  const { lists, active, addSymbol, removeSymbol } = useWatchlists();
  const inWatchlist = (lists[active] ?? []).includes(sym);
  const chartRef = useRef<CandleChartHandle>(null);

  const quote = quotes[sym];
  // Last price and its delta vs the prior session, from the same daily
  // candles driving the chart — `candles` is time-ascending, so the last
  // two entries are today's (or the last completed session's) close and
  // the one before it. Prefer the live mid-price when the quote stream is
  // up (matches EasyMode's StockCard), so this doesn't sit frozen on
  // yesterday's close while the market is open.
  const lastClose = candles && candles.length > 0 ? candles[candles.length - 1].close : null;
  const prevClose = candles && candles.length > 1 ? candles[candles.length - 2].close : null;
  const live = quote?.bid && quote?.ask ? (quote.bid + quote.ask) / 2 : null;
  const price = live ?? lastClose;
  const changePct =
    live !== null && lastClose
      ? ((live - lastClose) / lastClose) * 100
      : lastClose !== null && prevClose
        ? ((lastClose - prevClose) / prevClose) * 100
        : null;
  const rangedCandles = useMemo(
    () => (candles ? filterByRange(candles, chartRange) : candles),
    [candles, chartRange],
  );

  const toggleWatchlist = () => {
    if (inWatchlist) {
      removeSymbol(sym);
    } else {
      addSymbol(sym);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2">
        <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
          <h1 className="text-xl font-bold text-zinc-100">
            {sym}
            {meta?.name && <span className="ml-2 text-sm font-normal text-zinc-400">{meta.name}</span>}
          </h1>
          {price !== null && (
            <div className="flex items-baseline gap-2">
              <span className={`text-lg font-semibold tabular-nums ${
                changePct === null ? "text-zinc-100" : changePct >= 0 ? "text-bull" : "text-bear"}`}>
                ${fmt(price)}
              </span>
              {changePct !== null && (
                <span className={`text-xs tabular-nums ${changePct >= 0 ? "text-bull" : "text-bear"}`}>
                  {changePct >= 0 ? "▲" : "▼"} {Math.abs(changePct).toFixed(2)}%
                  <span className="text-zinc-500">
                    {" "}<span className="sm:hidden">{dict.easyModePage.vsYesterdayShort}</span>
                    <span className="hidden sm:inline">{dict.easyModePage.vsYesterday}</span>
                  </span>
                </span>
              )}
            </div>
          )}
          {live !== null && <span className="text-[10px] text-zinc-500">{dict.easyModePage.live}</span>}
          {quote?.bid && quote?.ask && (
            <span className="text-xs text-zinc-400 tabular-nums">
              <Glossy>{t.bidWord}</Glossy> {fmt(quote.bid)} / <Glossy>{t.askWord}</Glossy> {fmt(quote.ask)} {t.liveSuffix}
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link className="btn-primary" to={`/trade?symbol=${sym}`}>
            <ShoppingCart size={14} aria-hidden="true" />{dict.nav.trade}
          </Link>
          <button className="btn-secondary" onClick={refreshOhlcv} disabled={refreshStatus !== "idle"}>
            {refreshStatus === "busy" ? (
              <><Loader2 size={14} aria-hidden="true" className="animate-spin" />{t.inProgress}</>
            ) : refreshStatus === "done" ? (
              <><Check size={14} aria-hidden="true" />{t.done}</>
            ) : (
              <><RefreshCw size={14} aria-hidden="true" />{dict.overviewPage.refresh}</>
            )}
          </button>
          <button
            className={inWatchlist ? "btn bg-emerald-800 hover:bg-emerald-700 text-white" : "btn-secondary"}
            onClick={toggleWatchlist}
            disabled={!inWatchlist && (candles === null || candles.length === 0)}
            title={!inWatchlist && candles?.length === 0 ? t.noPriceHistoryTitle(sym) : undefined}>
            {inWatchlist ? (
              <><Check size={14} aria-hidden="true" />{t.inWatchlistLabel}</>
            ) : (
              <><Plus size={14} aria-hidden="true" />{t.addToWatchlistLabel}</>
            )}
          </button>
        </div>
      </div>
      {refreshError && <ErrorNote text={refreshError} />}

      <Section title={t.priceTitle}
        right={
          <div className="flex flex-wrap items-center gap-3">
            <button type="button" onClick={() => chartRef.current?.resetZoom()}
                    title={t.resetZoom} aria-label={t.resetZoom}
                    className="text-zinc-400 hover:text-zinc-200">
              <Maximize2 size={13} />
            </button>
            <label className="flex items-center gap-1 text-[11px] text-zinc-400">
              <input type="checkbox" className="accent-emerald-500" checked={showEma}
                     onChange={(e) => setShowEma(e.target.checked)} />
              <Glossy>{t.emaLabel}</Glossy>
            </label>
            <label className="flex items-center gap-1 text-[11px] text-zinc-400">
              <input type="checkbox" className="accent-emerald-500" checked={showLevels}
                     onChange={(e) => setShowLevels(e.target.checked)} />
              <Glossy>{t.levelsLabel}</Glossy>
            </label>
            <div className="flex gap-1">
              {CHART_RANGES.map((r) => (
                <button key={r} type="button" onClick={() => setChartRange(r)}
                        className={r === chartRange ? "btn-primary" : "btn-secondary"}>
                  {t.chartRangeLabels[r]}
                </button>
              ))}
            </div>
          </div>
        }>
        <div className="mt-3">
          {candles === null ? <Spinner /> :
            candles.length === 0 ? <Empty text={t.noOhlcvData(sym)} /> :
            // Too few candles to plot meaningfully AND still backfilling —
            // show a spinner instead of a chart with one bar pinned to the
            // edge (see CandleChart's MIN_CANDLES_TO_AUTOFIT). Once
            // backfilling settles, render whatever's there even if still
            // sparse (e.g. a real recent IPO) rather than spin forever.
            candles.length < MIN_CANDLES_TO_AUTOFIT && candlesBackfilling ? <Spinner /> :
            <CandleChart ref={chartRef} candles={rangedCandles!} showEma={showEma} showLevels={showLevels}
                         supportLabel={dict.easyModePage.floor} resistanceLabel={dict.easyModePage.ceiling}
                         livePrice={live} liveLabel={dict.easyModePage.live} />}
        </div>
        <AsOfFooter iso={candlesAsOf} title={dict.easyModePage.lastDailyCandle} />
      </Section>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <FundamentalsPanel fundamentals={fundamentals} />
        <SentimentPanel key={sym} sentiment={sentiment} />
      </div>

      <AiTradeSetupPanel key={`setup-${sym}`} sym={sym} />

      <EarningsPlaybookPanel key={`playbook-${sym}`} sym={sym} />

      <ModuleGuide id="stock" />
    </div>
  );
}
