import { useEffect, useState } from "react";
import { Loader2, Sparkles } from "lucide-react";
import { api, errorText } from "../../api/client";
import { TradeSetupResponse } from "../../api/types";
import { Empty, ErrorNote, ScoreBadge, Section, fmt } from "../ui";
import { AsOfFooter } from "../../lib/asOf";
import { newerAi } from "../../lib/aiGeneration";
import { useT } from "../../i18n";

export default function AiTradeSetupPanel({ sym }: { sym: string }) {
  const dict = useT();
  const t = dict.stockDetailPage;
  const [setup, setSetup] = useState<TradeSetupResponse | null>(null);
  const [setupError, setSetupError] = useState<string | null>(null);
  const [setupBusy, setSetupBusy] = useState(false);

  // Show the latest stored setup (any day) on load — a read, never a
  // generation. Quiet on failure: the empty state + Generate still work.
  useEffect(() => {
    let live = true;
    api.get<TradeSetupResponse>(`/ai/trade-setup/${encodeURIComponent(sym)}`)
      .then((r) => { if (live) setSetup((prev) => newerAi(prev, r)); })
      .catch(() => undefined);
    return () => { live = false; };
  }, [sym]);

  const generateSetup = async () => {
    setSetupBusy(true);
    setSetupError(null);
    try {
      setSetup(await api.post<TradeSetupResponse>("/ai/trade-setup", { symbol: sym }));
    } catch (e) {
      setSetupError(errorText(e));
    } finally {
      setSetupBusy(false);
    }
  };

  return (
    <Section title={t.aiTradeSetupTitle}
      right={
        <button className="btn-primary" onClick={generateSetup} disabled={setupBusy || !!setup?.generated_today}>
          {setupBusy
            ? <Loader2 size={14} aria-hidden="true" className="animate-spin" />
            : <Sparkles size={14} aria-hidden="true" />}
          {setupBusy ? dict.portfolioPage.analyzing : setup?.generated_today ? t.generatedToday : t.generate}
        </button>
      }>
      {setupError && <ErrorNote text={setupError} />}
      {!setup?.setup && !setupError && <Empty text={t.setupEmptyState} />}
      {setup?.setup && (
        <div className="space-y-2 text-xs">
          <p className="text-zinc-300">{setup.setup.thesis}</p>
          <div className="grid grid-cols-2 gap-x-6 gap-y-1 md:grid-cols-4">
            <div>{t.entryLabel} <span className="tabular-nums text-zinc-200">{fmt(setup.setup.entry_low)} – {fmt(setup.setup.entry_high)}</span></div>
            <div>{t.targetLabel} <span className="tabular-nums text-bull">{fmt(setup.setup.target_primary)}</span>
              {setup.setup.target_stretch ? <span className="text-zinc-500"> / {fmt(setup.setup.target_stretch)}</span> : null}</div>
            <div>{t.stopLabel} <span className="tabular-nums text-bear">{fmt(setup.setup.stop_loss)}</span></div>
            <div>{t.rrLabel} <span className="tabular-nums">{fmt(setup.setup.risk_reward, 1)}</span></div>
            <div>{t.confidenceLabel} <ScoreBadge score={
              setup.setup.confidence === "High" ? 80 : setup.setup.confidence === "Medium" ? 55 : 25} />
              <span className="ml-1">{setup.setup.confidence}</span></div>
            {setup.setup.position_size_pct != null && (
              <div>{t.sizeLabel} <span className="tabular-nums">{setup.setup.position_size_pct}%</span></div>
            )}
            {setup.setup.options_strategy && setup.setup.options_strategy !== "none" && (
              <div className="col-span-2">{t.optionsLabel} {setup.setup.options_strategy}</div>
            )}
          </div>
          <div>
            <div className="text-[10px] uppercase tracking-widest text-zinc-500">{t.keyRisksLabel}</div>
            <ul className="ml-4 list-disc text-zinc-400">
              {setup.setup.key_risks.map((r, i) => <li key={i}>{r}</li>)}
            </ul>
          </div>
          <AsOfFooter iso={setup.generated_at} />
        </div>
      )}
    </Section>
  );
}
