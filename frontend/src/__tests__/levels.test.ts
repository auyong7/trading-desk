import { describe, expect, it } from "vitest";
import { LevelCandle, computeLevels } from "../lib/levels";

function candle(high: number, low: number, close: number): LevelCandle {
  return { high, low, close };
}

/** n flat candles at the given price. */
function flat(n: number, price: number): LevelCandle[] {
  return Array.from({ length: n }, () => candle(price, price, price));
}

describe("computeLevels", () => {
  it("returns null when there is too little data", () => {
    expect(computeLevels([])).toBeNull();
    expect(computeLevels(flat(9, 100))).toBeNull();
  });

  it("ignores candles with null fields", () => {
    const candles = [
      ...flat(9, 100),
      { high: null, low: null, close: null },
    ];
    expect(computeLevels(candles)).toBeNull();
  });

  it("computes the classic pivot formula over the window", () => {
    // 19 flat candles at 100, then one candle H=110 L=90 C=105
    const candles = [...flat(19, 100), candle(110, 90, 105)];
    const lv = computeLevels(candles)!;
    // P = (110 + 90 + 105) / 3
    const pivot = 305 / 3;
    expect(lv.price).toBe(105);
    expect(lv.support).toBeCloseTo(2 * pivot - 110, 6);
    expect(lv.resistance).toBeCloseTo(2 * pivot - 90, 6);
    expect(lv.target).toBeCloseTo(pivot + 20, 6);
    expect(lv.changePct).toBeCloseTo(5, 6); // 100 → 105
  });

  it("always orders support ≤ close ≤ resistance ≤ target", () => {
    // pseudo-random walk
    let price = 50;
    const candles: LevelCandle[] = [];
    for (let i = 0; i < 120; i++) {
      const drift = Math.sin(i * 1.7) * 3 + Math.cos(i * 0.31) * 2;
      const close = Math.max(1, price + drift);
      candles.push(candle(Math.max(price, close) + 1, Math.min(price, close) - 1, close));
      price = close;
    }
    const lv = computeLevels(candles)!;
    expect(lv.support).toBeLessThanOrEqual(lv.price);
    expect(lv.price).toBeLessThanOrEqual(lv.resistance);
    expect(lv.resistance).toBeLessThanOrEqual(lv.target);
  });

  it("classifies the monthly trend", () => {
    const up = computeLevels(
      Array.from({ length: 30 }, (_, i) => candle(100 + i, 98 + i, 99 + i)),
    )!;
    expect(up.trend).toBe("up");
    expect(up.monthChangePct).toBeGreaterThan(2);

    const down = computeLevels(
      Array.from({ length: 30 }, (_, i) => candle(130 - i, 128 - i, 129 - i)),
    )!;
    expect(down.trend).toBe("down");

    expect(computeLevels(flat(30, 100))!.trend).toBe("flat");
  });
});
