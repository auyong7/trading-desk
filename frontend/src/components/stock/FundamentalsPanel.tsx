import { FundamentalsResponse } from "../../api/types";
import { Empty, Spinner, fmt } from "../ui";
import { AsOfFooter } from "../../lib/asOf";
import { Section } from "../ui";
import { useT } from "../../i18n";

const FUND_COL_KEYS = [
  "report_date", "eps", "eps_estimate", "eps_beat_pct",
  "gross_margin", "operating_margin", "pe_ratio", "debt_to_equity",
];

function formatFundValue(k: string, v: number | string | null): string {
  if (typeof v !== "number") return v ?? "—";
  if (k.endsWith("_margin")) return `${fmt(v * 100)}%`;
  return `${fmt(v)}${k.endsWith("_pct") ? "%" : ""}`;
}

export default function FundamentalsPanel({ fundamentals }: { fundamentals: FundamentalsResponse | null }) {
  const t = useT().stockDetailPage;
  return (
    <Section title={t.fundamentalsTitle}>
      {fundamentals === null ? (
        <Spinner />
      ) : fundamentals.records.length === 0 ? (
        <Empty text={t.noFundamentals} />
      ) : (
        <>
          <div className="hidden overflow-x-auto md:block">
            <table className="ttable">
              <thead>
                <tr>{FUND_COL_KEYS.map((k) => (
                  <th key={k} className={k === "report_date" ? "" : "num"}>{t.fundCols[k]}</th>
                ))}</tr>
              </thead>
              <tbody>
                {fundamentals.records.map((r, i) => (
                  <tr key={i}>
                    {FUND_COL_KEYS.map((k) => (
                      <td key={k} className={k === "report_date" ? "" : "num"}>
                        {formatFundValue(k, r[k])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {/* Below md: the fixed-column table would either force a
              horizontal scroll or clip columns — a stacked card per
              quarter keeps every field readable without scrolling. */}
          <div className="space-y-2 md:hidden">
            {fundamentals.records.map((r, i) => (
              <div key={i} className="rounded border border-zinc-800 p-2 text-xs">
                <div className="mb-1.5 font-semibold text-zinc-200">
                  {formatFundValue("report_date", r.report_date)}
                </div>
                <dl className="grid grid-cols-2 gap-x-3 gap-y-1">
                  {FUND_COL_KEYS.filter((k) => k !== "report_date").map((k) => (
                    <div key={k} className="flex items-baseline justify-between gap-2">
                      <dt className="text-zinc-500">{t.fundCols[k]}</dt>
                      <dd className="tabular-nums text-zinc-200">{formatFundValue(k, r[k])}</dd>
                    </div>
                  ))}
                </dl>
              </div>
            ))}
          </div>
        </>
      )}
      <AsOfFooter iso={fundamentals?.records[0]?.report_date as string | null | undefined}
        title={t.mostRecentQuarterFooter} />
    </Section>
  );
}
