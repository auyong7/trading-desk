import { forwardRef } from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import StockDetail from "../pages/StockDetail";
import { useWatchlists } from "../stores/watchlist";

vi.mock("../hooks/useQuotes", () => ({ useQuotes: () => ({}) }));
vi.mock("../api/client", () => ({
  api: {
    get: vi.fn().mockRejectedValue(new Error("unmocked endpoint in this test")),
    post: vi.fn().mockResolvedValue(undefined),
    del: vi.fn().mockResolvedValue(undefined),
  },
  errorText: () => "error",
  isAbortError: () => false,
}));
// The real chart draws to a <canvas> lightweight-charts expects a browser
// canvas context for, which jsdom doesn't provide — stub it so this suite
// can assert on the candles StockDetail feeds it without touching the DOM.
// StockDetail attaches a ref to it, so the stub needs forwardRef too.
vi.mock("../components/CandleChart", () => ({
  // eslint-disable-next-line @typescript-eslint/no-unused-vars -- forwardRef's render function must take exactly two params (props, ref); dropping the second breaks React's own runtime check for it (logs "forwardRef render functions accept exactly two parameters")
  default: forwardRef(({ candles }: { candles: unknown[] }, _ref) => (
    <div data-testid="candle-count">{candles.length}</div>
  )),
  MIN_CANDLES_TO_AUTOFIT: 10,
}));

const renderStockDetail = (symbol: string) => render(
  <MemoryRouter initialEntries={[`/stocks/${symbol}`]}>
    <Routes><Route path="/stocks/:symbol" element={<StockDetail />} /></Routes>
  </MemoryRouter>,
);

/**
 * Regression coverage for the bug reported live on AQB/CASY: GET /data/ohlcv
 * can return a handful of rows (e.g. today's already-ingested EOD candle)
 * with `backfilling: true` while a fuller on-demand backfill is still
 * running in the background. loadCandles used to treat "any rows at all" as
 * "done" (`filled.length === 0 && backfilling`), so it stopped polling and
 * stranded the chart on that partial snapshot forever — the rest of the
 * year's data landed in the DB but the page never asked for it again.
 */
describe("StockDetail — on-demand OHLCV backfill polling", () => {
  const mockGet = vi.mocked(api.get);

  beforeEach(() => {
    vi.useFakeTimers();
    useWatchlists.setState({ lists: { Default: [] }, active: "Default", loaded: true });
    mockGet.mockReset();
  });

  afterEach(() => {
    vi.useRealTimers();
    mockGet.mockReset();
    mockGet.mockRejectedValue(new Error("unmocked endpoint in this test"));
  });

  it("keeps polling past a non-empty response while backfilling is still true", async () => {
    const partialCandle = {
      time: "2026-09-04", open: 751.26, high: 767, low: 747.28, close: 756.09, volume: 405415,
    };
    const fullCandles = Array.from({ length: 252 }, (_, i) => ({
      time: `2025-09-${String((i % 28) + 1).padStart(2, "0")}`,
      open: 700, high: 710, low: 690, close: 700 + i, volume: 100000,
    }));

    let ohlcvCalls = 0;
    mockGet.mockImplementation((url: string) => {
      if (url.startsWith("/data/ohlcv")) {
        ohlcvCalls += 1;
        return Promise.resolve(ohlcvCalls === 1
          ? { symbol: "CASY", timeframe: "1d", count: 1, candles: [partialCandle], backfilling: true }
          : { symbol: "CASY", timeframe: "1d", count: fullCandles.length, candles: fullCandles, backfilling: false });
      }
      return Promise.reject(new Error(`unmocked url: ${url}`));
    });

    await act(async () => { renderStockDetail("CASY"); });
    expect(ohlcvCalls).toBe(1);
    // The old bug: a non-empty `filled` short-circuited `stillWaiting` to
    // false here, so the chart would already be stuck at 1 candle. It no
    // longer even renders that 1-candle chart (see MIN_CANDLES_TO_AUTOFIT) —
    // it keeps showing the loading spinner until there's enough to plot.
    expect(screen.queryByTestId("candle-count")).not.toBeInTheDocument();

    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });

    expect(ohlcvCalls).toBe(2);
    expect(screen.getByTestId("candle-count")).toHaveTextContent("252");
  });

  it("stops polling once backfilling reports false, even with zero rows", async () => {
    mockGet.mockImplementation((url: string) => {
      if (url.startsWith("/data/ohlcv")) {
        return Promise.resolve({ symbol: "GHOST", timeframe: "1d", count: 0, candles: [], backfilling: false });
      }
      return Promise.reject(new Error(`unmocked url: ${url}`));
    });

    await act(async () => { renderStockDetail("GHOST"); });

    expect(screen.getByText(/No OHLCV data for GHOST/)).toBeInTheDocument();

    const callsAfterFirst = mockGet.mock.calls.filter((c) => (c[0] as string).startsWith("/data/ohlcv")).length;
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    const callsAfterWait = mockGet.mock.calls.filter((c) => (c[0] as string).startsWith("/data/ohlcv")).length;
    expect(callsAfterWait).toBe(callsAfterFirst);
  });
});

