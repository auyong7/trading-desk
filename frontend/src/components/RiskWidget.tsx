import { useEffect, useState } from "react";
import { api } from "../api/client";
import { AsOfFooter } from "../lib/asOf";
import { Empty, formatMetricValue, Section, Spinner } from "./ui";
import { Glossy } from "./Glossy";
import { useT } from "../i18n";

interface MetricEntry {
  value: number | null;
  threshold?: number;
  breached?: boolean;
  note?: string;
}
interface RiskSnapshotResponse {
  broker?: string;
  detail?: string;
  metrics: Record<string, MetricEntry> | null;
  halted: string | null;
  equity?: number;
  computed_at?: string;
}

const METRIC_KEYS = [
  "var_95_pct", "cvar_95_pct", "cvar_var_ratio", "portfolio_beta", "drawdown_pct",
  "sector_concentration_pct", "avg_correlation", "liquidity_risk_pct", "earnings_exposure_pct",
];

/** §10.1 risk metric grid — embeds in the Overview dashboard. */
export default function RiskWidget() {
  const dict = useT();
  const t = dict.riskWidget;
  const [snapshot, setSnapshot] = useState<RiskSnapshotResponse | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const load = () => {
      api.get<RiskSnapshotResponse>("/risk/metrics")
        .then(setSnapshot)
        .catch(() => setFailed(true));
    };
    load();
    const id = setInterval(load, 60 * 60 * 1000);
    return () => clearInterval(id);
  }, []);

  return (
    <Section title={t.title}>
      {failed && <Empty text={t.snapshotUnavailable} />}
      {!snapshot && !failed && <Spinner />}
      {snapshot && snapshot.metrics === null && (
        <Empty text={snapshot.detail ?? t.brokerNotConfigured} />
      )}
      {snapshot?.halted && (
        <div className="mb-2 rounded border border-red-800 bg-red-950/50 p-2 text-xs font-semibold text-red-300">
          {dict.automationPage.haltedPrefix} {snapshot.halted}
        </div>
      )}
      {snapshot?.metrics && (
        <div className="grid grid-cols-3 gap-2 md:grid-cols-5 xl:grid-cols-9">
          {METRIC_KEYS.map((key) => {
            const m = snapshot.metrics![key];
            if (!m) return null;
            return (
              <div key={key}
                className={`rounded border p-2 ${
                  m.breached ? "border-red-800 bg-red-950/40" : "border-zinc-800 bg-zinc-900/40"
                }`}
                title={m.note ?? ""}>
                <div className="text-[9px] uppercase tracking-wider text-zinc-500"><Glossy>{t.metricLabels[key]}</Glossy></div>
                <div className={`text-sm font-semibold tabular-nums ${
                  m.breached ? "text-bear" : "text-zinc-100"
                }`}>
                  {m.value === null || m.value === undefined ? "—" : formatMetricValue(key, m.value)}
                  {m.breached && " ⚠"}
                </div>
                {m.threshold !== undefined && (
                  <div className="text-[9px] text-zinc-600">{t.limitPrefix} {formatMetricValue(key, m.threshold)}</div>
                )}
              </div>
            );
          })}
        </div>
      )}
      <AsOfFooter iso={snapshot?.computed_at}
        title={dict.automationPage.liveBrokerQueryFooter} />
    </Section>
  );
}
