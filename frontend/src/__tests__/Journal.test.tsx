import { act, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "../api/client";
import Journal from "../pages/Journal";

vi.mock("../api/client", async () => {
  const actual = await vi.importActual<typeof import("../api/client")>("../api/client");
  return { ...actual, api: { get: vi.fn(), post: vi.fn(), del: vi.fn(), put: vi.fn() } };
});

const mockGet = vi.mocked(api.get);
const trade = (id: number, symbol: string) => ({
  id, symbol, strategy: null, exit_reason: null, quantity: 1, entry_date: "2026-12-22T15:00:00Z",
  entry_price: 1, exit_date: "2026-12-23T15:00:00Z", exit_price: 2, realized_pnl: 1, pnl_pct: 100,
  holding_days: 1, entry_score: null, market_regime: null, cap_tier: null, paper: true,
  post_mortem: null,
});
let trades = [trade(1, "AAPL")];
const summaryCalls = () => mockGet.mock.calls.filter(([p]) => p.startsWith("/analytics/summary")).length;
const minute = () => act(() => vi.advanceTimersByTimeAsync(60_000));

beforeEach(() => {
  vi.useFakeTimers();
  trades = [trade(1, "AAPL")];
  mockGet.mockImplementation((path: string) =>
    path.startsWith("/analytics/trades") ? Promise.resolve({ trades }) : Promise.reject(new Error("n/a")));
});
afterEach(() => {
  vi.useRealTimers();
  mockGet.mockReset();
});

it("shows newly journaled trades without a page refresh, and reloads only on a change", async () => {
  render(<Journal />, { wrapper: MemoryRouter });
  await act(() => vi.advanceTimersByTimeAsync(0));
  expect(screen.getByText("AAPL")).toBeInTheDocument();
  const before = summaryCalls();

  await minute();
  expect(summaryCalls()).toBe(before);

  trades = [trade(2, "ASST"), ...trades];
  await minute();
  expect(screen.getByText("ASST")).toBeInTheDocument();
  expect(summaryCalls()).toBeGreaterThan(before);
});
