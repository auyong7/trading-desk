import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { useBrokerState } from "../hooks/useBrokerState";

let orders: unknown[] = [];
const calls = (prefix: string) =>
  vi.mocked(api.get).mock.calls.filter(([url]) => String(url).startsWith(prefix)).length;

describe("useBrokerState order polling", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(api, "get").mockImplementation((url: string) => {
      if (url.startsWith("/execution/orders")) return Promise.resolve({ orders });
      if (url.startsWith("/execution/positions")) return Promise.resolve({ positions: [] });
      return Promise.resolve({});
    });
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("polls every 5s while orders are open and stops once the list is empty", async () => {
    orders = [{ broker_order_id: "o1" }];
    renderHook(() => useBrokerState());
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(calls("/execution/orders")).toBe(1); // initial load only

    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(calls("/execution/orders")).toBe(2);
    expect(calls("/execution/positions")).toBe(2);

    // Order fills: the next poll returns an empty list and polling stops.
    orders = [];
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(calls("/execution/orders")).toBe(3);

    await act(async () => { await vi.advanceTimersByTimeAsync(20000); });
    expect(calls("/execution/orders")).toBe(3);
  });

  it("does not poll when there are no open orders", async () => {
    orders = [];
    renderHook(() => useBrokerState());
    await act(async () => { await vi.advanceTimersByTimeAsync(20000); });
    expect(calls("/execution/orders")).toBe(1);
  });
});
