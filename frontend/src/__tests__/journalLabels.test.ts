import { afterEach, expect, it } from "vitest";
import { getT } from "../i18n";
import { edgeFindingText, journalBucketLabel } from "../lib/journalLabels";
import { useUi } from "../stores/ui";

const winRate = {
  type: "leak" as const, dimension: "cap_tier", bucket: "large_cap", num_trades: 6,
  win_rate_pct: 0, base_win_rate_pct: 23.53, expectancy: -411.5,
  finding: "0% win rate in cap_tier=large_cap vs 24% baseline over 6 trades — investigate or avoid",
};
const negative = {
  type: "leak" as const, dimension: "entry_session", bucket: "afternoon", num_trades: 17,
  win_rate_pct: 23.53, base_win_rate_pct: 23.53, expectancy: -31.64,
  finding: "Negative expectancy ($-31.64/trade) in entry_session=afternoon over 17 trades",
};

afterEach(() => useUi.setState({ language: "en" }));

it("translates journal buckets in Chinese", () => {
  useUi.setState({ language: "zh-TW" });
  const label = (d: string, b: string) => journalBucketLabel(getT(), d, b);
  expect(label("market_regime", "RANGE_BOUND")).toBe("區間盤整");
  expect(label("strategy", "ai_auto_setup")).toBe("AI 自動交易");
  expect(label("strategy", "unknown")).toBe("手動"); // no strategy tag = a manual buy, as in the table
  expect(label("exit_reason", "safety_system")).toBe("安全機制");
  expect(label("exit_reason", "unknown")).toBe("未知");
  expect(label("holding_bucket", "position (>15d)")).toBe("長線（>15天）");
  expect(label("day_of_week", "Wednesday")).toBe("星期三");
  expect(label("sector", "Information Technology")).toBe("科技");
  expect(label("symbol", "ONDS")).toBe("ONDS");
});

it("keeps English bucket labels readable", () => {
  expect(journalBucketLabel(getT(), "strategy", "ai_auto_setup")).toBe("AI Auto Setup");
  expect(journalBucketLabel(getT(), "market_regime", "RANGE_BOUND")).toBe("Range Bound");
  expect(journalBucketLabel(getT(), "exit_reason", "safety_system")).toBe("Safety System");
});

it("writes edge findings in Chinese", () => {
  useUi.setState({ language: "zh-TW" });
  expect(edgeFindingText(getT(), winRate)).toBe(
    "市值級距「大型股」：勝率 0%，整體為 24%（共 6 筆交易）— 建議檢討或避開");
  expect(edgeFindingText(getT(), { ...winRate, type: "edge", bucket: "mega_cap", win_rate_pct: 40, num_trades: 10 })).toBe(
    "市值級距「超大型股」：勝率 40%，整體為 24%（共 10 筆交易）— 可考慮加強");
  expect(edgeFindingText(getT(), negative)).toBe(
    "進場時段「下午」：期望值為負，平均每筆虧損 $31.64（共 17 筆交易）");
});

it("shows the server's sentence in English", () => {
  expect(edgeFindingText(getT(), winRate)).toBe(winRate.finding);
});
