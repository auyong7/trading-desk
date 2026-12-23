import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Watchlist from "../pages/Watchlist";
import { api } from "../api/client";
import { useWatchlists } from "../stores/watchlist";

vi.mock("../hooks/useQuotes", () => ({ useQuotes: () => ({}) }));
vi.mock("../api/client", () => ({
  api: {
    get: vi.fn().mockResolvedValue({ alerts: [], results: [] }),
    post: vi.fn().mockResolvedValue(undefined),
    del: vi.fn().mockResolvedValue(undefined),
  },
}));

describe("Watchlist — add alert validation", () => {
  beforeEach(() => {
    useWatchlists.setState({ lists: { Default: ["SPY"] }, active: "Default", loaded: true });
    vi.mocked(api.post).mockClear();
  });

  it("shows an error and does not submit when required fields are missing", async () => {
    render(<Watchlist />, { wrapper: MemoryRouter });

    fireEvent.click(screen.getByRole("button", { name: /add alert/i }));

    expect(await screen.findByText(/enter a symbol and threshold/i)).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
  });
});

describe("Watchlist — drag-to-reorder", () => {
  beforeEach(() => {
    useWatchlists.setState({ lists: { Default: ["SPY", "AAPL", "NVDA"] }, active: "Default", loaded: true });
  });

  it("shows a drag handle per row when no column sort is active", async () => {
    await act(async () => { render(<Watchlist />, { wrapper: MemoryRouter }); });
    expect(screen.getAllByLabelText(/reorder/i)).toHaveLength(3);
  });

  it("hides drag handles once a column is sorted", async () => {
    await act(async () => { render(<Watchlist />, { wrapper: MemoryRouter }); });

    fireEvent.click(screen.getAllByRole("button", { name: /score/i })[0]);

    expect(screen.queryAllByLabelText(/reorder/i)).toHaveLength(0);
  });

  it("keeps the full data table (including drag-to-reorder) desktop-only", async () => {
    await act(async () => { render(<Watchlist />, { wrapper: MemoryRouter }); });

    const tableWrapper = screen.getByRole("table").closest("div")!;
    expect(tableWrapper.className.split(/\s+/)).toEqual(
      expect.arrayContaining(["hidden", "md:block"]));
  });

  it("shows Symbol, Bid, Ask, Spread, Score, and remove in a wrapping mobile card list", async () => {
    await act(async () => { render(<Watchlist />, { wrapper: MemoryRouter }); });

    const mobileList = screen.getByTestId("mobile-watchlist");
    expect(mobileList.className.split(/\s+/)).toEqual(expect.arrayContaining(["md:hidden"]));

    const spyCard = within(mobileList).getByText("SPY").closest("[data-testid='mobile-watchlist-row']")!;
    expect(within(spyCard as HTMLElement).getByText(/bid/i)).toBeInTheDocument();
    expect(within(spyCard as HTMLElement).getByText(/ask/i)).toBeInTheDocument();
    expect(within(spyCard as HTMLElement).getByText(/spread/i)).toBeInTheDocument();
    expect(within(spyCard as HTMLElement).getByLabelText(/remove spy/i)).toBeInTheDocument();
  });

  it("aligns every symbol and score badge to the same fixed column position, regardless of symbol length", async () => {
    await act(async () => { render(<Watchlist />, { wrapper: MemoryRouter }); });

    const mobileList = screen.getByTestId("mobile-watchlist");
    const symbolLinks = within(mobileList).getAllByRole("link");
    expect(symbolLinks).toHaveLength(3);
    for (const link of symbolLinks) {
      expect(link.className.split(/\s+/)).toEqual(
        expect.arrayContaining(["w-16", "shrink-0", "truncate"]));
    }

    const scoreSlots = mobileList.querySelectorAll('[data-testid="mobile-score-slot"]');
    expect(scoreSlots).toHaveLength(3);
    for (const slot of scoreSlots) {
      expect(slot.className.split(/\s+/)).toEqual(
        expect.arrayContaining(["w-14", "shrink-0", "justify-center"]));
    }
  });
});

describe("Watchlist — score polling", () => {
  const setHidden = (hidden: boolean) => {
    Object.defineProperty(document, "visibilityState", { value: hidden ? "hidden" : "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  };
  const screenerCalls = () =>
    vi.mocked(api.get).mock.calls.filter(([url]) => String(url).startsWith("/data/screener")).length;

  beforeEach(() => {
    vi.useFakeTimers();
    useWatchlists.setState({ lists: { Default: ["SPY"] }, active: "Default", loaded: true });
    vi.mocked(api.get).mockClear();
  });
  afterEach(() => {
    cleanup(); // unmount first so restoring visibility doesn't re-render outside act
    setHidden(false);
    vi.useRealTimers();
  });

  it("does not poll scores while the tab is hidden, and refreshes when it becomes visible", async () => {
    await act(async () => { render(<Watchlist />, { wrapper: MemoryRouter }); });
    const initial = screenerCalls();

    await act(async () => { vi.advanceTimersByTime(60_000); });
    expect(screenerCalls()).toBe(initial + 1);

    setHidden(true);
    await act(async () => { vi.advanceTimersByTime(300_000); });
    expect(screenerCalls()).toBe(initial + 1);

    await act(async () => { setHidden(false); });
    expect(screenerCalls()).toBe(initial + 2);
    await act(async () => { vi.advanceTimersByTime(60_000); });
    expect(screenerCalls()).toBe(initial + 3);
  });
});
