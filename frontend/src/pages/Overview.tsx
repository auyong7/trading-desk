import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ChevronDown, ChevronUp, Loader2, RefreshCw } from "lucide-react";
import { api, errorText } from "../api/client";
import { DailyBrief, MacroResponse, OhlcvResponse, Position, SectorRotationResponse } from "../api/types";
import { Markdown } from "../components/Markdown";
import { AllocationDonut, EquityChart, SectorBars } from "../components/charts";
import ModuleGuide from "../components/ModuleGuide";
import RiskWidget from "../components/RiskWidget";
import SocialBuzzHeatmap from "../components/SocialBuzzHeatmap";
import { Empty, ErrorNote, Section, Spinner, StatCard } from "../components/ui";
import { AsOfFooter, EQUITY_SNAPSHOT_FRESH_MS, effectiveAsOf, formatAsOf, formatMarketDateTime } from "../lib/asOf";
import { newerAi } from "../lib/aiGeneration";
import { useDataFreshness } from "../stores/dataFreshness";
import { useWatchlists } from "../stores/watchlist";
import { Quote, useQuotes } from "../hooks/useQuotes";
import { useT, Dict } from "../i18n";

interface HistoryPoint { time: string; equity: number | null; spy_close: number | null }

const INDEX_SYMBOLS = ["QQQ", "SPY", "VOO"];
const YIELDS = ["DGS2", "DGS10", "DGS30"];
const SECTOR_ETFS = ["XLK", "XLF", "XLE", "XLV", "XLI", "XLP", "XLY", "XLU", "XLB", "XLRE", "XLC"];

interface IndexStat {
  symbol: string; label: string; close: number | null;
  change1dClose: number | null; change20d: number | null; asOf: string | null;
}

async function fetchIndexStat(symbol: string, label: string): Promise<IndexStat> {
  try {
    const data = await api.get<OhlcvResponse>(
      `/data/ohlcv?symbol=${encodeURIComponent(symbol)}&timeframe=1d&limit=5000`);
    const withClose = data.candles.filter((c) => c.close !== null);
    if (!withClose.length) return { symbol, label, close: null, change1dClose: null, change20d: null, asOf: null };
    const closes = withClose.map((c) => c.close);
    const last = closes[closes.length - 1];
    const prevClose = closes.length > 1 ? closes[closes.length - 2] : null;
    const prior = closes.length > 20 ? closes[closes.length - 21] : null;
    return {
      symbol, label, close: last,
      change1dClose: prevClose ? (last / prevClose - 1) * 100 : null,
      change20d: prior ? (last / prior - 1) * 100 : null,
      asOf: withClose[withClose.length - 1].time,
    };
  } catch {
    return { symbol, label, close: null, change1dClose: null, change20d: null, asOf: null };
  }
}

/** Oldest asOf among a set of stats, so a section-level label reflects the
 * least-fresh symbol rather than overstating freshness. */
function oldestAsOf(stats: IndexStat[]): string | null {
  return stats.reduce<string | null>((min, s) => (s.asOf && (!min || s.asOf < min) ? s.asOf : min), null);
}

/** Same idea as oldestAsOf, but per-symbol aware of whichever timestamp
 * liveCardProps actually used for that card (the live quote's own
 * timestamp when one is flowing, else the daily close's ingest time) —
 * so a section footer under live-quote cards doesn't fall back to the
 * stale close date while every card above it reads live. */
function oldestLiveAsOf(stats: IndexStat[], quotes: Record<string, Quote>): string | null {
  return stats.reduce<string | null>((min, s) => {
    const iso = midPrice(quotes[s.symbol]) !== null ? quotes[s.symbol]?.timestamp ?? null : s.asOf;
    return iso && (!min || iso < min) ? iso : min;
  }, null);
}

function midPrice(q: Quote | undefined): number | null {
  if (!q) return null;
  if (q.bid != null && q.ask != null) return (q.bid + q.ask) / 2;
  return q.bid ?? q.ask ?? null;
}

