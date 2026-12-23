import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { useSort } from "../hooks/useSort";

interface Row {
  sym: string;
  score: number | null;
}

const ROWS: Row[] = [
  { sym: "AAPL", score: 55 },
  { sym: "NVDA", score: 91 },
  { sym: "TSLA", score: null },
  { sym: "MSFT", score: 70 },
];

describe("useSort", () => {
  it("keeps source order until a column is toggled", () => {
    const { result } = renderHook(() => useSort(ROWS));
    expect(result.current.sorted.map((r) => r.sym)).toEqual(["AAPL", "NVDA", "TSLA", "MSFT"]);
    expect(result.current.sortKey).toBeNull();
  });

  it("sorts descending first, then flips on re-toggle", () => {
    const { result } = renderHook(() => useSort(ROWS));
    act(() => result.current.toggle("sym"));
    expect(result.current.sorted.map((r) => r.sym)).toEqual(["TSLA", "NVDA", "MSFT", "AAPL"]);
    act(() => result.current.toggle("sym"));
    expect(result.current.sorted.map((r) => r.sym)).toEqual(["AAPL", "MSFT", "NVDA", "TSLA"]);
  });

  it("sorts numbers numerically with nulls last in either direction", () => {
    const { result } = renderHook(() => useSort(ROWS));
    act(() => result.current.toggle("score"));
    expect(result.current.sorted.map((r) => r.score)).toEqual([91, 70, 55, null]);
    act(() => result.current.toggle("score"));
    expect(result.current.sorted.map((r) => r.score)).toEqual([55, 70, 91, null]);
  });

  it("switching columns resets direction to descending", () => {
    const { result } = renderHook(() => useSort(ROWS));
    act(() => result.current.toggle("score"));
    act(() => result.current.toggle("score"));
    expect(result.current.dir).toBe("asc");
    act(() => result.current.toggle("sym"));
    expect(result.current.dir).toBe("desc");
    expect(result.current.sortKey).toBe("sym");
  });
});
