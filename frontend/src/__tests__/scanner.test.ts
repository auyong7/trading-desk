import { describe, expect, it } from "vitest";
import { PERCENTILE_TEMPLATES, SCAN_TEMPLATES, applyTemplate } from "../lib/scanTemplates";

describe("scan templates", () => {
  it("ships the pre-built templates", () => {
    expect(Object.keys(SCAN_TEMPLATES).length).toBeGreaterThanOrEqual(4);
    expect(SCAN_TEMPLATES["High-Score Momentum"].minScore).toBe(75);
  });

  it("rank tiers partition the top 100 and cap each list at its tier size", () => {
    const tiers = Object.values(PERCENTILE_TEMPLATES).sort((a, b) => a.minRank! - b.minRank!);
    expect(tiers[0].minRank).toBe(1);
    expect(tiers[tiers.length - 1].maxRank).toBe(100);
    for (let i = 1; i < tiers.length; i++) expect(tiers[i].minRank).toBe(tiers[i - 1].maxRank! + 1);
    for (const t of tiers) expect(t.limit).toBe(t.maxRank! - t.minRank! + 1);
    expect(PERCENTILE_TEMPLATES["Top 10%"].limit).toBe(10);
  });

  it("applyTemplate returns a copy, not the shared object", () => {
    const a = applyTemplate("High-Score Momentum");
    a.minScore = 1;
    expect(SCAN_TEMPLATES["High-Score Momentum"].minScore).toBe(75);
  });

  it("applyTemplate resolves percentile template names", () => {
    expect(applyTemplate("Top 10%")).toEqual(PERCENTILE_TEMPLATES["Top 10%"]);
  });

  it("falls back to the momentum template for unknown names", () => {
    expect(applyTemplate("nope")).toEqual(SCAN_TEMPLATES["High-Score Momentum"]);
  });

  it("template ranges are valid score windows", () => {
    for (const t of Object.values(SCAN_TEMPLATES)) {
      expect(t.minScore).toBeGreaterThanOrEqual(0);
      expect(t.maxScore).toBeLessThanOrEqual(100);
      expect(t.minScore).toBeLessThanOrEqual(t.maxScore);
    }
  });
});