/** Live 1d change (today's live quote vs. yesterday's close) as the
 * headline delta, with the pre-computed 20d trend folded into the
 * sub-line so both are visible without a second colored delta slot.
 * Falls back to the last close-to-close change when no live quote is
 * flowing (markets closed, feed down), so the delta doesn't just vanish. */
function liveCardProps(stat: IndexStat, quote: Quote | undefined, t: Dict["overviewPage"]) {
  const live = midPrice(quote);
  const value = live ?? stat.close;
  const change1d = live !== null && stat.close ? (live / stat.close - 1) * 100 : stat.change1dClose;
  const sub = stat.close === null
    ? t.noData
    : stat.change20d === null
      ? undefined
      : `${stat.change20d >= 0 ? "▲" : "▼"} ${stat.change20d >= 0 ? "+" : ""}${stat.change20d.toFixed(2)}% · ${t.deltaLabel20d}`;
  const asOf = stat.close === null ? undefined
    : live !== null ? formatAsOf(quote?.timestamp) ?? undefined
    : formatAsOf(stat.asOf) ?? undefined;
  const tone: "bull" | "bear" | "neutral" =
    change1d !== null ? (change1d >= 0 ? "bull" : "bear")
    : stat.change20d !== null ? (stat.change20d >= 0 ? "bull" : "bear")
    : "neutral";
  return { value, change1d, sub, asOf, tone };
}

