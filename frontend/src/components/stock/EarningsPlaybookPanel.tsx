import { useEffect, useState } from "react";
import { Loader2, Sparkles } from "lucide-react";
import { api, errorText } from "../../api/client";
import { EarningsPlaybookResponse } from "../../api/types";
import { Empty, ErrorNote, Section } from "../ui";
import { Markdown } from "../Markdown";
import { AsOfFooter } from "../../lib/asOf";
import { newerAi } from "../../lib/aiGeneration";
import { useT } from "../../i18n";

export default function EarningsPlaybookPanel({ sym }: { sym: string }) {
  const dict = useT();
  const t = dict.stockDetailPage;
  const [playbook, setPlaybook] = useState<EarningsPlaybookResponse | null>(null);
  const [playbookError, setPlaybookError] = useState<string | null>(null);
  const [playbookBusy, setPlaybookBusy] = useState(false);

  // Show the latest stored playbook (any day) on load — a read, never a
  // generation. Quiet on failure: the empty state + Generate still work.
  useEffect(() => {
    let live = true;
    api.get<EarningsPlaybookResponse>(`/ai/earnings-playbook/${encodeURIComponent(sym)}`)
      .then((r) => { if (live) setPlaybook((prev) => newerAi(prev, r)); })
      .catch(() => undefined);
    return () => { live = false; };
  }, [sym]);

  const generatePlaybook = async () => {
    setPlaybookBusy(true);
    setPlaybookError(null);
    try {
      setPlaybook(await api.post<EarningsPlaybookResponse>("/ai/earnings-playbook", { symbol: sym }));
    } catch (e) {
      setPlaybookError(errorText(e));
    } finally {
      setPlaybookBusy(false);
    }
  };

  return (
    <Section title={t.aiEarningsPlaybookTitle}
      right={
        <button className="btn-primary" onClick={generatePlaybook} disabled={playbookBusy || !!playbook?.generated_today}>
          {playbookBusy
            ? <Loader2 size={14} aria-hidden="true" className="animate-spin" />
            : <Sparkles size={14} aria-hidden="true" />}
          {playbookBusy ? dict.portfolioPage.analyzing : playbook?.generated_today ? t.generatedToday : t.generate}
        </button>
      }>
      {playbookError && <ErrorNote text={playbookError} />}
      {!playbook?.playbook && !playbookError && <Empty text={t.earningsPlaybookEmptyState} />}
      {playbook?.playbook && (
        <div className="space-y-2 text-xs">
          <Markdown>{playbook.playbook}</Markdown>
          <AsOfFooter iso={playbook.generated_at} />
        </div>
      )}
    </Section>
  );
}
