import { useState } from "react";
import { SentimentResponse } from "../../api/types";
import { Empty, Pnl, Section, Spinner } from "../ui";
import { AsOfFooter, formatMarketDateTime } from "../../lib/asOf";
import { useT } from "../../i18n";

export default function SentimentPanel({ sentiment }: { sentiment: SentimentResponse | null }) {
  const dict = useT();
  const t = dict.stockDetailPage;
  const [sentimentFilter, setSentimentFilter] = useState<string>("all");
  return (
    <Section title={t.sentimentTitle}
      right={
        sentiment && sentiment.points.length > 0 ? (
          <div className="flex flex-wrap gap-1">
            {["all", ...Array.from(new Set(sentiment.points.map((p) => p.source)))].map((src) => (
              <button
                key={src}
                className={src === sentimentFilter ? "btn-primary" : "btn-secondary"}
                onClick={() => setSentimentFilter(src)}
              >
                {src === "all" ? t.allLabel : t.sentimentSourceLabels[src] ?? src}
              </button>
            ))}
          </div>
        ) : undefined
      }>
      {(() => {
        if (sentiment === null) return <Spinner />;
        const filtered = sentiment.points.filter(
          (p) => sentimentFilter === "all" || p.source === sentimentFilter);
        if (sentiment.points.length === 0) {
          return <Empty text={t.noSentimentRows} />;
        }
        if (filtered.length === 0) {
          return <Empty text={t.noRowsForSource} />;
        }
        const rows = filtered.slice(-60).reverse();
        return (
        <>
          <div className="mt-2 hidden max-h-64 overflow-y-auto md:block">
            <table className="ttable table-fixed">
              <thead>
                <tr>
                  <th className="w-28">{dict.automationPage.timeEtCol}</th><th className="w-16 num">{dict.automationPage.sourceCol}</th>
                  <th className="w-14 num">{t.scoreCol}</th><th className="w-10 num">{t.volCol}</th><th>{t.headlineCol}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((p, i) => (
                  <tr key={i}>
                    <td className="whitespace-nowrap">{formatMarketDateTime(p.time)}</td>
                    <td className="num">{t.sentimentSourceLabels[p.source] ?? p.source}</td>
                    <td className="num"><Pnl value={p.score !== null ? (p.score - 0.5) * 2 : null} /></td>
                    <td className="num">{p.volume ?? "—"}</td>
                    <td className="truncate" title={p.raw_text ?? undefined}>
                      {p.raw_text && p.source_url ? (
                        <a href={p.source_url} target="_blank" rel="noopener noreferrer">
                          {p.raw_text}
                        </a>
                      ) : (
                        p.raw_text ?? "—"
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {/* Below md: a fixed-column table forces horizontal scroll or
              clips the headline — a stacked card per row keeps every
              field (including the full headline) readable in place. */}
          <div className="mt-2 max-h-64 space-y-2 overflow-y-auto md:hidden">
            {rows.map((p, i) => (
              <div key={i} className="rounded border border-zinc-800 p-2 text-xs">
                <div className="flex items-center justify-between gap-2 text-zinc-500">
                  <span className="whitespace-nowrap">{formatMarketDateTime(p.time)}</span>
                  <span>{t.sentimentSourceLabels[p.source] ?? p.source}</span>
                </div>
                <div className="mt-1 flex items-center gap-3">
                  <Pnl value={p.score !== null ? (p.score - 0.5) * 2 : null} />
                  <span className="text-zinc-500">{t.volCol}: {p.volume ?? "—"}</span>
                </div>
                <div className="mt-1 text-zinc-300">
                  {p.raw_text && p.source_url ? (
                    <a href={p.source_url} target="_blank" rel="noopener noreferrer">
                      {p.raw_text}
                    </a>
                  ) : (
                    p.raw_text ?? "—"
                  )}
                </div>
              </div>
            ))}
          </div>
        </>
        );
      })()}
      <AsOfFooter iso={sentiment?.points.filter(
        (p) => sentimentFilter === "all" || p.source === sentimentFilter).at(-1)?.time} />
    </Section>
  );
}
