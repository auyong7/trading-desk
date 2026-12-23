import { FormEvent, useEffect, useState } from "react";
import { api, ApiError, errorText } from "../api/client";
import { NoobModeConfig, NoobModePnl, NoobModeStatus } from "../api/types";
import ModuleGuide from "../components/ModuleGuide";
import { Empty, ErrorNote, fmt, Pnl, Section, Spinner } from "../components/ui";
import { useT } from "../i18n";
import { formatMarketDateTime } from "../lib/asOf";

type RiskTier = "low" | "medium" | "high";
type Horizon = "day" | "week" | "month";

function pausedUntilIfFuture(pausedUntil: string | null | undefined): string | null {
  return pausedUntil && new Date(pausedUntil).getTime() > Date.now() ? pausedUntil : null;
}

export default function NoobMode() {
  const t = useT();
  const [status, setStatus] = useState<NoobModeStatus | null>(null);
  const [pnl, setPnl] = useState<NoobModePnl | null>(null);
  const [pnlDown, setPnlDown] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [amountInput, setAmountInput] = useState("");
  const [riskTier, setRiskTier] = useState<RiskTier>("medium");
  const [horizon, setHorizon] = useState<Horizon>("day");
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [justSaved, setJustSaved] = useState(false);

  const refresh = () => {
    api.get<NoobModeStatus>("/noob-mode/status")
      .then((s) => {
        setStatus(s);
        setAmountInput(s.amount_usd !== null ? String(s.amount_usd) : "");
        setRiskTier(s.risk_tier ?? "medium");
        setHorizon(s.horizon ?? "day");
      })
      .catch((e) => setError(errorText(e)));
    api.get<NoobModePnl>("/noob-mode/pnl")
      .then(setPnl)
      .catch((e) => {
        setPnl(null);
        if (e instanceof ApiError && e.status === 503) setPnlDown(errorText(e));
        else setError(errorText(e));
      });
  };
  useEffect(refresh, []);

  const [, forceTick] = useState(0);
  useEffect(() => {
    if (!status?.paused_until) return;
    const ms = new Date(status.paused_until).getTime() - Date.now();
    if (ms <= 0) return;
    const id = setTimeout(() => forceTick((t) => t + 1), ms);
    return () => clearTimeout(id);
  }, [status?.paused_until]);

  const doToggleEnabled = async () => {
    if (!status) return;
    setBusy(true);
    try {
      const next = status.enabled
        ? await api.del<{ enabled: boolean }>("/noob-mode/enable")
        : await api.post<{ enabled: boolean }>("/noob-mode/enable");
      setStatus((prev) => (prev ? { ...prev, enabled: next.enabled } : prev));
    } catch (e) { setError(errorText(e)); }
    finally { setBusy(false); }
  };

  const doSaveConfig = async (e: FormEvent) => {
    e.preventDefault();
    setSaveError(null);
    setJustSaved(false);
    setSaving(true);
    try {
      const cfg = await api.put<NoobModeConfig>("/noob-mode/config", {
        amount_usd: Number(amountInput), risk_tier: riskTier, horizon,
      });
      setStatus((prev) => (prev ? {
        ...prev, amount_usd: cfg.amount_usd, risk_tier: cfg.risk_tier,
        horizon: cfg.horizon, paused_until: cfg.paused_until,
      } : prev));
      setJustSaved(true);
    } catch (e) { setSaveError(errorText(e)); }
    finally { setSaving(false); }
  };

  const toggleDisabled = busy || !status || status.amount_usd === null
    || !status.ai_configured || !status.paper_mode;
  const configLocked = status?.has_open_positions ?? false;
  const pausedUntilFuture = pausedUntilIfFuture(status?.paused_until);

  const currentStatusText = !status || status.amount_usd === null
    ? t.noobModePage.currentStatusNotConfigured
    : (status.enabled ? t.noobModePage.currentStatusOn : t.noobModePage.currentStatusOff)(
        `$${fmt(status.amount_usd)}`,
        t.noobModePage.riskTierLabels[status.risk_tier ?? "medium"],
        t.noobModePage.horizonLabels[status.horizon ?? "day"],
      );

  return (
    <div className="space-y-4">
      {error && <ErrorNote text={error} />}
      {pnlDown && <ErrorNote text={`${pnlDown}${t.noobModePage.pnlDownSuffix}`} />}

      <Section title={t.noobModePage.configTitle}>
        {status === null ? <Spinner /> : (
          <>
            {configLocked && (
              <p className="mb-3 text-[11px] text-caution">{t.noobModePage.configLockedNotice}</p>
            )}
            <form className="grid grid-cols-1 gap-3 sm:grid-cols-3" onSubmit={doSaveConfig}>
              <label className="flex flex-col gap-1 text-xs text-zinc-400">
                {t.noobModePage.amountLabel}
                <input
                  type="number" min="1" step="1" className="input" disabled={configLocked}
                  value={amountInput}
                  onChange={(e) => { setAmountInput(e.target.value); setJustSaved(false); }}
                />
              </label>
              <label className="flex flex-col gap-1 text-xs text-zinc-400">
                {t.noobModePage.riskTierLabel}
                <select
                  className="input" value={riskTier} disabled={configLocked}
                  onChange={(e) => { setRiskTier(e.target.value as RiskTier); setJustSaved(false); }}
                >
                  <option value="low">{t.noobModePage.riskTierLabels.low}</option>
                  <option value="medium">{t.noobModePage.riskTierLabels.medium}</option>
                  <option value="high">{t.noobModePage.riskTierLabels.high}</option>
                </select>
              </label>
              <label className="flex flex-col gap-1 text-xs text-zinc-400">
                {t.noobModePage.horizonLabel}
                <select
                  className="input" value={horizon} disabled={configLocked}
                  onChange={(e) => { setHorizon(e.target.value as Horizon); setJustSaved(false); }}
                >
                  <option value="day">{t.noobModePage.horizonLabels.day}</option>
                  <option value="week">{t.noobModePage.horizonLabels.week}</option>
                  <option value="month">{t.noobModePage.horizonLabels.month}</option>
                </select>
              </label>
              {saveError && (
                <div className="sm:col-span-3"><ErrorNote text={saveError} className="my-0" /></div>
              )}
              <div className="sm:col-span-3 flex items-center gap-2">
                <button className="btn-primary" type="submit" disabled={saving || configLocked}>
                  {saving ? t.noobModePage.saving : t.noobModePage.saveButton}
                </button>
                {justSaved && !saving && (
                  <span className="text-[11px] text-emerald-400">{t.noobModePage.saveSuccess}</span>
                )}
              </div>
            </form>
          </>
        )}
      </Section>

      <Section title={t.noobModePage.whatItDoesTitle} right={
        <div className="flex items-center gap-2">
          {status && status.amount_usd === null && (
            <span className="text-[11px] text-caution">{t.noobModePage.noConfigYet}</span>
          )}
          {status && !status.ai_configured && (
            <span className="text-[11px] text-caution">{t.noobModePage.aiNotConfigured}</span>
          )}
          {status && !status.paper_mode && (
            <span className="text-[11px] text-bear">{t.noobModePage.liveModeBlocked}</span>
          )}
          {pausedUntilFuture && (
            <span className="text-[11px] text-caution">
              {t.noobModePage.pausedUntilNotice(formatMarketDateTime(pausedUntilFuture))}
            </span>
          )}
          {status && (
            <span className={`text-[11px] ${status.enabled ? "text-bull" : "text-zinc-500"}`}>
              {t.noobModePage.currentStatusLabel} {currentStatusText}
            </span>
          )}
          <button
            className={status?.enabled ? "btn-danger" : "btn-primary"}
            disabled={toggleDisabled}
            onClick={doToggleEnabled}
          >
            {status === null ? "…" : status.enabled ? t.noobModePage.noobModeTurnOff : t.noobModePage.noobModeTurnOn}
          </button>
        </div>
      }>
        <div className="space-y-2 text-xs leading-relaxed text-zinc-400">
          <p>{t.noobModePage.explainerP1}</p>
          <p>{t.noobModePage.explainerP2}</p>
          <p>{t.noobModePage.explainerP3}</p>
          <p>{t.noobModePage.explainerP4}</p>
          <p>{t.noobModePage.explainerP5}</p>
        </div>
      </Section>

      <Section title={t.noobModePage.dailyPnlTitle}>
        {pnl === null ? (pnlDown ? <Empty text={t.noobModePage.pnlUnavailable} /> : <Spinner />) : (
          <div className="overflow-x-auto">
            <table className="ttable">
              <tbody>
                <tr><td className="text-zinc-500">{t.noobModePage.realizedPnlLabel}</td>
                    <td className="num"><Pnl value={pnl.realized_pnl} /></td></tr>
                <tr><td className="text-zinc-500">{t.noobModePage.unrealizedPnlLabel}</td>
                    <td className="num"><Pnl value={pnl.unrealized_pnl} /></td></tr>
                <tr><td className="text-zinc-500">{t.noobModePage.totalPnlLabel}</td>
                    <td className="num"><Pnl value={pnl.total_pnl} /></td></tr>
              </tbody>
            </table>
          </div>
        )}
      </Section>

      <ModuleGuide id="noobMode" />
    </div>
  );
}
