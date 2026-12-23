import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Filter, Loader2, Play } from "lucide-react";
import { api, errorText } from "../api/client";
import { ScreenerResponse } from "../api/types";
import ModuleGuide from "../components/ModuleGuide";
import { Empty, ErrorNote, ScoreBadge, Section, Spinner, humanize } from "../components/ui";
import { Glossy } from "../components/Glossy";
import { SortHeader } from "../components/SortHeader";
import { useSort } from "../hooks/useSort";
import { AsOfFooter, oldestIso } from "../lib/asOf";
import { PERCENTILE_TEMPLATES, ScanFilters, SCAN_TEMPLATES, applyTemplate } from "../lib/scanTemplates";
import { useT } from "../i18n";

export default function Scanner() {
  const t = useT();
  const [filters, setFilters] = useState<ScanFilters>(applyTemplate("High-Score Momentum"));
  const [result, setResult] = useState<ScreenerResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async (f: ScanFilters) => {
    setBusy(true);
    setError(null);
    try {
      const params = new URLSearchParams({
        min_score: String(f.minScore), max_score: String(f.maxScore), limit: String(f.limit),
      });
      if (f.minRsi !== undefined) params.set("min_rsi", String(f.minRsi));
      if (f.maxRsi !== undefined) params.set("max_rsi", String(f.maxRsi));
      if (f.macdSignal) params.set("macd_signal", f.macdSignal);
      if (f.minRank !== undefined) params.set("min_rank", String(f.minRank));
      if (f.maxRank !== undefined) params.set("max_rank", String(f.maxRank));
      const res = await api.get<ScreenerResponse>(`/data/screener?${params}`);
      setResult(res);
      // Show the score range the rank window resolved to on the sliders.
      if (f.minRank !== undefined && res.results.length > 0) {
        setFilters((cur) => ({ ...cur, minScore: Math.floor(res.min_score), maxScore: Math.ceil(res.max_score) }));
      }
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => { run(filters); /* initial scan */ }, []); // eslint-disable-line

  const set = (patch: Partial<ScanFilters>) => setFilters((f) => ({ ...f, ...patch }));
  // Dragging a score slider switches from the template's rank window to fixed bounds.
  const setScore = (patch: Partial<ScanFilters>) =>
    setFilters((f) => ({ ...f, ...patch, minRank: undefined, maxRank: undefined }));
  const sort = useSort(result?.results ?? []);
  // Up to 10 results stay in the left column; only longer lists split in two.
  const mid = sort.sorted.length > 10 ? Math.ceil(sort.sorted.length / 2) : sort.sorted.length;
  const halves = [
    { offset: 0, rows: sort.sorted.slice(0, mid) },
    { offset: mid, rows: sort.sorted.slice(mid) },
  ];

  return (
    <div className="space-y-4">
      <Section title={t.scannerPage.filterBuilderTitle}>
        <div className="flex flex-wrap items-end gap-4">
          <div>
            <label className="label">{t.scannerPage.minScoreLabel(filters.minScore)}</label>
            <input type="range" className="accent-emerald-500" min={0} max={100} value={filters.minScore}
                   onChange={(e) => setScore({ minScore: +e.target.value })} />
          </div>
          <div>
            <label className="label">{t.scannerPage.maxScoreLabel(filters.maxScore)}</label>
            <input type="range" className="accent-emerald-500" min={0} max={100} value={filters.maxScore}
                   onChange={(e) => setScore({ maxScore: +e.target.value })} />
          </div>
          <div>
            <label className="label">{t.scannerPage.limitLabel}</label>
            <input type="number" className="input w-20" min={1} max={500}
                   value={filters.limit}
                   onChange={(e) => set({ limit: +e.target.value })} />
          </div>
          <div>
            <label className="label"><Glossy>{t.scannerPage.minRsiLabel}</Glossy></label>
            <input type="number" className="input w-20" min={0} max={100} placeholder={t.scannerPage.any}
                   value={filters.minRsi ?? ""}
                   onChange={(e) => set({ minRsi: e.target.value === "" ? undefined : +e.target.value })} />
          </div>
          <div>
            <label className="label"><Glossy>{t.scannerPage.maxRsiLabel}</Glossy></label>
            <input type="number" className="input w-20" min={0} max={100} placeholder={t.scannerPage.any}
                   value={filters.maxRsi ?? ""}
                   onChange={(e) => set({ maxRsi: e.target.value === "" ? undefined : +e.target.value })} />
          </div>
          <div>
            <label className="label"><Glossy>{t.scannerPage.macdSignalLabel}</Glossy></label>
            <select className="input w-28" value={filters.macdSignal ?? ""}
                    onChange={(e) => set({
                      macdSignal: e.target.value === "" ? undefined : e.target.value as "bullish" | "bearish",
                    })}>
              <option value="">{t.scannerPage.any}</option>
              <option value="bullish">{t.scannerPage.bullish}</option>
              <option value="bearish">{t.scannerPage.bearish}</option>
            </select>
          </div>
          <button className="btn-primary" disabled={busy} onClick={() => run(filters)}>
            {busy
              ? <Loader2 size={14} aria-hidden="true" className="animate-spin" />
              : <Play size={14} aria-hidden="true" />}
            {busy ? t.scannerPage.scanning : t.scannerPage.runScan}
          </button>
        </div>
        <div className="mt-3 flex flex-wrap gap-1.5">
          {[SCAN_TEMPLATES, PERCENTILE_TEMPLATES].flatMap((templates, group) =>
            Object.keys(templates).map((name) => (
              <button key={name}
                className={group
                  ? "btn border-amber-400/40 bg-amber-400/10 text-amber-400 hover:bg-amber-400/20"
                  : "btn-secondary"}
                onClick={() => { const f = applyTemplate(name); setFilters(f); run(f); }}>
                <Filter size={14} aria-hidden="true" />
                {t.scannerPage.templateLabels[name] ?? name}
              </button>
            )))}
        </div>
      </Section>

      <Section title={`${t.scannerPage.resultsTitle}${result ? t.scannerPage.regimeSuffix(t.scannerPage.regimeLabels[result.regime] ?? humanize(result.regime)) : ""}`}>
        {error && <ErrorNote text={error} />}
        {busy && !result && <Spinner />}
        {result && result.results.length === 0 && (
          <Empty text={t.scannerPage.noMatch} />
        )}
        {result && result.results.length > 0 && (
          <>
            {/* Desktop: more than 10 results split into two side-by-side tables
                (1–25 | 26–50), 10 or fewer stay in the left column; below lg the halves stack and the second header is hidden so it
                reads as one continuous table. */}
            <div className="hidden md:grid lg:grid-cols-2 lg:gap-4" data-testid="desktop-scanner-results">
              {halves.filter((h) => h.rows.length > 0).map((half) => (
              <div key={half.offset} className={`overflow-x-auto ${half.offset ? "[&_thead]:hidden lg:[&_thead]:table-header-group" : ""}`}>
              <table className="ttable">
                <thead>
                  <tr>
                    <th scope="col">#</th>
                    <SortHeader label={t.scannerPage.symbolCol} k="symbol" sort={sort} />
                    <SortHeader label={t.scannerPage.compositeScoreCol} k="score" sort={sort} className="num" />
                    {(filters.minRsi !== undefined || filters.maxRsi !== undefined) && (
                      <SortHeader label={t.scannerPage.rsiCol} k="rsi_14" sort={sort} />
                    )}
                    {filters.macdSignal && <th scope="col"><Glossy>{t.scannerPage.macdHistCol}</Glossy></th>}
                  </tr>
                </thead>
                <tbody>
                  {half.rows.map((row, i) => (
                    <tr key={row.symbol}>
                      <td className="text-zinc-600">{half.offset + i + 1}</td>
                      <td>
                        <Link className="font-medium text-emerald-400 hover:underline"
                              to={`/stocks/${row.symbol}`}>{row.symbol}</Link>
                      </td>
                      <td className="num"><ScoreBadge score={row.score} /></td>
                      {(filters.minRsi !== undefined || filters.maxRsi !== undefined) && (
                        <td>{row.rsi_14?.toFixed(1) ?? "—"}</td>
                      )}
                      {filters.macdSignal && <td>{row.macd_hist?.toFixed(3) ?? "—"}</td>}
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
              ))}
            </div>

            {/* Mirrors the Watchlist page's mobile layout: no fixed-column
                table below md, each result wraps across up to two lines
                instead of scrolling sideways. */}
            <div className="divide-y divide-zinc-800 border-t border-zinc-800 md:hidden"
                 data-testid="mobile-scanner-results">
              {sort.sorted.map((row, i) => (
                <div key={row.symbol} data-testid="mobile-scanner-row"
                     className="flex flex-wrap items-center gap-x-2 gap-y-1 py-2">
                  <span className="w-6 shrink-0 text-right tabular-nums text-zinc-600">{i + 1}</span>
                  <Link className="block w-16 shrink-0 truncate font-medium text-emerald-400 hover:underline"
                        to={`/stocks/${row.symbol}`}>{row.symbol}</Link>
                  <div data-testid="mobile-score-slot" className="flex w-14 shrink-0 justify-center">
                    <ScoreBadge score={row.score} />
                  </div>
                  {(filters.minRsi !== undefined || filters.maxRsi !== undefined || filters.macdSignal) && (
                    <div className="flex basis-full flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-zinc-500">
                      {(filters.minRsi !== undefined || filters.maxRsi !== undefined) && (
                        <span>{t.scannerPage.rsiCol} {row.rsi_14?.toFixed(1) ?? "—"}</span>
                      )}
                      {filters.macdSignal && (
                        <span>{t.scannerPage.macdHistCol} {row.macd_hist?.toFixed(3) ?? "—"}</span>
                      )}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </>
        )}
        <AsOfFooter iso={oldestIso(result?.results.map((r) => r.computed_at) ?? [])}
          title={t.scannerPage.asOfFooterTitle} />
      </Section>

      <ModuleGuide id="scanner" />
    </div>
  );
}