describe("StockDetail — AI earnings playbook card", () => {
  const mockGet = vi.mocked(api.get);
  const mockPost = vi.mocked(api.post);

  beforeEach(() => {
    useWatchlists.setState({ lists: { Default: [] }, active: "Default", loaded: true });
    mockGet.mockReset();
    mockGet.mockImplementation((url: string) => {
      if (url.startsWith("/data/ohlcv")) {
        return Promise.resolve({ symbol: "AAPL", timeframe: "1d", count: 0, candles: [], backfilling: false });
      }
      if (url === "/ai/earnings-playbook/AAPL") {
        return Promise.resolve({ symbol: "AAPL", playbook: null, generated_today: false });
      }
      if (url === "/ai/trade-setup/AAPL") {
        return Promise.resolve({ symbol: "AAPL", setup: null, generated_today: false });
      }
      return Promise.reject(new Error(`unmocked url: ${url}`));
    });
    mockPost.mockReset();
  });

  afterEach(() => {
    mockGet.mockReset();
    mockGet.mockRejectedValue(new Error("unmocked endpoint in this test"));
    mockPost.mockReset();
    mockPost.mockResolvedValue(undefined);
  });

  it("generates and renders a playbook on demand, not on mount", async () => {
    mockPost.mockResolvedValue({
      symbol: "AAPL", generated_today: true, prompt_version: "x",
      playbook: "Watch the $230 level into earnings.",
      generated_at: "2026-09-15T12:00:00Z",
    });

    await act(async () => { render(<MemoryRouter initialEntries={["/stocks/AAPL"]}>
      <Routes><Route path="/stocks/:symbol" element={<StockDetail />} /></Routes>
    </MemoryRouter>); });

    // No auto-fire on mount — earnings-playbook is per-symbol and costs a
    // real Claude call, unlike the singleton daily-brief/sector-rotation caches.
    expect(mockPost).not.toHaveBeenCalledWith("/ai/earnings-playbook", expect.anything());

    const playbookCard = screen.getByText("🤖 AI earnings playbook").closest(".card") as HTMLElement;
    fireEvent.click(within(playbookCard).getByRole("button", { name: /generate/i }));

    await waitFor(() => {
      expect(screen.getByText(/Watch the \$230 level into earnings/)).toBeInTheDocument();
    });
    expect(mockPost).toHaveBeenCalledWith("/ai/earnings-playbook", { symbol: "AAPL" });
  });

  it("loads the latest stored playbook and trade setup on mount without generating", async () => {
    await act(async () => { renderStockDetail("AAPL"); });

    await waitFor(() => expect(mockGet).toHaveBeenCalledWith("/ai/earnings-playbook/AAPL"));
    expect(mockGet).toHaveBeenCalledWith("/ai/trade-setup/AAPL");
    expect(mockPost).not.toHaveBeenCalled();
  });

  it("shows an older stored playbook with Generate still enabled", async () => {
    mockGet.mockImplementation((url: string) => {
      if (url === "/ai/earnings-playbook/AAPL") {
        return Promise.resolve({ symbol: "AAPL", playbook: "Yesterday's plan.",
          generated_at: "2026-11-12T15:00:00Z", generated_today: false });
      }
      return Promise.reject(new Error(`unmocked url: ${url}`));
    });
    await act(async () => { renderStockDetail("AAPL"); });

    const playbookCard = screen.getByText("🤖 AI earnings playbook").closest(".card") as HTMLElement;
    await waitFor(() => expect(within(playbookCard).getByText("Yesterday's plan.")).toBeInTheDocument());
    expect(within(playbookCard).getByRole("button", { name: /^generate$/i })).not.toBeDisabled();
  });

  it("disables Generate once today's playbook and setup exist", async () => {
    mockGet.mockImplementation((url: string) => {
      if (url === "/ai/earnings-playbook/AAPL") {
        return Promise.resolve({ symbol: "AAPL", playbook: "Today's plan.",
          generated_at: "2026-11-13T15:00:00Z", generated_today: true });
      }
      if (url === "/ai/trade-setup/AAPL") {
        return Promise.resolve({ symbol: "AAPL", generated_at: "2026-11-13T15:00:00Z", generated_today: true,
          setup: { thesis: "Breakout", entry_low: 1, entry_high: 2, target_primary: 3, stop_loss: 0.5,
            risk_reward: 2, confidence: "High", key_risks: ["macro"] } });
      }
      return Promise.reject(new Error(`unmocked url: ${url}`));
    });
    await act(async () => { renderStockDetail("AAPL"); });

    const playbookCard = screen.getByText("🤖 AI earnings playbook").closest(".card") as HTMLElement;
    const setupCard = screen.getByText("🤖 AI trade setup").closest(".card") as HTMLElement;
    await waitFor(() => expect(within(playbookCard).getByRole("button", { name: /generated today/i })).toBeDisabled());
    await waitFor(() => expect(within(setupCard).getByRole("button", { name: /generated today/i })).toBeDisabled());
  });

  it("a slow page-load fetch doesn't overwrite a playbook generated meanwhile", async () => {
    let resolveLatest: (v: unknown) => void = () => undefined;
    mockGet.mockImplementation((url: string) => {
      if (url === "/ai/earnings-playbook/AAPL") return new Promise((r) => { resolveLatest = r; });
      return Promise.reject(new Error(`unmocked url: ${url}`));
    });
    mockPost.mockResolvedValue({ symbol: "AAPL", playbook: "Fresh plan.",
      generated_at: "2026-11-13T15:00:00Z", generated_today: true });
    await act(async () => { renderStockDetail("AAPL"); });

    const playbookCard = screen.getByText("🤖 AI earnings playbook").closest(".card") as HTMLElement;
    fireEvent.click(within(playbookCard).getByRole("button", { name: /^generate$/i }));
    await waitFor(() => expect(within(playbookCard).getByText("Fresh plan.")).toBeInTheDocument());

    await act(async () => { resolveLatest({ symbol: "AAPL", playbook: "Stale plan.",
      generated_at: "2026-11-10T15:00:00Z", generated_today: false }); });

    expect(within(playbookCard).getByText("Fresh plan.")).toBeInTheDocument();
    expect(within(playbookCard).getByRole("button", { name: /generated today/i })).toBeDisabled();
  });

  it("shows an error note when playbook generation fails", async () => {
    mockPost.mockRejectedValue(new Error("AI layer unavailable"));

    await act(async () => { render(<MemoryRouter initialEntries={["/stocks/AAPL"]}>
      <Routes><Route path="/stocks/:symbol" element={<StockDetail />} /></Routes>
    </MemoryRouter>); });

    const playbookCard = screen.getByText("🤖 AI earnings playbook").closest(".card") as HTMLElement;
    fireEvent.click(within(playbookCard).getByRole("button", { name: /generate/i }));

    await waitFor(() => {
      expect(within(playbookCard).getByText("error")).toBeInTheDocument();
    });
  });
});

/**
 * Regression: AiTradeSetupPanel and EarningsPlaybookPanel used to share
 * `key={sym}` as siblings. React reconciles siblings by key, so on every
 * StockDetail re-render (each data-poll setState) a duplicate AI trade setup
 * card was left mounted on every /stocks/:symbol page.
 */
describe("StockDetail — sibling panel keys", () => {
  it("renders one AI trade setup card even after the data hook re-renders the page", async () => {
    vi.mocked(api.get).mockReset();
    vi.mocked(api.get).mockRejectedValue(new Error("unmocked endpoint in this test"));

    await act(async () => { render(<MemoryRouter initialEntries={["/stocks/AVGO"]}>
      <Routes><Route path="/stocks/:symbol" element={<StockDetail />} /></Routes>
    </MemoryRouter>); });
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

    expect(screen.getAllByText("🤖 AI trade setup")).toHaveLength(1);
    expect(screen.getAllByText("🤖 AI earnings playbook")).toHaveLength(1);
  });
});
