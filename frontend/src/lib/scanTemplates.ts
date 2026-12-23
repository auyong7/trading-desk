export interface ScanFilters {
  minScore: number;
  maxScore: number;
  limit: number;
  minRsi?: number;
  maxRsi?: number;
  macdSignal?: "bullish" | "bearish";
  /** 1-based rank window of tonight's scores (best = 1); when set, the
   * server returns exactly those ranked symbols and minScore/maxScore are
   * display-only (the window's resolved score span, echoed back). */
  minRank?: number;
  maxRank?: number;
}

/** Pre-built scan templates (master plan §5.6) expressed over the screener params. */
export const SCAN_TEMPLATES: Record<string, ScanFilters> = {
  "High-Score Momentum": { minScore: 75, maxScore: 100, limit: 50 },
  "Quality Watch": { minScore: 60, maxScore: 79, limit: 50 },
  "Neutral / Wait": { minScore: 41, maxScore: 59, limit: 50 },
  "Weak / Avoid": { minScore: 0, maxScore: 40, limit: 50 },
};

/** Tiers of tonight's 100 best scores (ranks 1–10, 11–30, 31–70, 71–100) —
 * never empty, unlike the fixed bands above, which can all miss in a weak
 * regime (top score < 75). */
export const PERCENTILE_TEMPLATES: Record<string, ScanFilters> = {
  "Top 10%": { minScore: 0, maxScore: 100, minRank: 1, maxRank: 10, limit: 10 },
  "Next 20%": { minScore: 0, maxScore: 100, minRank: 11, maxRank: 30, limit: 20 },
  "Middle 40%": { minScore: 0, maxScore: 100, minRank: 31, maxRank: 70, limit: 40 },
  "Bottom 30%": { minScore: 0, maxScore: 100, minRank: 71, maxRank: 100, limit: 30 },
};

export function applyTemplate(name: string): ScanFilters {
  return { ...(SCAN_TEMPLATES[name] ?? PERCENTILE_TEMPLATES[name] ?? SCAN_TEMPLATES["High-Score Momentum"]) };
}