export default function Overview() {
  const dict = useT();
  const t = dict.overviewPage;
  const navigate = useNavigate();
  const { lists, active, loaded: watchlistsLoaded } = useWatchlists();
  const watchlistSymbols = lists[active] ?? [];
  const watchlistKey = watchlistSymbols.slice().sort().join(",");
  const quoteSymbols = Array.from(new Set([...INDEX_SYMBOLS, ...watchlistSymbols]));
  const quotes = useQuotes(quoteSymbols);
  const [indices, setIndices] = useState<IndexStat[] | null>(null);
  const [vix, setVix] = useState<number | null | undefined>(undefined);
  const [vixAsOf, setVixAsOf] = useState<string | null>(null);
  const [yields, setYields] = useState<Record<string, number | null>>({});
  const [yieldsAsOf, setYieldsAsOf] = useState<Record<string, string | null>>({});
  const [watchlistStats, setWatchlistStats] = useState<IndexStat[] | null>(null);
  const [sectors, setSectors] = useState<IndexStat[] | null>(null);
  const [history, setHistory] = useState<HistoryPoint[] | null>(null);
  const [positions, setPositions] = useState<Position[] | null>(null);
  const [positionsAsOf, setPositionsAsOf] = useState<string | null>(null);
  const socialBuzzAsOf = useDataFreshness((s) => s.timestamps.socialBuzz ?? null);
  const [brief, setBrief] = useState<DailyBrief | null>(null);
  const [briefError, setBriefError] = useState<string | null>(null);
  const [briefBusy, setBriefBusy] = useState(false);
  const [briefOpen, setBriefOpen] = useState(false);
  const [sectorRotation, setSectorRotation] = useState<SectorRotationResponse | null>(null);
  const [sectorRotationError, setSectorRotationError] = useState<string | null>(null);
  const [sectorRotationBusy, setSectorRotationBusy] = useState(false);
  const [sectorRotationOpen, setSectorRotationOpen] = useState(false);

  useEffect(() => {
    const load = () => {
      Promise.all(INDEX_SYMBOLS.map((s) => fetchIndexStat(s, s))).then(setIndices);
      Promise.all(SECTOR_ETFS.map((s) => fetchIndexStat(s, s))).then((stats) =>
        setSectors(stats.filter((s) => s.close !== null)));
      for (const series of ["VIXCLS", ...YIELDS]) {
        api.get<MacroResponse>(`/data/macro?series=${series}`)
          .then((m) => {
            const latest = m.observations.filter((o) => o.value !== null).pop();
            if (series === "VIXCLS") {
              setVix(latest?.value ?? null);
              setVixAsOf(latest?.date ?? null);
            } else {
              setYields((prev) => ({ ...prev, [series]: latest?.value ?? null }));
              setYieldsAsOf((prev) => ({ ...prev, [series]: latest?.date ?? null }));
            }
          })
          .catch(() => undefined);
      }
      api.get<{ points: HistoryPoint[] }>("/risk/history?days=90")
        .then((r) => setHistory(r.points)).catch(() => undefined);
      // Live broker query, no inherent "data date" of its own — the
      // freshness that matters here is simply when this response landed.
      api.get<{ positions: Position[] }>("/execution/positions")
        .then((r) => { setPositions(r.positions); setPositionsAsOf(new Date().toISOString()); })
        .catch(() => undefined);
      // Passive load on mount: stay quiet on failure (falls through to the
      // "no brief yet" empty state) — the AI-disabled detail is only useful
      // once the user asks for a brief via the refresh button below.
      api.get<DailyBrief>("/ai/daily-brief")
        .then((r) => setBrief((prev) => newerAi(prev, r))).catch(() => undefined);
      api.get<SectorRotationResponse>("/ai/sector-rotation")
        .then((r) => setSectorRotation((prev) => newerAi(prev, r))).catch(() => undefined);
    };
    load();
    // Underlying data (OHLCV, macro, positions) is only ever refreshed
    // backend-side on an hourly-or-slower cadence, so re-fetching more
    // often than this would just repeat the same numbers — but the page
    // does need to repoll on its own since nothing else here triggers a
    // re-render while the tab sits open.
    const id = setInterval(load, 60 * 60 * 1000);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- intentional early exit: no watchlist means nothing to fetch, so clear stats straight away
    if (!watchlistKey) { setWatchlistStats([]); return; }
    const load = () =>
      Promise.all(watchlistKey.split(",").map((s) => fetchIndexStat(s, s))).then(setWatchlistStats);
    load();
    const id = setInterval(load, 60 * 60 * 1000);
    return () => clearInterval(id);
  }, [watchlistKey]);

  const refreshBrief = async () => {
    setBriefBusy(true);
    setBriefError(null);
    try {
      setBrief(await api.get<DailyBrief>("/ai/daily-brief?refresh=true"));
      setBriefOpen(true);
    } catch (e) {
      setBriefError(errorText(e));
    } finally {
      setBriefBusy(false);
    }
  };

  const refreshSectorRotation = async () => {
    setSectorRotationBusy(true);
    setSectorRotationError(null);
    try {
      setSectorRotation(await api.get<SectorRotationResponse>("/ai/sector-rotation?refresh=true"));
      setSectorRotationOpen(true);
    } catch (e) {
      setSectorRotationError(errorText(e));
    } finally {
      setSectorRotationBusy(false);
    }
  };

  const equityHistory = (history ?? []).filter((h) => h.equity !== null);
  const equityPoints = equityHistory
    .map((h) => ({ date: formatMarketDateTime(h.time), value: h.equity! }));
  const slices = (positions ?? [])
    .filter((p) => (p.market_value ?? 0) > 0)
    .map((p) => ({ name: p.symbol, value: p.market_value ?? 0 }));
  const sectorBars = (sectors ?? [])
    .filter((s) => s.change20d !== null)
    .map((s) => ({ symbol: s.symbol, change: +s.change20d!.toFixed(2), name: t.sectorNames[s.symbol] }))
    .sort((a, b) => b.change - a.change);

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-12 gap-3 xl:grid-cols-[repeat(auto-fit,minmax(140px,1fr))]">
        {indices === null
          ? INDEX_SYMBOLS.map((sym) => (
              <div key={sym} className="col-span-12 sm:col-span-4 xl:col-span-1">
                <StatCard label={`${t.indexLabels[sym]} (${sym})`} loading />
              </div>
            ))
          : indices.map((idx) => {
              const { value, change1d, sub, asOf, tone } = liveCardProps(idx, quotes[idx.symbol], t);
              return (
                <div key={idx.symbol} className="col-span-12 sm:col-span-4 xl:col-span-1">
                  <StatCard
                    label={`${t.indexLabels[idx.symbol]} (${idx.symbol})`}
                    value={value === null ? "—" : value.toFixed(2)}
                    delta={change1d}
                    deltaLabel={t.deltaLabel1d}
                    sub={sub}
                    asOf={asOf}
                    tone={tone}
                    wide
                    onClick={() => navigate(`/stocks/${idx.symbol}`)} />
                </div>
              );
            })}
        <div className="col-span-6 sm:col-span-3 xl:col-span-1">
          <StatCard label={t.vixLabel}
                    loading={vix === undefined}
                    value={vix === null ? "—" : vix?.toFixed(2)}
                    asOf={formatAsOf(vixAsOf) ?? undefined}
                    tone={vix != null && vix > 25 ? "bear" : "neutral"} />
        </div>
        {YIELDS.map((s) => (
          <div key={s} className="col-span-6 sm:col-span-3 xl:col-span-1">
            <StatCard label={t.yieldSuffix(s.replace("DGS", ""))}
                      loading={yields[s] === undefined}
                      value={yields[s] == null ? "—" : `${yields[s]!.toFixed(2)}%`}
                      asOf={formatAsOf(yieldsAsOf[s]) ?? undefined} />
          </div>
        ))}
      </div>

      <RiskWidget />

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <Section title={t.portfolioEquityTitle}>
            {history === null ? (
              <Spinner />
            ) : equityPoints.length < 2 ? (
              <Empty text={dict.portfolioPage.historyAccumulates} />
            ) : (
              <EquityChart points={equityPoints} />
            )}
            <AsOfFooter iso={effectiveAsOf(equityHistory.at(-1)?.time, EQUITY_SNAPSHOT_FRESH_MS)}
              title={dict.portfolioPage.lastRecordedSnapshotFooter} />
          </Section>
        </div>
        <Section title={dict.portfolioPage.allocationTitle}>
          {positions === null ? (
            <Spinner />
          ) : slices.length === 0 ? (
            <Empty text={t.noOpenPositionsToAllocate} />
          ) : (
            <AllocationDonut slices={slices} />
          )}
          <AsOfFooter iso={positionsAsOf}
            title={dict.automationPage.liveBrokerQueryFooter} />
        </Section>
      </div>

      <Section title={watchlistsLoaded
        ? dict.watchlistPage.watchlistTitle(active === "Default" ? dict.watchlistPage.defaultListName : active)
        : t.watchlistTitlePlain}>
        {!watchlistsLoaded ? (
          <Spinner />
        ) : watchlistSymbols.length === 0 ? (
          <Empty text={t.noSymbolsInWatchlist} />
        ) : watchlistStats === null ? (
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-[repeat(auto-fit,minmax(140px,1fr))]">
            {watchlistSymbols.map((sym) => <StatCard key={sym} label={sym} loading />)}
          </div>
        ) : (
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-[repeat(auto-fit,minmax(140px,1fr))]">
            {watchlistSymbols.map((sym) => {
              const s = watchlistStats.find((x) => x.symbol === sym);
              if (!s) return null;
              const { value, change1d, sub, asOf, tone } = liveCardProps(s, quotes[s.symbol], t);
              return (
                <StatCard key={s.symbol}
                  label={s.symbol}
                  value={value === null ? "—" : value.toFixed(2)}
                  delta={change1d}
                  deltaLabel={t.deltaLabel1d}
                  sub={sub}
                  asOf={asOf}
                  tone={tone}
                  onClick={() => navigate(`/stocks/${s.symbol}`)} />
              );
            })}
          </div>
        )}
        <AsOfFooter iso={oldestLiveAsOf(watchlistStats ?? [], quotes)} />
      </Section>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Section title={t.redditHotPicksTitle} className="self-start">
          <div className="h-[500px]">
            <SocialBuzzHeatmap />
          </div>
          <AsOfFooter iso={socialBuzzAsOf} />
        </Section>

        <Section title={t.sectorEtfsTitle}>
          {sectors === null ? (
            <Spinner />
          ) : sectorBars.length === 0 ? (
            <Empty text={t.noSectorData} />
          ) : (
            <SectorBars data={sectorBars} height={Math.max(160, sectorBars.length * 34)}
                        onSelect={(symbol) => navigate(`/stocks/${symbol}`)}
                        changeLabel={t.sectorChangeTooltipLabel} />
          )}
          <AsOfFooter iso={oldestAsOf(sectors ?? [])} />
        </Section>
      </div>

      <Section title={t.aiDailyBriefTitle}
        right={
          <div className="flex items-center gap-2">
            {/* Below sm: kept out of `right` (hidden here, shown instead as
                its own row in the children below) so `right` stays just the
                compact Refresh button and Section keeps it pinned top-right
                on the same line as the title, instead of dropping both
                buttons to a stacked row together. At sm+ this rejoins
                Refresh here, same as before. */}
            <button className="btn-secondary hidden sm:inline-flex" onClick={() => setBriefOpen(!briefOpen)}>
              {briefOpen ? <ChevronUp size={14} aria-hidden="true" /> : <ChevronDown size={14} aria-hidden="true" />}
              {briefOpen ? t.collapse : t.expand}
            </button>
            <button className="btn-primary" onClick={refreshBrief} disabled={briefBusy || !!brief?.generated_today}>
              {briefBusy
                ? <Loader2 size={14} aria-hidden="true" className="animate-spin" />
                : <RefreshCw size={14} aria-hidden="true" />}
              {briefBusy ? t.generating : brief?.generated_today ? t.generatedToday : t.generate}
            </button>
          </div>
        }>
        <div className="mb-2 flex justify-end sm:hidden">
          <button className="btn-secondary" onClick={() => setBriefOpen(!briefOpen)}>
            {briefOpen ? <ChevronUp size={14} aria-hidden="true" /> : <ChevronDown size={14} aria-hidden="true" />}
            {briefOpen ? t.collapse : t.expand}
          </button>
        </div>
        {briefError && <ErrorNote text={briefError} />}
        {brief?.brief ? (
          <Markdown className={
            briefOpen ? "" : "max-h-40 overflow-hidden [mask-image:linear-gradient(to_bottom,black_60%,transparent)]"
          }>
            {brief.brief}
          </Markdown>
        ) : !briefError && (
          <Empty text={t.noDailyBrief} />
        )}
        <AsOfFooter iso={brief?.generated_at} />
      </Section>

      <Section title={t.aiSectorRotationTitle}
        right={
          <div className="flex items-center gap-2">
            <button className="btn-secondary hidden sm:inline-flex" onClick={() => setSectorRotationOpen(!sectorRotationOpen)}>
              {sectorRotationOpen ? <ChevronUp size={14} aria-hidden="true" /> : <ChevronDown size={14} aria-hidden="true" />}
              {sectorRotationOpen ? t.collapse : t.expand}
            </button>
            <button className="btn-primary" onClick={refreshSectorRotation} disabled={sectorRotationBusy || !!sectorRotation?.generated_today}>
              {sectorRotationBusy
                ? <Loader2 size={14} aria-hidden="true" className="animate-spin" />
                : <RefreshCw size={14} aria-hidden="true" />}
              {sectorRotationBusy ? t.generating : sectorRotation?.generated_today ? t.generatedToday : t.generate}
            </button>
          </div>
        }>
        <div className="mb-2 flex justify-end sm:hidden">
          <button className="btn-secondary" onClick={() => setSectorRotationOpen(!sectorRotationOpen)}>
            {sectorRotationOpen ? <ChevronUp size={14} aria-hidden="true" /> : <ChevronDown size={14} aria-hidden="true" />}
            {sectorRotationOpen ? t.collapse : t.expand}
          </button>
        </div>
        {sectorRotationError && <ErrorNote text={sectorRotationError} />}
        {sectorRotation?.report ? (
          <Markdown className={
            sectorRotationOpen ? "" : "max-h-40 overflow-hidden [mask-image:linear-gradient(to_bottom,black_60%,transparent)]"
          }>
            {sectorRotation.report}
          </Markdown>
        ) : !sectorRotationError && (
          <Empty text={t.noSectorRotation} />
        )}
        <AsOfFooter iso={sectorRotation?.generated_at} />
      </Section>

      <ModuleGuide id="overview" />
    </div>
  );
}
