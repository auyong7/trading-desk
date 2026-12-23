import { useEffect, useState } from "react";
import { Loader2, Play, Pause, XCircle } from "lucide-react";
import { api, ApiError, errorText } from "../api/client";
import { Account, AutoExecuteStatus, OrderRow, RiskSnapshot } from "../api/types";
import ModuleGuide from "../components/ModuleGuide";
import { Empty, ErrorNote, Pnl, Section, Spinner, fmt, formatMetricValue, humanize } from "../components/ui";
import { Glossy } from "../components/Glossy";
import { AsOfFooter, formatMarketDateTime } from "../lib/asOf";
import { useT } from "../i18n";

export default function Automation() {
  const t = useT();
  const [risk, setRisk] = useState<RiskSnapshot | null>(null);
  const [riskAsOf, setRiskAsOf] = useState<string | null>(null);
  const [orders, setOrders] = useState<OrderRow[] | null>(null);
  const [ordersAsOf, setOrdersAsOf] = useState<string | null>(null);
  const [autoExec, setAutoExec] = useState<AutoExecuteStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [brokerDown, setBrokerDown] = useState<string | null>(null);
  const [confirmText, setConfirmText] = useState("");
  const [resumeReason, setResumeReason] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = () => {
    api.get<RiskSnapshot>("/execution/risk")
      .then((r) => { setRisk(r); setRiskAsOf(new Date().toISOString()); })
      .catch((e) => setError(errorText(e)));
    api.get<{ orders: OrderRow[] }>("/execution/orders?limit=200")
      .then((r) => { setOrders(r.orders); setOrdersAsOf(new Date().toISOString()); })
      .catch((e) => {
        setOrders([]);
        if (e instanceof ApiError && e.status === 503) setBrokerDown(errorText(e));
      });
    api.get<AutoExecuteStatus>("/execution/auto-execute").then(setAutoExec)
      .catch((e) => setError(errorText(e)));
  };
  useEffect(refresh, []);

  const doToggleAutoExec = async () => {
    if (!autoExec) return;
    setBusy(true);
    try {
      const next = await api.post<{ enabled: boolean }>(
        "/execution/auto-execute", { enabled: !autoExec.enabled });
      setAutoExec((prev) => (prev ? { ...prev, enabled: next.enabled } : prev));
    } catch (e) { setError(errorText(e)); }
    finally { setBusy(false); }
  };

  const doHalt = async () => {
    setBusy(true);
    try { await api.post("/execution/halt"); refresh(); }
    catch (e) { setError(errorText(e)); }
    finally { setBusy(false); }
  };
  const doResume = async () => {
    setBusy(true);
    try {
      await api.del(`/execution/halt?reason=${encodeURIComponent(resumeReason.trim())}`);
      setResumeReason("");
      refresh();
    }
    catch (e) { setError(errorText(e)); }
    finally { setBusy(false); }
  };
  const doCloseAll = async () => {
    if (confirmText !== "CLOSE ALL") return;
    setBusy(true);
    try {
      const { not_closed } = await api.post<{ not_closed: string[] }>("/execution/close-all", { confirm: true });
      setConfirmText("");
      setError(not_closed.length ? t.automationPage.notClosed(not_closed.join(", ")) : null);
      refresh();
    } catch (e) { setError(errorText(e)); }
    finally { setBusy(false); }
  };

  const byStrategy = new Map<string, OrderRow[]>();
  for (const o of orders ?? []) {
    const key = o.strategy ?? "manual";
    byStrategy.set(key, [...(byStrategy.get(key) ?? []), o]);
  }
  const account: Account | null = risk?.account ?? null;

  return (
    <div className="space-y-4">
      {error && <ErrorNote text={error} />}
      {brokerDown && <ErrorNote text={`${brokerDown}${t.automationPage.brokerDownSuffix}`} />}

      <div className={`rounded border p-3 text-sm font-semibold ${
        risk?.halted
          ? "border-red-800 bg-red-950/50 text-red-300"
          : "border-emerald-900 bg-emerald-950/40 text-emerald-300"
      }`}>
        {risk === null ? (
          <span className="flex items-center gap-1.5">
            <Loader2 size={14} aria-hidden="true" className="animate-spin" />
            {t.automationPage.loadingCircuitBreaker}
          </span>
        ) : (
          <Glossy>{risk.halted ? `${t.automationPage.haltedPrefix} ${risk.halted}` : t.automationPage.activeMessage}</Glossy>
        )}
        <div className="mt-2 flex gap-2">
          {risk?.halted ? (
            <>
              <input className="input flex-1" maxLength={500} value={resumeReason}
                     placeholder={t.automationPage.resumeReason} aria-label={t.automationPage.resumeReason}
                     onChange={(e) => setResumeReason(e.target.value)} />
              <button className="btn-primary" onClick={doResume}
                      disabled={busy || resumeReason.trim().length < 10}>
                <Play size={14} aria-hidden="true" />{t.automationPage.resumeAutomation}
              </button>
            </>
          ) : (
            <button className="btn-danger" onClick={doHalt} disabled={busy}>
              <Pause size={14} aria-hidden="true" />{t.automationPage.pauseAllAutomation}
            </button>
          )}
        </div>
      </div>

      <Section title={t.automationPage.whenTradeTitle} right={
        <div className="flex items-center gap-2">
          {autoExec && !autoExec.ai_configured && (
            <span className="text-[11px] text-caution">{t.automationPage.aiNotConfigured}</span>
          )}
          {autoExec && !autoExec.paper_mode && (
            <span className="text-[11px] text-bear">{t.automationPage.liveModeBlocked}</span>
          )}
          {autoExec && (
            <span className={`text-[11px] ${autoExec.enabled ? "text-bull" : "text-zinc-500"}`}>
              {autoExec.enabled ? t.automationPage.autoBuyCurrentlyOn : t.automationPage.autoBuyCurrentlyOff}
            </span>
          )}
          <button
            className={autoExec?.enabled ? "btn-danger" : "btn-primary"}
            disabled={busy || !autoExec || !autoExec.ai_configured}
            onClick={doToggleAutoExec}
          >
            {autoExec === null ? "…" : autoExec.enabled ? t.automationPage.autoBuyTurnOff : t.automationPage.autoBuyTurnOn}
          </button>
        </div>
      }>
        <div className="grid grid-cols-1 gap-4 text-xs leading-relaxed text-zinc-400 md:grid-cols-2">
          <div>
            <div className="mb-1 font-semibold text-zinc-300">{t.automationPage.autoBuyTitle}</div>
            <ol className="ml-4 list-decimal space-y-1">
              <li>{t.automationPage.autoBuyLi1}</li>
              <li>{t.automationPage.autoBuyLi2a} <span className="text-caution">{t.automationPage.autoBuyPaperMode}</span> {t.automationPage.autoBuyLi2b}</li>
              <li>{t.automationPage.autoBuyLi3}</li>
              <li>{t.automationPage.autoBuyLi4a} <span className="text-zinc-300">{t.automationPage.confidenceHigh}</span> {t.automationPage.orWord} <span className="text-zinc-300">{t.automationPage.confidenceMedium}</span> {t.automationPage.autoBuyLi4b}</li>
              <li>{t.automationPage.autoBuyLi5}</li>
              <li>{t.automationPage.autoBuyLi6}</li>
            </ol>
          </div>
          <div>
            <div className="mb-1 font-semibold text-zinc-300">{t.automationPage.autoSellTitle}</div>
            <ol className="ml-4 list-decimal space-y-1">
              <li><span className="text-bull">{t.automationPage.takeProfitHit}</span> {t.automationPage.autoSellLi1b}</li>
              <li><span className="text-bear">{t.automationPage.stopLossHit}</span> {t.automationPage.autoSellLi2b}</li>
              <li><span className="text-bear">{t.automationPage.dailyLossBreaker}</span> <Glossy>{t.automationPage.autoSellLi3Glossy}</Glossy></li>
              <li><span className="text-bear">{t.automationPage.drawdownBreaker}</span> <Glossy>{t.automationPage.autoSellLi4Glossy}</Glossy></li>
            </ol>
            <p className="mt-2">
              {t.automationPage.noIndependentSignalP1} <span className="text-zinc-300">{t.automationPage.forceCloseAllLabel}</span> {t.automationPage.noIndependentSignalP2}
            </p>
          </div>
        </div>
      </Section>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <Section title={t.automationPage.accountTitle}>
          {risk === null ? <Spinner /> : !account ? <Empty text={t.automationPage.brokerNotConfigured} /> : (
            <div className="overflow-x-auto">
              <table className="ttable">
                <tbody>
                  <tr><td className="text-zinc-500">{t.automationPage.modeLabel}</td>
                      <td className={`num ${account.paper ? "text-caution" : "text-bear"}`}>
                        {account.paper ? t.automationPage.paperLabel : t.automationPage.liveLabel}</td></tr>
                  <tr><td className="text-zinc-500">{t.automationPage.equityLabel}</td><td className="num">{fmt(account.equity)}</td></tr>
                  <tr><td className="text-zinc-500">{t.automationPage.cashLabel}</td><td className="num">{fmt(account.cash)}</td></tr>
                  <tr><td className="text-zinc-500"><Glossy>{t.automationPage.buyingPowerLabel}</Glossy></td><td className="num">{fmt(account.buying_power)}</td></tr>
                  <tr><td className="text-zinc-500"><Glossy>{t.automationPage.dailyPnlLabel}</Glossy></td>
                      <td className="num"><Pnl value={risk?.daily_pnl_pct ?? null} suffix="%" /></td></tr>
                </tbody>
              </table>
            </div>
          )}
          <AsOfFooter iso={riskAsOf}
            title={t.automationPage.liveBrokerQueryFooter} />
        </Section>

        <Section title={t.automationPage.riskLimitsTitle}>
          {!risk ? <Spinner /> : (
            <div className="overflow-x-auto">
              <table className="ttable">
                <tbody>
                  {Object.entries(risk.limits).map(([key, value]) => (
                    <tr key={key}>
                      <td className="text-zinc-500">{t.automationPage.riskLimitLabels[key] ?? humanize(key)}</td>
                      <td className="num tabular-nums">{formatMetricValue(key, value)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Section>

        <Section title={t.automationPage.manualOverrideTitle}>
          <div className="space-y-2 text-xs text-zinc-400">
            <p>{t.automationPage.closeAllPrefix}
              <span className="mx-1 font-mono text-red-300">CLOSE ALL</span>{t.automationPage.closeAllToArm}</p>
            <input className="input w-full" placeholder="CLOSE ALL"
                   value={confirmText} onChange={(e) => setConfirmText(e.target.value)} />
            <button className="btn-danger w-full" disabled={busy || confirmText !== "CLOSE ALL"}
                    onClick={doCloseAll}>
              <XCircle size={14} aria-hidden="true" />{t.automationPage.forceCloseAllButton}
            </button>
          </div>
        </Section>
      </div>

      <Section title={t.automationPage.ordersByStrategyTitle}>
        {orders === null ? <Spinner /> :
          byStrategy.size === 0 ? <Empty text={t.automationPage.noOrders} /> : (
          <div className="space-y-3">
            {[...byStrategy.entries()].map(([name, rows]) => (
              <div key={name}>
                <div className="mb-1 text-[11px] font-semibold uppercase tracking-widest text-zinc-400">
                  {t.automationPage.strategyGroupLabels[name] ?? t.backtesterPage.strategyLabels[name] ?? humanize(name)} <span className="text-zinc-600">({rows.length})</span>
                </div>
                <div className="overflow-x-auto">
                  <table className="ttable">
                    <thead>
                      <tr><th>{t.automationPage.timeEtCol}</th><th>{t.automationPage.symbolCol}</th>
                          <th>{t.automationPage.sideCol}</th><th className="num"><Glossy>{t.automationPage.qtyCol}</Glossy></th>
                          <th className="num">{t.automationPage.filledCol}</th><th className="num">{t.automationPage.avgFillCol}</th>
                          <th className="num">{t.automationPage.statusCol}</th><th className="num">{t.automationPage.sourceCol}</th>
                          <th className="num">{t.automationPage.modeCol}</th></tr>
                    </thead>
                    <tbody>
                      {rows.slice(0, 20).map((o) => (
                        <tr key={o.broker_order_id}>
                          <td>{formatMarketDateTime(o.submitted_at)}</td>
                          <td>{o.symbol}</td>
                          <td className={o.side === "buy" ? "text-bull" : "text-bear"}>{t.tradePage.sideLabels[o.side] ?? o.side}</td>
                          <td className="num">{fmt(o.qty, 0)}</td>
                          <td className="num">{fmt(o.filled_qty, 0)}</td>
                          <td className="num">{fmt(o.filled_avg_price)}</td>
                          <td className="text-right">{t.tradePage.orderStatusLabels[o.status] ?? humanize(o.status)}</td>
                          <td className={`text-right ${o.source === "automation" ? "text-caution" : ""}`}>
                            {o.source === "automation" ? t.automationPage.automationSourceLabel : t.automationPage.manualSourceLabel}
                          </td>
                          <td className="text-right">{o.paper ? t.automationPage.paperColLabel : <span className="text-bear">{t.automationPage.liveColLabel}</span>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ))}
          </div>
        )}
        <AsOfFooter iso={ordersAsOf}
          title={t.automationPage.liveBrokerQueryFooter} />
      </Section>

      <ModuleGuide id="automation" />
    </div>
  );
}
