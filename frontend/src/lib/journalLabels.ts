import { humanize } from "../components/ui";
import type { Dict } from "../i18n";

export interface EdgeFinding {
  type: "edge" | "leak";
  dimension: string;
  bucket: string;
  num_trades: number;
  win_rate_pct: number;
  base_win_rate_pct: number;
  expectancy: number;
  finding: string;
}

/** Display name for one bucket of a journal dimension (backend journal/analytics.py). */
export function journalBucketLabel(dict: Dict, dimension: string, bucket: string): string {
  if (dimension === "symbol") return bucket;
  if (dimension === "strategy" && bucket === "unknown") return dict.automationPage.manualSourceLabel;
  return dict.journalPage.bucketLabels[bucket]
    ?? dict.scannerPage.regimeLabels[bucket]
    ?? dict.backtesterPage.strategyLabels[bucket]
    ?? humanize(bucket);
}

export function edgeFindingText(dict: Dict, f: EdgeFinding): string {
  const t = dict.journalPage;
  return t.edgeFinding(f, t.dimensionLabels[f.dimension] ?? humanize(f.dimension),
                       journalBucketLabel(dict, f.dimension, f.bucket));
}
