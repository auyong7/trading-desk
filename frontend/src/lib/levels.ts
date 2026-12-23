/**
 * Beginner-friendly price levels from daily candles.
 *
 * Uses the classic pivot-point formula over the last month (~20 sessions):
 *   P (pivot)   = (H + L + C) / 3     where H/L are the period high/low, C the last close
 *   support     = 2P − H              ("floor")
 *   resistance  = 2P − L              ("ceiling")
 *   target      = P + (H − L)         (range projection above the ceiling)
 *
 * Chosen because it is a real, textbook method that is trivial to explain and
 * guarantees the ordering support ≤ close ≤ resistance ≤ target, which keeps
 * the visual range bar coherent.
 */

export interface LevelCandle {
  high: number | null;
  low: number | null;
  close: number | null;
}

export interface Levels {
  price: number; // last close
  changePct: number | null; // vs. prior close
  monthChangePct: number; // vs. ~20 sessions ago
  support: number;
  resistance: number;
  target: number;
  trend: "up" | "down" | "flat";
}

const WINDOW = 20; // ~1 month of trading days
const MIN_CANDLES = 10;

export function computeLevels(candles: LevelCandle[]): Levels | null {
  const valid = candles.filter(
    (c): c is { high: number; low: number; close: number } =>
      c.high !== null && c.low !== null && c.close !== null,
  );
  if (valid.length < MIN_CANDLES) return null;

  const recent = valid.slice(-WINDOW);
  const high = Math.max(...recent.map((c) => c.high));
  const low = Math.min(...recent.map((c) => c.low));
  const close = recent[recent.length - 1].close;

  const pivot = (high + low + close) / 3;
  const support = 2 * pivot - high;
  const resistance = 2 * pivot - low;
  const target = pivot + (high - low);

  const prevClose = valid.length >= 2 ? valid[valid.length - 2].close : null;
  const changePct = prevClose ? ((close - prevClose) / prevClose) * 100 : null;

  const monthAgoClose = valid[Math.max(0, valid.length - 1 - WINDOW)].close;
  const monthChangePct = monthAgoClose
    ? ((close - monthAgoClose) / monthAgoClose) * 100
    : 0;

  const trend: Levels["trend"] =
    monthChangePct > 2 ? "up" : monthChangePct < -2 ? "down" : "flat";

  return { price: close, changePct, monthChangePct, support, resistance, target, trend };
}
