import { act, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import EasyMode from "../pages/EasyMode";
import { useWatchlists } from "../stores/watchlist";

vi.mock("../hooks/useQuotes", () => ({ useQuotes: () => ({}) }));
vi.mock("../api/client", () => ({
  api: {
    get: vi.fn().mockRejectedValue(new Error("no price history in this test")),
    post: vi.fn().mockResolvedValue(undefined),
    del: vi.fn().mockResolvedValue(undefined),
  },
  isAbortError: () => false,
}));

/**
 * Regression coverage for the exact bug fixed twice in one session
 * (dbb3060, 01bff46): Easy Mode used to keep its own store (easylist.ts)
 * that only learned about symbols added through its own UI, so a mutation
 * made on the Watchlist page — or the initial backend load() — never showed
 * up here. Easy Mode now reads stores/watchlist.ts directly, so any change
 * to the shared store, from anywhere, must be reflected without touching
 * Easy Mode's own UI at all.
 */
describe("EasyMode — shared watchlist sync", () => {
  beforeEach(() => {
    useWatchlists.setState({ lists: { Default: ["SPY"] }, active: "Default", loaded: true });
  });

  // Each stock tile's ticker is rendered as a Link to /stocks/<sym>; querying
  // by that role (rather than plain text) avoids false matches against the
  // page header's own ticker examples ("AAPL is Apple", "TSLA is Tesla", ...).
  const tile = (sym: string) => screen.queryByRole("link", { name: sym });

  it("shows a symbol added to the watchlist from elsewhere, with no interaction on this page", async () => {
    render(<EasyMode />, { wrapper: MemoryRouter });
    await waitFor(() => expect(tile("SPY")).toBeInTheDocument());
    expect(tile("NVDA")).not.toBeInTheDocument();

    // Simulate the mutation happening on another page (or a server-driven
    // load()) — not via any control on this component.
    act(() => useWatchlists.getState().addSymbol("NVDA"));

    await waitFor(() => expect(tile("NVDA")).toBeInTheDocument());
  });

  it("drops a symbol removed elsewhere without any interaction on this page", async () => {
    useWatchlists.setState({ lists: { Default: ["SPY", "AAPL"] }, active: "Default", loaded: true });
    render(<EasyMode />, { wrapper: MemoryRouter });
    await waitFor(() => expect(tile("AAPL")).toBeInTheDocument());

    act(() => useWatchlists.getState().removeSymbol("AAPL"));

    expect(tile("AAPL")).not.toBeInTheDocument();
  });

  it("reflects a switch to a different watchlist made elsewhere", async () => {
    useWatchlists.setState({
      lists: { Default: ["SPY"], Tech: ["NVDA", "AMD"] }, active: "Default", loaded: true,
    });
    render(<EasyMode />, { wrapper: MemoryRouter });
    await waitFor(() => expect(tile("SPY")).toBeInTheDocument());

    act(() => useWatchlists.getState().setActive("Tech"));

    expect(tile("SPY")).not.toBeInTheDocument();
    await waitFor(() => expect(tile("NVDA")).toBeInTheDocument());
    expect(tile("AMD")).toBeInTheDocument();
  });
});

/**
 * Regression coverage for the on-demand-backfill UX fix: GET /data/ohlcv
 * used to block the whole request on a live Polygon fetch; it now returns
 * immediately with `backfilling: true` and whatever's in the DB (possibly
 * nothing), and the frontend polls until real data lands — no manual page
 * refresh needed.
 */
describe("EasyMode — on-demand backfill polling", () => {
  const mockGet = vi.mocked(api.get);

  beforeEach(() => {
    vi.useFakeTimers();
    useWatchlists.setState({ lists: { Default: ["NEWCO"] }, active: "Default", loaded: true });
    mockGet.mockReset();
  });

  afterEach(() => {
    vi.useRealTimers();
    mockGet.mockReset();
    mockGet.mockRejectedValue(new Error("no price history in this test"));
  });

  it("fills in the card once the background backfill lands, with no interaction on this page", async () => {
    const candles = Array.from({ length: 15 }, (_, i) => ({
      time: `2026-01-${i + 1}`, open: 10, high: 11, low: 9, close: 10 + i, volume: 100, vwap: 10,
    }));
    mockGet
      .mockResolvedValueOnce({ symbol: "NEWCO", timeframe: "1d", count: 0, candles: [], backfilling: true })
      .mockResolvedValueOnce({ symbol: "NEWCO", timeframe: "1d", count: 15, candles, backfilling: false });

    await act(async () => { render(<EasyMode />, { wrapper: MemoryRouter }); });
    expect(mockGet).toHaveBeenCalledTimes(1);
    // still waiting on the backend's backfill — must not show the terminal
    // "couldn't find price history" error while that's in flight
    expect(screen.queryByText(/We couldn't find price history/)).not.toBeInTheDocument();

    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });

    expect(mockGet).toHaveBeenCalledTimes(2);
    expect(screen.queryByText(/We couldn't find price history/)).not.toBeInTheDocument();
    expect(screen.getByText(/Current price/)).toBeInTheDocument();
  });

  it("keeps polling past an already-computable partial history while backfilling is still true", async () => {
    const mk = (n: number, lastClose: number) => Array.from({ length: n }, (_, i) => ({
      time: `2026-01-${String(i + 1).padStart(2, "0")}`,
      open: 10, high: 11, low: 9,
      close: i === n - 1 ? lastClose : 10 + i,
      volume: 100, vwap: 10,
    }));
    // 12 rows already clears levels.ts's MIN_CANDLES (10), so computeLevels
    // succeeds on this alone — the bug this guards is treating that success
    // as "done" even though the backend is still backfilling more history.
    const partial = mk(12, 24);
    const full = mk(40, 99);
    mockGet
      .mockResolvedValueOnce({ symbol: "NEWCO", timeframe: "1d", count: 12, candles: partial, backfilling: true })
      .mockResolvedValueOnce({ symbol: "NEWCO", timeframe: "1d", count: 40, candles: full, backfilling: false });

    await act(async () => { render(<EasyMode />, { wrapper: MemoryRouter }); });
    expect(mockGet).toHaveBeenCalledTimes(1);
    expect(screen.getByText("$24.00")).toBeInTheDocument();

    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });

    // Old code stopped polling here because `computed !== null` already,
    // regardless of `r.backfilling` — so this second call, and the updated
    // price, would never happen.
    expect(mockGet).toHaveBeenCalledTimes(2);
    expect(screen.getByText("$99.00")).toBeInTheDocument();
  });

  it("gives up after the poll budget and shows the no-data state instead of spinning forever", async () => {
    mockGet.mockResolvedValue(
      { symbol: "NEWCO", timeframe: "1d", count: 0, candles: [], backfilling: true });

    await act(async () => { render(<EasyMode />, { wrapper: MemoryRouter }); });
    expect(mockGet).toHaveBeenCalledTimes(1);

    const MAX_POLL_ATTEMPTS = 40;
    for (let i = 0; i < MAX_POLL_ATTEMPTS; i++) {
      await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    }

    expect(mockGet).toHaveBeenCalledTimes(MAX_POLL_ATTEMPTS);
    expect(screen.getByText(/We couldn't find price history/)).toBeInTheDocument();
  });
});
