import { useEffect, useState } from "react";
import { Loader2, Play } from "lucide-react";
import { api, errorText } from "../api/client";
import { BacktestRun, StrategyMeta } from "../api/types";
import { EquityChart } from "../components/charts";
import ModuleGuide from "../components/ModuleGuide";
import { Glossy } from "../components/Glossy";
import { Empty, ErrorNote, Pnl, Section, Spinner, fmt, humanize } from "../components/ui";
import { useT } from "../i18n";

const METRIC_KEYS = [
  "total_return_pct", "annual_return_pct", "sharpe_ratio", "sortino_ratio",
  "max_drawdown_pct", "calmar_ratio", "win_rate_pct", "profit_factor",
  "num_trades", "benchmark_return_pct", "alpha_pct",
];

export default function Backtester() {
  const t = useT();
  const [strategies, setStrategies] = useState<StrategyMeta[]>([]);
  const [strategy, setStrategy] = useState("");
  const [symbols, setSymbols] = useState("AAPL");
  const [start, setStart] = useState("2025-07-01");
  const [end, setEnd] = useState(new Date().toISOString().slice(0, 10));
  const [params, setParams] = useState<Record<string, number>>({});
  const [monteCarlo, setMonteCarlo] = useState(true);
  const [run, setRun] = useState<BacktestRun | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const selectStrategy = (name: string, list = strategies) => {
    setStrategy(name);
    const meta = list.find((s) => s.name === name);
    setParams({ ...(meta?.params ?? {}) });
  };

  useEffect(() => {
    api.get<{ strategies: StrategyMeta[] }>("/backtest/strategies")
      .then((r) => {
        setStrategies(r.strategies);
        if (r.strategies.length) selectStrategy(r.strategies[0].name, r.strategies);
      })
      .catch((e) => setError(errorText(e)));
  }, []); // eslint-disable-line

  const runBacktest = async () => {
    setBusy(true);
    setError(null);
    try {
      const job = await api.post<{ job_id: string }>("/backtest/run", {
        strategy,
        symbols: symbols.split(",").map((s) => s.trim().toUpperCase()).filter(Boolean),
        start, end, params, monte_carlo: monteCarlo,
      });
      let completed = false;
      for (let attempts = 0; attempts < 300; attempts += 1) {
        const state = await api.get<{ status: string; result?: BacktestRun; detail?: string }>(`/backtest/jobs/${job.job_id}`);
        if (state.status === "done" && state.result) {
          setRun(state.result);
          completed = true;
          break;
        }
        if (state.status === "error") throw new Error(state.detail ?? "Backtest failed");
        await new Promise((resolve) => window.setTimeout(resolve, 1000));
      }
      if (!completed) throw new Error("Backtest timed out while waiting for the worker");
    } catch (e) {
      setError(errorText(e));
      setRun(null);
    } finally {
      setBusy(false);
    }
  };

  const meta = strategies.find((s) => s.name === strategy);

  return (
    <div className="space-y-4">
      <Section title={t.backtesterPage.strategyConfigTitle}>
        <div className="flex flex-wrap items-end gap-3">
          <div>
            <label className="label">{t.backtesterPage.strategyLabel}</label>
            <select className="input" value={strategy} disabled={strategies.length === 0}
                    onChange={(e) => selectStrategy(e.target.value)}>
              {strategies.length === 0 ? (
                <option value="">{t.backtesterPage.loading}</option>
              ) : (
                strategies.map((s) => (
                  <option key={s.name} value={s.name}>
                    {t.backtesterPage.strategyLabels[s.name] ?? `${humanize(s.name)} (${humanize(s.category)})`}
                  </option>
                ))
              )}
            </select>
          </div>
          <div>
            <label className="label">{t.backtesterPage.symbolsLabel}</label>
            <input className="input w-48" value={symbols}
                   onChange={(e) => setSymbols(e.target.value)} />
          </div>
          <div>
            <label className="label">{t.backtesterPage.startLabel}</label>
            <input type="date" className="input" value={start}
                   onChange={(e) => setStart(e.target.value)} />
          </div>
          <div>
            <label className="label">{t.backtesterPage.endLabel}</label>
            <input type="date" className="input" value={end}
                   onChange={(e) => setEnd(e.target.value)} />
          </div>
          {Object.entries(params).map(([key, value]) => (
            <div key={key}>
              <label className="label">{humanize(key)}</label>
              <input type="number" step="any" className="input w-24" value={value}
                     onChange={(e) => setParams((p) => ({ ...p, [key]: +e.target.value }))} />
            </div>
          ))}
          <div>
            {/* Invisible spacer matching the sibling fields' .label row, so
                items-end aligns this checkbox to the input baseline instead
                of the (shorter) single-line label's own bottom edge. */}
            <div className="label invisible">{t.backtesterPage.monteCarloLabel}</div>
            <label className="flex h-[30px] items-center gap-1 text-[11px] text-zinc-400">
              <input type="checkbox" className="accent-emerald-500" checked={monteCarlo}
                     onChange={(e) => setMonteCarlo(e.target.checked)} />
              {t.backtesterPage.monteCarloLabel}
            </label>
          </div>
          <button className="btn-primary" onClick={runBacktest} disabled={busy || !strategy}>
            {busy
              ? <Loader2 size={14} aria-hidden="true" className="animate-spin" />
              : <Play size={14} aria-hidden="true" />}
            {busy ? t.backtesterPage.running : t.backtesterPage.runBacktest}
          </button>
        </div>
        {meta && <div className="mt-2 text-[11px] text-zinc-500">{t.backtesterPage.strategyDescriptions[meta.name] ?? meta.description}</div>}
      </Section>

      {error && <ErrorNote text={error} />}
      {busy && <Spinner />}

      {run && (
        <>
          <div className="grid grid-cols-3 gap-2 md:grid-cols-6 xl:grid-cols-11">
            {METRIC_KEYS.map((key) => {
              const v = run.metrics[key];
              return (
                <div key={key} className="card !p-2">
                  <div className="text-[9px] uppercase tracking-wider text-zinc-500">
                    <Glossy>{t.backtesterPage.metricLabels[key]}</Glossy>
                  </div>
                  <div className="text-sm font-semibold tabular-nums text-zinc-100">
                    {v === null || v === undefined ? "—" : `${fmt(v as number)}${key.endsWith("_pct") ? "%" : ""}`}
                  </div>
                </div>
              );
            })}
          </div>

          <Section title={`${t.backtesterPage.approvalChecklistPrefix} ${run.approval.approved ? t.backtesterPage.approved : t.backtesterPage.notApproved}`}>
            <div className="flex flex-wrap gap-1.5">
              {run.approval.checks.map((c) => {
                const sampleMatch = c.check.match(/^Sample size ≥ (\d+) trades$/);
                const label = sampleMatch
                  ? t.backtesterPage.sampleSizeCheckLabel(Number(sampleMatch[1]))
                  : t.backtesterPage.approvalCheckLabels[c.check] ?? c.check;
                return (
                  <span key={c.check} className={`rounded px-2 py-0.5 text-[11px] ${
                    c.passed ? "bg-emerald-900/50 text-bull" : "bg-red-900/40 text-bear"
                  }`}>
                    {c.passed ? "✓" : "✗"} {label}
                  </span>
                );
              })}
            </div>
          </Section>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Section title={t.backtesterPage.equityCurveTitle}>
              <EquityChart points={run.equity_curve} />
            </Section>
            <Section title={t.backtesterPage.drawdownTitle}>
              <EquityChart points={run.drawdown_curve} color="#ef4444" />
            </Section>
          </div>

          {run.monte_carlo && run.monte_carlo.n_runs > 0 && (
            <Section title={t.backtesterPage.monteCarloTitle(run.monte_carlo.n_runs)}>
              <div className="flex flex-wrap gap-6 text-xs">
                <div>{t.backtesterPage.probProfit} <span className="tabular-nums text-zinc-200">{run.monte_carlo.prob_profit_pct}%</span></div>
                <div><Glossy>{t.backtesterPage.finalEquityLabel}</Glossy>{" "}
                  <span className="tabular-nums text-zinc-200">
                    {fmt(run.monte_carlo.final_equity.p5, 0)} / {fmt(run.monte_carlo.final_equity.p50, 0)} / {fmt(run.monte_carlo.final_equity.p95, 0)}
                  </span></div>
                <div>{t.backtesterPage.maxDdP50P95Label}{" "}
                  <span className="tabular-nums text-zinc-200">
                    {fmt(run.monte_carlo.max_drawdown_pct.p50)}% / {fmt(run.monte_carlo.max_drawdown_pct.p95)}%
                  </span></div>
              </div>
            </Section>
          )}

          <Section title={t.backtesterPage.tradesTitle(run.trades.length)}>
            {run.trades.length === 0 ? <Empty text={t.backtesterPage.noTrades} /> : (
              <div className="max-h-80 overflow-x-auto overflow-y-auto">
                <table className="ttable">
                  <thead>
                    <tr>
                      <th>{t.backtesterPage.colSymbol}</th><th>{t.backtesterPage.colEntry}</th>
                      <th>{t.backtesterPage.colExit}</th><th className="num">{t.backtesterPage.colShares}</th>
                      <th className="num"><Glossy>{t.backtesterPage.colPnlDollar}</Glossy></th>
                      <th className="num"><Glossy>{t.backtesterPage.colPnlPct}</Glossy></th>
                      <th className="num">{t.backtesterPage.colDays}</th><th>{t.backtesterPage.colExitReason}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {run.trades.map((row, i) => (
                      <tr key={i}>
                        <td>{row.symbol}</td>
                        <td>{String(row.entry_date).slice(0, 10)} @ {fmt(row.entry_price as number)}</td>
                        <td>{String(row.exit_date).slice(0, 10)} @ {fmt(row.exit_price as number)}</td>
                        <td className="num">{row.shares}</td>
                        <td className="num"><Pnl value={row.pnl as number} /></td>
                        <td className="num"><Pnl value={row.pnl_pct as number} suffix="%" /></td>
                        <td className="num">{row.holding_days}</td>
                        <td className="text-zinc-500">{t.backtesterPage.exitReasonLabels[String(row.exit_reason)] ?? humanize(String(row.exit_reason))}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Section>
        </>
      )}

      <ModuleGuide id="backtester" />
    </div>
  );
}
