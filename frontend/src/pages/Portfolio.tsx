import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Activity, Loader2, Shield } from "lucide-react";
import { api, ApiError, errorText } from "../api/client";
import { OrderRow, Position, RiskSnapshot } from "../api/types";
import { AllocationDonut, CompareChart } from "../components/charts";
import ModuleGuide from "../components/ModuleGuide";
import { Markdown } from "../components/Markdown";
import { Empty, ErrorNote, Pnl, Section, Spinner, fmt, humanize } from "../components/ui";
import { Glossy } from "../components/Glossy";
import { SortHeader } from "../components/SortHeader";
import { useSort } from "../hooks/useSort";
import { AsOfFooter, EQUITY_SNAPSHOT_FRESH_MS, effectiveAsOf, formatMarketDateTime } from "../lib/asOf";
import { useT } from "../i18n";

interface HistoryPoint { time: string; equity: number | null; spy_close: number | null }
interface StressResult {
  scenario: string; description: string; index_shock_pct: number;
  portfolio_pnl: number; portfolio_pnl_pct: number;
  positions: Array<{ symbol: string; beta: number; pnl: number; pnl_pct: number }>;
}

export default function Portfolio() {
  const t = useT();
  const [positions, setPositions] = useState<Position[] | null>(null);
  const [positionsAsOf, setPositionsAsOf] = useState<string | null>(null);
  const [orders, setOrders] = useState<OrderRow[] | null>(null);
  const [ordersAsOf, setOrdersAsOf] = useState<string | null>(null);
  const [risk, setRisk] = useState<RiskSnapshot | null>(null);
  const [riskAsOf, setRiskAsOf] = useState<string | null>(null);
  const [brokerError, setBrokerError] = useState<string | null>(null);
  const [history, setHistory] = useState<HistoryPoint[] | null>(null);
  const [stress, setStress] = useState<StressResult | null>(null);
  const [stressBusy, setStressBusy] = useState(false);
  const [hedge, setHedge] = useState<string | null>(null);
  const [hedgeBusy, setHedgeBusy] = useState(false);
  const [stressError, setStressError] = useState<string | null>(null);
  const [hedgeError, setHedgeError] = useState<string | null>(null);
  const [scenarioKeys, setScenarioKeys] = useState<string[]>([]);

  useEffect(() => {
    // Fetched, not hardcoded, so the button list can't drift out of sync
    // with the scenarios risk/stress.py actually supports.
    api.get<{ scenarios: Array<{ name: string }> }>("/risk/stress-test/scenarios")
      .then((r) => setScenarioKeys(r.scenarios.map((s) => s.name))).catch(() => undefined);
    api.get<{ points: HistoryPoint[] }>("/risk/history?days=90")
      .then((r) => setHistory(r.points)).catch(() => undefined);
    api.get<{ positions: Position[] }>("/execution/positions")
      .then((r) => { setPositions(r.positions); setPositionsAsOf(new Date().toISOString()); })
      .catch((e) => {
        setPositions([]);
        if (e instanceof ApiError && e.status === 503) setBrokerError(errorText(e));
      });
    api.get<{ orders: OrderRow[] }>("/execution/orders?limit=50")
      .then((r) => { setOrders(r.orders); setOrdersAsOf(new Date().toISOString()); })
      .catch(() => setOrders([]));
    api.get<RiskSnapshot>("/execution/risk")
      .then((r) => { setRisk(r); setRiskAsOf(new Date().toISOString()); })
      .catch(() => undefined);
  }, []);

  const holdingsSort = useSort(positions ?? []);

  const slices = (positions ?? [])
    .filter((p) => (p.market_value ?? 0) > 0)
    .map((p) => ({ name: p.symbol, value: p.market_value ?? 0 }));

  // stress/hedge fall back to holdings from the table when the broker is up,
  // and to nothing (endpoints 503 cleanly) otherwise
  const stressPositions = (positions ?? [])
    .filter((p) => (p.market_value ?? 0) > 0)
    .map((p) => ({ symbol: p.symbol, market_value: p.market_value ?? 0 }));

  const runStress = async (scenario: string) => {
    setStressBusy(true);
    setStressError(null);
    try {
      setStress(await api.post<StressResult>("/risk/stress-test", {
        scenario,
        positions: stressPositions.length ? stressPositions : undefined,
      }));
    } catch (e) {
      setStressError(errorText(e));
    } finally {
      setStressBusy(false);
    }
  };

  const runHedge = async () => {
    setHedgeBusy(true);
    setHedgeError(null);
    try {
      const r = await api.post<{ recommendation: string }>("/risk/hedge-recommendations", {
        positions: stressPositions.length ? stressPositions : undefined,
      });
      setHedge(r.recommendation);
    } catch (e) {
      setHedgeError(errorText(e));
    } finally {
      setHedgeBusy(false);
    }
  };

  // normalize both series to 100 at the first complete point
  const baseEquity = (history ?? []).find((h) => h.equity)?.equity ?? null;
  const baseSpy = (history ?? []).find((h) => h.spy_close)?.spy_close ?? null;
  const comparePoints = (history ?? []).map((h) => ({
    date: formatMarketDateTime(h.time),
    a: h.equity && baseEquity ? +(h.equity / baseEquity * 100).toFixed(2) : null,
    b: h.spy_close && baseSpy ? +(h.spy_close / baseSpy * 100).toFixed(2) : null,
  }));

  return (
    <div className="space-y-4">
      {brokerError && <ErrorNote text={`${brokerError}${t.portfolioPage.brokerErrorSuffix}`} />}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <Section title={t.portfolioPage.holdingsTitle}>
            {positions === null ? <Spinner /> :
              positions.length === 0 ? <Empty text={t.portfolioPage.noPositions} /> : (
              <div className="overflow-x-auto">
                <table className="ttable">
                  <thead>
                    <tr>
                      <SortHeader label={t.portfolioPage.colSymbol} k="symbol" sort={holdingsSort} />
                      <SortHeader label={t.portfolioPage.colQty} k="qty" sort={holdingsSort} className="num" />
                      <th scope="col" className="num"><Glossy>{t.portfolioPage.colAvgCost}</Glossy></th>
                      <th scope="col" className="num"><Glossy>{t.portfolioPage.colPrice}</Glossy></th>
                      <SortHeader label={t.portfolioPage.colValue} k="market_value" sort={holdingsSort} className="num" />
                      <SortHeader label={t.backtesterPage.colPnlDollar} k="unrealized_pl" sort={holdingsSort} className="num" />
                      <SortHeader label={t.backtesterPage.colPnlPct} k="unrealized_plpc" sort={holdingsSort} className="num" />
                    </tr>
                  </thead>
                  <tbody>
                    {holdingsSort.sorted.map((p) => (
                      <tr key={p.symbol}>
                        <td><Link className="font-medium text-emerald-400 hover:underline"
                                  to={`/stocks/${p.symbol}`}>{p.symbol}</Link></td>
                        <td className="num">{fmt(p.qty, 0)}</td>
                        <td className="num">{fmt(p.avg_entry_price)}</td>
                        <td className="num">{fmt(p.current_price)}</td>
                        <td className="num">{fmt(p.market_value)}</td>
                        <td className="num"><Pnl value={p.unrealized_pl} /></td>
                        <td className="num"><Pnl value={p.unrealized_plpc !== null ? p.unrealized_plpc * 100 : null} suffix="%" /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <AsOfFooter iso={positionsAsOf}
              title={t.automationPage.liveBrokerQueryFooter} />
          </Section>
        </div>
        <Section title={t.portfolioPage.allocationTitle}>
          {positions === null ? <Spinner /> :
            slices.length === 0 ? <Empty text={t.portfolioPage.noPositionsToAllocate} /> :
            <AllocationDonut slices={slices} />}
          <AsOfFooter iso={positionsAsOf}
            title={t.automationPage.liveBrokerQueryFooter} />
        </Section>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Section title={t.portfolioPage.riskMetricsTitle}>
          {!risk ? <Spinner /> : (
            <div className="overflow-x-auto">
              <table className="ttable">
                <tbody>
                  <tr><td className="text-zinc-500">{t.nav.automation}</td>
                      <td className="num">{risk.halted
                        ? <span className="text-bear">{t.portfolioPage.haltedPrefix} {risk.halted}</span>
                        : <span className="text-bull">{t.portfolioPage.activeLabel}</span>}</td></tr>
                  <tr><td className="text-zinc-500"><Glossy>{t.automationPage.equityLabel}</Glossy></td>
                      <td className="num">{fmt(risk.account?.equity ?? null)}
                          {risk.account?.paper && <span className="ml-1 text-caution">{t.portfolioPage.paperSuffix}</span>}</td></tr>
                  <tr><td className="text-zinc-500"><Glossy>{t.automationPage.dailyPnlLabel}</Glossy></td>
                      <td className="num"><Pnl value={risk.daily_pnl_pct} suffix="%" /></td></tr>
                  <tr><td className="text-zinc-500"><Glossy>{t.portfolioPage.drawdownFromPeakLabel}</Glossy></td>
                      <td className="num"><Pnl value={risk.drawdown_from_peak_pct !== null ? -risk.drawdown_from_peak_pct : null} suffix="%" /></td></tr>
                  <tr><td className="text-zinc-500">{t.portfolioPage.dailyLossLimitLabel}</td>
                      <td className="num">-{risk.limits.daily_loss_pct}%</td></tr>
                  <tr><td className="text-zinc-500"><Glossy>{t.portfolioPage.drawdownHaltLabel}</Glossy></td>
                      <td className="num">-{risk.limits.drawdown_pct}%</td></tr>
                </tbody>
              </table>
            </div>
          )}
          <AsOfFooter iso={riskAsOf}
            title={t.automationPage.liveBrokerQueryFooter} />
        </Section>

        <Section title={t.portfolioPage.recentOrdersTitle}>
          {orders === null ? <Spinner /> :
            orders.length === 0 ? <Empty text={t.portfolioPage.noOrdersAuditTrail} /> : (
            <div className="max-h-72 overflow-x-auto overflow-y-auto">
              <table className="ttable">
                <thead>
                  <tr><th>{t.automationPage.timeEtCol}</th><th>{t.automationPage.symbolCol}</th>
                      <th>{t.automationPage.sideCol}</th><th className="num"><Glossy>{t.automationPage.qtyCol}</Glossy></th>
                      <th className="num">{t.automationPage.statusCol}</th></tr>
                </thead>
                <tbody>
                  {orders.map((o) => (
                    <tr key={o.broker_order_id}>
                      <td>{formatMarketDateTime(o.submitted_at)}</td>
                      <td>{o.symbol}</td>
                      <td className={o.side === "buy" ? "text-bull" : "text-bear"}>{t.tradePage.sideLabels[o.side] ?? o.side}</td>
                      <td className="num">{fmt(o.qty, 0)}</td>
                      <td className="text-right">{t.tradePage.orderStatusLabels[o.status] ?? humanize(o.status)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <AsOfFooter iso={ordersAsOf}
            title={t.automationPage.liveBrokerQueryFooter} />
        </Section>
      </div>
      <Section title={t.portfolioPage.performanceVsSpyTitle}>
        {history === null ? (
          <Spinner />
        ) : comparePoints.length < 2 ? (
          <Empty text={t.portfolioPage.historyAccumulates} />
        ) : (
          <CompareChart points={comparePoints} labelA={t.nav.portfolio} />
        )}
        <AsOfFooter iso={effectiveAsOf((history ?? []).at(-1)?.time, EQUITY_SNAPSHOT_FRESH_MS)}
          title={t.portfolioPage.lastRecordedSnapshotFooter} />
      </Section>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Section title={t.portfolioPage.stressTestsTitle}>
          <div className="mb-2 flex flex-wrap gap-1.5">
            {scenarioKeys.map((name) => (
              <button key={name} className="btn-secondary" disabled={stressBusy}
                      onClick={() => runStress(name)}>
                <Activity size={14} aria-hidden="true" />{t.portfolioPage.scenarioLabels[name] ?? name}
              </button>
            ))}
          </div>
          {stressError && <ErrorNote text={stressError} />}
          {stressBusy && <Spinner />}
          {stress && !stressBusy && (
            <div className="space-y-2 text-xs">
              <div className="text-zinc-400">{stress.description}</div>
              <div className="text-sm font-semibold">
                {t.portfolioPage.portfolioImpact}{" "}
                <Pnl value={stress.portfolio_pnl} /> ({" "}
                <Pnl value={stress.portfolio_pnl_pct} suffix="%" /> )
              </div>
              <div className="overflow-x-auto">
                <table className="ttable">
                  <thead>
                    <tr><th>{t.portfolioPage.colSymbol}</th><th className="num"><Glossy>{t.portfolioPage.colBeta}</Glossy></th>
                        <th className="num"><Glossy>{t.backtesterPage.colPnlDollar}</Glossy></th><th className="num"><Glossy>{t.backtesterPage.colPnlPct}</Glossy></th></tr>
                  </thead>
                  <tbody>
                    {stress.positions.map((p) => (
                      <tr key={p.symbol}>
                        <td>{p.symbol}</td>
                        <td className="num">{p.beta}</td>
                        <td className="num"><Pnl value={p.pnl} /></td>
                        <td className="num"><Pnl value={p.pnl_pct} suffix="%" /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
          {!stress && !stressBusy && <Empty text={t.portfolioPage.pickScenario} />}
        </Section>

        <Section title={t.portfolioPage.aiHedgeTitle}
          right={
            <button className="btn-primary" onClick={runHedge} disabled={hedgeBusy}>
              {hedgeBusy
                ? <Loader2 size={14} aria-hidden="true" className="animate-spin" />
                : <Shield size={14} aria-hidden="true" />}
              {hedgeBusy ? t.portfolioPage.analyzing : t.portfolioPage.recommendHedges}
            </button>
          }>
          {hedgeError && <ErrorNote text={hedgeError} />}
          {hedge ? (
            <Markdown>{hedge}</Markdown>
          ) : (
            <Empty text={t.portfolioPage.hedgeEmptyState} />
          )}
        </Section>
      </div>

      <ModuleGuide id="portfolio" />
    </div>
  );
}
