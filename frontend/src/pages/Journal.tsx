import { Fragment, useCallback, useEffect, useState } from "react";
import { ChevronUp, Download, FileText, Loader2, RefreshCw, Sparkles } from "lucide-react";
import { api, errorText } from "../api/client";
import { useAuth } from "../stores/auth";
import ModuleGuide from "../components/ModuleGuide";
import { Markdown } from "../components/Markdown";
import { Empty, ErrorNote, Pnl, Section, Spinner, StatCard, fmt, humanize } from "../components/ui";
import { Glossy } from "../components/Glossy";
import { SortHeader } from "../components/SortHeader";
import { useSort } from "../hooks/useSort";
import { formatMarketDate } from "../lib/asOf";
import { edgeFindingText, journalBucketLabel, type EdgeFinding } from "../lib/journalLabels";
import { useT } from "../i18n";

interface TradeRow {
  id: number;
  symbol: string;
  strategy: string | null;
  exit_reason: string | null;
  quantity: number;
  entry_date: string;
  entry_price: number;
  exit_date: string;
  exit_price: number;
  realized_pnl: number;
  pnl_pct: number;
  holding_days: number;
  entry_score: number | null;
  market_regime: string | null;
  cap_tier: string | null;
  paper: boolean;
  post_mortem: string | null;
}

interface Stats {
  num_trades: number;
  total_pnl: number;
  win_rate_pct: number;
  avg_win: number;
  avg_loss: number;
  profit_factor: number;
  expectancy: number;
  avg_holding_days: number;
}

interface SliceRow extends Stats { bucket: string }

interface WashViolation {
  symbol: string;
  exit_date: string;
  disallowed_loss: number;
  repurchase_dates: string[];
  repurchase_symbols: string[];
}

interface StrikeRate { ai_setups: Stats; baseline: Stats }

const DIMENSIONS = ["strategy", "exit_reason", "symbol", "cap_tier", "market_regime",
  "holding_bucket", "entry_session", "day_of_week", "sector"];

