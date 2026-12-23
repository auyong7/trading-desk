import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import Scanner from "../pages/Scanner";
import { api } from "../api/client";
import { ScreenerResponse } from "../api/types";

vi.mock("../api/client", () => ({
  api: { get: vi.fn() },
  errorText: (e: unknown) => String(e),
}));

const RESULTS: ScreenerResponse = {
  regime: "TRENDING_BULL",
  count: 3, min_score: 71.4, max_score: 82,
  results: [
    { symbol: "TER", score: 76.4, rsi_14: 61.2, macd_hist: 0.42, computed_at: "2026-09-18T00:00:00Z" },
    { symbol: "AAPL", score: 82, rsi_14: 55.8, macd_hist: -0.11, computed_at: "2026-09-18T00:00:00Z" },
    { symbol: "ADCPA", score: 71.4, rsi_14: 50.1, macd_hist: 0.05, computed_at: "2026-09-18T00:00:00Z" },
  ],
};

describe("Scanner — mobile results layout", () => {
  it("keeps the full results table desktop-only, same as the Watchlist page", async () => {
    vi.mocked(api.get).mockResolvedValue(RESULTS);
    render(<Scanner />, { wrapper: MemoryRouter });

    const desktop = await screen.findByTestId("desktop-scanner-results");
    expect(desktop.className.split(/\s+/)).toEqual(expect.arrayContaining(["hidden", "md:grid"]));
  });

  it("keeps 10 or fewer desktop results in the left column only", async () => {
    vi.mocked(api.get).mockResolvedValue(RESULTS);
    render(<Scanner />, { wrapper: MemoryRouter });

    const desktop = await screen.findByTestId("desktop-scanner-results");
    expect(desktop.className.split(/\s+/)).toContain("lg:grid-cols-2");
    expect(within(desktop).getAllByRole("table")).toHaveLength(1);
  });

  it("splits more than 10 desktop results into two tables with continuous ranks", async () => {
    const results = Array.from({ length: 12 }, (_, i) => ({
      symbol: `S${i}`, score: 90 - i, computed_at: "2026-09-18T00:00:00Z",
    }));
    vi.mocked(api.get).mockResolvedValue({ ...RESULTS, count: 12, results });
    render(<Scanner />, { wrapper: MemoryRouter });

    const desktop = await screen.findByTestId("desktop-scanner-results");
    const tables = await within(desktop).findAllByRole("table");
    expect(tables).toHaveLength(2);
    expect(within(tables[0]).getAllByRole("row")).toHaveLength(7); // header + ranks 1-6
    expect(within(tables[1]).getByText("7")).toBeInTheDocument(); // rank continues
  });

  it("shows rank, symbol, and score in a wrapping mobile card list", async () => {
    vi.mocked(api.get).mockResolvedValue(RESULTS);
    render(<Scanner />, { wrapper: MemoryRouter });

    const mobileList = await screen.findByTestId("mobile-scanner-results");
    expect(mobileList.className.split(/\s+/)).toEqual(expect.arrayContaining(["md:hidden"]));
    expect(within(mobileList).getByText("AAPL")).toBeInTheDocument();
    expect(within(mobileList).getByText("TER")).toBeInTheDocument();
    expect(within(mobileList).getByText("82.0")).toBeInTheDocument();
  });

  it("omits the RSI/MACD detail line on mobile when those filters aren't active", async () => {
    vi.mocked(api.get).mockResolvedValue(RESULTS);
    render(<Scanner />, { wrapper: MemoryRouter });

    const mobileList = await screen.findByTestId("mobile-scanner-results");
    expect(within(mobileList).queryByText(/rsi/i)).not.toBeInTheDocument();
    expect(within(mobileList).queryByText(/macd/i)).not.toBeInTheDocument();
  });

  it("aligns every symbol and score badge to the same fixed column position, regardless of symbol length", async () => {
    vi.mocked(api.get).mockResolvedValue(RESULTS);
    render(<Scanner />, { wrapper: MemoryRouter });

    const mobileList = await screen.findByTestId("mobile-scanner-results");
    const symbolLinks = within(mobileList).getAllByRole("link");
    expect(symbolLinks).toHaveLength(RESULTS.results.length);
    for (const link of symbolLinks) {
      expect(link.className.split(/\s+/)).toEqual(
        expect.arrayContaining(["w-16", "shrink-0", "truncate"]));
    }

    const scoreSlots = mobileList.querySelectorAll('[data-testid="mobile-score-slot"]');
    expect(scoreSlots).toHaveLength(RESULTS.results.length);
    for (const slot of scoreSlots) {
      expect(slot.className.split(/\s+/)).toEqual(
        expect.arrayContaining(["w-14", "shrink-0", "justify-center"]));
    }
  });
});