export default function Journal() {
  const dict = useT();
  const t = dict.journalPage;
  const [trades, setTrades] = useState<TradeRow[] | null>(null);
  const [stats, setStats] = useState<Stats | null>(null);
  const [dimension, setDimension] = useState("strategy");
  const [slices, setSlices] = useState<SliceRow[] | null>(null);
  const [edge, setEdge] = useState<{ findings: EdgeFinding[]; note: string | null } | null>(null);
  const [wash, setWash] = useState<WashViolation[] | null>(null);
  const [strikeRate, setStrikeRate] = useState<StrikeRate | null>(null);
  const [digest, setDigest] = useState<string | null>(null);
  const [year, setYear] = useState(new Date().getFullYear());
  const [notes, setNotes] = useState<Record<number, string>>({});
  const [open, setOpen] = useState<number | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);  // bumped to reload everything
  const sort = useSort(trades ?? []);

  const load = useCallback(() => {
    api.get<{ trades: TradeRow[] }>("/analytics/trades?limit=200")
      .then((r) => setTrades(r.trades)).catch((e) => { setTrades([]); setError(errorText(e)); });
    api.get<{ overall: Stats }>("/analytics/summary?dimension=strategy")
      .then((r) => setStats(r.overall)).catch(() => setStats(null));
    api.get<{ findings: EdgeFinding[]; note: string | null }>("/analytics/edge-report")
      .then(setEdge).catch(() => setEdge(null));
    api.get<{ violations: WashViolation[] }>("/analytics/wash-sales")
      .then((r) => setWash(r.violations)).catch(() => setWash(null));
    api.get<StrikeRate>("/analytics/ai-strike-rate")
      .then(setStrikeRate).catch(() => setStrikeRate(null));
    api.get<{ digest: string | null }>("/analytics/digest")
      .then((r) => setDigest(r.digest)).catch(() => setDigest(null));
  }, []);

  useEffect(load, [load, version]);

  // The backend journals sells on its own shortly after they fill. Check for
  // changed trades every minute and reload the page's data only if there are any.
  useEffect(() => {
    if (trades === null) return;
    const ids = (rows: TradeRow[]) => rows.map((r) => r.id).join();
    const id = setInterval(() => {
      api.get<{ trades: TradeRow[] }>("/analytics/trades?limit=200")
        .then((r) => { if (ids(r.trades) !== ids(trades)) setVersion((v) => v + 1); })
        .catch(() => undefined);
    }, 60_000);
    return () => clearInterval(id);
  }, [trades]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- intentional: clears the previous dimension's slices immediately so the table doesn't show stale data while `dimension` changes
    setSlices(null);
    api.get<{ slices: Record<string, SliceRow[]> }>(`/analytics/summary?dimension=${dimension}`)
      .then((r) => setSlices(r.slices[dimension] ?? []))
      .catch((e) => { setSlices([]); setError(errorText(e)); });
  }, [dimension, version]);

  const sync = async () => {
    setBusy("sync"); setError(null);
    try {
      await api.post<{ created: number }>("/analytics/sync");
      setVersion((v) => v + 1);
    } catch (e) { setError(errorText(e)); } finally { setBusy(null); }
  };

  const postMortem = async (trade: TradeRow) => {
    setBusy(`pm-${trade.id}`); setError(null);
    try {
      const r = await api.post<{ post_mortem: string }>(
        `/analytics/trades/${trade.id}/post-mortem`,
        { notes: notes[trade.id] || null });
      setTrades((prev) => prev?.map((t) =>
        t.id === trade.id ? { ...t, post_mortem: r.post_mortem } : t) ?? prev);
      setOpen(trade.id);
    } catch (e) { setError(errorText(e)); } finally { setBusy(null); }
  };

  const refreshDigest = async () => {
    setBusy("digest"); setError(null);
    try {
      const r = await api.get<{ digest: string | null }>("/analytics/digest?refresh=true");
      setDigest(r.digest);
    } catch (e) { setError(errorText(e)); } finally { setBusy(null); }
  };

  const taxExport = async () => {
    setBusy("tax"); setError(null);
    try {
      const token = useAuth.getState().token;
      const resp = await fetch(`/analytics/tax-export?year=${year}`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!resp.ok) throw new Error(`Export failed (HTTP ${resp.status})`);
      const url = URL.createObjectURL(await resp.blob());
      const a = document.createElement("a");
      a.href = url;
      a.download = `form8949_${year}_not_for_filing.csv`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) { setError(errorText(e)); } finally { setBusy(null); }
  };

  return (
    <div className="space-y-4">
      {error && <ErrorNote text={error} />}

      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <StatCard label={t.closedTradesLabel} loading={!stats} value={stats ? String(stats.num_trades) : undefined} />
        <StatCard label={t.totalPnlLabel} loading={!stats} value={stats ? `$${fmt(stats.total_pnl)}` : undefined}
                  tone={stats ? (stats.total_pnl >= 0 ? "bull" : "bear") : "neutral"} />
        <StatCard label={t.winRateLabel} loading={!stats} value={stats ? `${fmt(stats.win_rate_pct, 1)}%` : undefined} />
        <StatCard label={t.profitFactorLabel} loading={!stats} value={stats ? fmt(stats.profit_factor) : undefined} />
        <StatCard label={t.expectancyPerTradeLabel} loading={!stats} value={stats ? `$${fmt(stats.expectancy)}` : undefined}
                  tone={stats ? (stats.expectancy >= 0 ? "bull" : "bear") : "neutral"} />
      </div>

      <Section title={t.closedTradesTitle}
               right={<button className="btn-primary whitespace-nowrap" disabled={busy === "sync"} onClick={sync}>
                 {busy === "sync"
                   ? <Loader2 size={14} aria-hidden="true" className="animate-spin" />
                   : <RefreshCw size={14} aria-hidden="true" />}
                 {busy === "sync" ? t.syncing : t.syncNow}
               </button>}>
        {trades === null ? <Spinner /> :
          trades.length === 0 ? (
            <Empty text={t.noClosedTrades} />
          ) : (
          <div className="overflow-x-auto">
            <table className="ttable">
              <thead>
                <tr>
                  <SortHeader label={t.colExitEt} k="exit_date" sort={sort} />
                  <SortHeader label={t.colSymbol} k="symbol" sort={sort} />
                  <th scope="col" className="num"><Glossy>{dict.automationPage.qtyCol}</Glossy></th>
                  <th scope="col" className="num">{dict.backtesterPage.colEntry}</th>
                  <th scope="col" className="num">{dict.backtesterPage.colExit}</th>
                  <SortHeader label={t.colPnl} k="realized_pnl" sort={sort} className="num" />
                  <SortHeader label={dict.backtesterPage.colPnlPct} k="pnl_pct" sort={sort} className="num" />
                  <SortHeader label={dict.backtesterPage.colDays} k="holding_days" sort={sort} className="num" />
                  <th scope="col">{t.colRegime}</th>
                  <SortHeader label={t.colBoughtBy} k="strategy" sort={sort} />
                  <SortHeader label={t.colSoldBy} k="exit_reason" sort={sort} />
                  <th scope="col"></th>
                </tr>
              </thead>
              <tbody>
                {sort.sorted.map((row) => (
                  <Fragment key={row.id}>
                    <tr>
                      <td>{formatMarketDate(row.exit_date)}</td>
                      <td className="font-medium text-zinc-200">{row.symbol}</td>
                      <td className="num">{fmt(row.quantity, 0)}</td>
                      <td className="num">{fmt(row.entry_price)}</td>
                      <td className="num">{fmt(row.exit_price)}</td>
                      <td className="num"><Pnl value={row.realized_pnl} /></td>
                      <td className="num"><Pnl value={row.pnl_pct} suffix="%" /></td>
                      <td className="num">{row.holding_days}</td>
                      <td className="text-zinc-500">{row.market_regime ? journalBucketLabel(dict, "market_regime", row.market_regime) : "—"}</td>
                      <td className="text-zinc-500">{journalBucketLabel(dict, "strategy", row.strategy ?? "unknown")}</td>
                      <td className="text-zinc-500">{journalBucketLabel(dict, "exit_reason", row.exit_reason ?? "unknown")}</td>
                      <td className="whitespace-nowrap text-right">
                        <button className="btn-secondary mr-1"
                                onClick={() => setOpen(open === row.id ? null : row.id)}>
                          {open === row.id
                            ? <ChevronUp size={14} aria-hidden="true" />
                            : <FileText size={14} aria-hidden="true" />}
                          {open === row.id ? t.hide : row.post_mortem ? t.review : t.notes}
                        </button>
                        <button className="btn-primary" disabled={busy === `pm-${row.id}`}
                                onClick={() => postMortem(row)}>
                          {busy === `pm-${row.id}`
                            ? <Loader2 size={14} aria-hidden="true" className="animate-spin" />
                            : <Sparkles size={14} aria-hidden="true" />}
                          {busy === `pm-${row.id}` ? "…" : <Glossy>{t.aiPostMortem}</Glossy>}
                        </button>
                      </td>
                    </tr>
                    {open === row.id && (
                      <tr>
                        <td colSpan={12} className="bg-zinc-900/40">
                          <div className="space-y-2 p-2">
                            <textarea className="input h-16 w-full"
                                      placeholder={t.notesPlaceholder}
                                      value={notes[row.id] ?? ""}
                                      onChange={(e) =>
                                        setNotes((n) => ({ ...n, [row.id]: e.target.value }))} />
                            {row.post_mortem && (
                              <div className="rounded bg-zinc-800/60 p-2">
                                <div className="mb-1 text-[10px] uppercase tracking-widest text-zinc-500">
                                  <Glossy>{t.aiPostMortemSaved}</Glossy>
                                </div>
                                <Markdown>{row.post_mortem}</Markdown>
                              </div>
                            )}
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Section title={t.pnlByDimensionTitle}
                 right={
                   <select className="input" value={dimension}
                           onChange={(e) => setDimension(e.target.value)}>
                     {DIMENSIONS.map((d) => <option key={d} value={d}>{t.dimensionLabels[d] ?? humanize(d)}</option>)}
                   </select>}>
          {slices === null ? <Spinner /> :
            slices.length === 0 ? <Empty text={t.noTradesToSlice} /> : (
            <div className="overflow-x-auto">
              <table className="ttable">
                <thead>
                  <tr><th>{t.colBucket}</th><th className="num">{t.colTrades}</th><th className="num">{t.colWinPct}</th>
                      <th className="num"><Glossy>{t.colPnl}</Glossy></th>
                      <th className="num"><Glossy>{t.colExpectancy}</Glossy></th>
                      <th className="num"><Glossy>{t.colPf}</Glossy></th></tr>
                </thead>
                <tbody>
                  {slices.map((s) => (
                    <tr key={s.bucket}>
                      <td className="text-zinc-200">
                        {journalBucketLabel(dict, dimension, s.bucket)}
                      </td>
                      <td className="num">{s.num_trades}</td>
                      <td className="num">{fmt(s.win_rate_pct, 1)}%</td>
                      <td className="num"><Pnl value={s.total_pnl} /></td>
                      <td className="num"><Pnl value={s.expectancy} /></td>
                      <td className="num">{fmt(s.profit_factor)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Section>

        <Section title={t.edgeReportTitle}>
          {edge === null ? <Spinner /> :
            edge.note ? <Empty text={(() => {
              const m = edge.note!.match(/^Need at least (\d+) journaled trades for patterns$/);
              return m ? t.edgeNotEnoughTrades(Number(m[1])) : edge.note!;
            })()} /> :
            edge.findings.length === 0 ? (
              <Empty text={t.noCohortDeviation} />
            ) : (
            <ul className="space-y-1.5 p-1 text-xs">
              {edge.findings.map((f, i) => (
                <li key={i} className="flex gap-2">
                  <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${
                    f.type === "edge" ? "bg-emerald-900/60 text-bull" : "bg-red-900/50 text-bear"}`}>
                    {t.edgeTypeLabels[f.type]}
                  </span>
                  <span className="text-zinc-300">{edgeFindingText(dict, f)}</span>
                </li>
              ))}
            </ul>
          )}
        </Section>
      </div>

      <Section title={t.aiStrikeRateTitle}>
        {strikeRate === null ? <Spinner /> :
          strikeRate.ai_setups.num_trades === 0 ? (
            <Empty text={t.noAiTrades} />
          ) : (
          <div className="overflow-x-auto">
            <table className="ttable">
              <thead>
                <tr><th>{t.colCohort}</th><th className="num">{t.colTrades}</th><th className="num">{t.colWinPct}</th>
                    <th className="num"><Glossy>{t.colPnl}</Glossy></th>
                    <th className="num"><Glossy>{t.colExpectancy}</Glossy></th>
                    <th className="num"><Glossy>{t.colPf}</Glossy></th></tr>
              </thead>
              <tbody>
                <tr>
                  <td className="text-zinc-200">{t.aiSetupsLabel}</td>
                  <td className="num">{strikeRate.ai_setups.num_trades}</td>
                  <td className="num">{fmt(strikeRate.ai_setups.win_rate_pct, 1)}%</td>
                  <td className="num"><Pnl value={strikeRate.ai_setups.total_pnl} /></td>
                  <td className="num"><Pnl value={strikeRate.ai_setups.expectancy} /></td>
                  <td className="num">{fmt(strikeRate.ai_setups.profit_factor)}</td>
                </tr>
                <tr>
                  <td className="text-zinc-500">{t.everythingElseLabel}</td>
                  <td className="num">{strikeRate.baseline.num_trades}</td>
                  <td className="num">{fmt(strikeRate.baseline.win_rate_pct, 1)}%</td>
                  <td className="num"><Pnl value={strikeRate.baseline.total_pnl} /></td>
                  <td className="num"><Pnl value={strikeRate.baseline.expectancy} /></td>
                  <td className="num">{fmt(strikeRate.baseline.profit_factor)}</td>
                </tr>
              </tbody>
            </table>
          </div>
        )}
      </Section>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Section title={t.washSalesTitle}
                 right={
                   <div className="flex flex-col items-stretch gap-1 sm:flex-row sm:items-center">
                     <input className="input w-20" type="number" value={year}
                            onChange={(e) => setYear(Number(e.target.value))} />
                     <button className="btn-secondary whitespace-nowrap" disabled={busy === "tax"} onClick={taxExport}>
                       {busy === "tax"
                         ? <Loader2 size={14} aria-hidden="true" className="animate-spin" />
                         : <Download size={14} aria-hidden="true" />}
                       {busy === "tax" ? "…" : <Glossy>{t.form8949Csv}</Glossy>}
                     </button>
                   </div>}>
          <p className="mb-2 text-[11px] text-amber-400">{t.taxNotForFiling}</p>
          {wash === null ? <Spinner /> :
            wash.length === 0 ? (
              <Empty text={t.noWashSaleViolations} />
            ) : (
            <div className="overflow-x-auto">
              <table className="ttable">
                <thead>
                  <tr><th>{t.colSymbol}</th><th>{t.colLossExit}</th><th className="num">{t.colDisallowed}</th><th>{t.colRepurchases}</th></tr>
                </thead>
                <tbody>
                  {wash.map((v, i) => (
                    <tr key={i}>
                      <td className="text-zinc-200">{v.symbol}</td>
                      <td>{v.exit_date}</td>
                      <td className="num"><Pnl value={v.disallowed_loss} /></td>
                      <td className="text-zinc-500">
                        {v.repurchase_dates.map((d, j) => {
                          const sym = v.repurchase_symbols?.[j];
                          return sym && sym !== v.symbol ? `${sym} (${d})` : d;
                        }).join(", ")}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Section>

        <Section title={t.weeklyDigestTitle}
                 right={<button className="btn-secondary" disabled={busy === "digest"}
                                onClick={refreshDigest}>
                   {busy === "digest"
                     ? <Loader2 size={14} aria-hidden="true" className="animate-spin" />
                     : <RefreshCw size={14} aria-hidden="true" />}
                   {busy === "digest" ? dict.overviewPage.generating : dict.overviewPage.refresh}
                 </button>}>
          {digest ? (
            <Markdown className="max-h-80 overflow-y-auto p-1">{digest}</Markdown>
          ) : (
            <Empty text={t.noDigestYet} />
          )}
        </Section>
      </div>

      <ModuleGuide id="journal" />
    </div>
  );
}
