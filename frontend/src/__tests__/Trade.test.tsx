import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { useQuotes } from "../hooks/useQuotes";
import Trade from "../pages/Trade";

vi.mock("../hooks/useQuotes", () => ({ useQuotes: vi.fn(() => ({})) }));
vi.mock("../api/client", async () => {
  const actual = await vi.importActual<typeof import("../api/client")>("../api/client");
  return { ...actual, api: { get: vi.fn(), post: vi.fn(), del: vi.fn(), put: vi.fn() } };
});

const mockGet = vi.mocked(api.get);
const mockPost = vi.mocked(api.post);
const mockDel = vi.mocked(api.del);
const mockUseQuotes = vi.mocked(useQuotes);

function renderTrade() {
  return render(<Trade />, { wrapper: MemoryRouter });
}

/** api.get is called for both /execution/positions and /execution/orders?open=true
 * on mount; a single mockResolvedValue can't tell them apart. */
function mockGetByPath(byPath: { positions?: unknown[]; orders?: unknown[] }) {
  mockGet.mockImplementation((path: string) => {
    if (path.startsWith("/execution/positions")) {
      return Promise.resolve({ positions: byPath.positions ?? [] });
    }
    if (path.startsWith("/execution/orders")) {
      return Promise.resolve({ orders: byPath.orders ?? [] });
    }
    return Promise.resolve({});
  });
}

function buyForm() {
  return screen.getByRole("button", { name: /place buy order/i }).closest("form") as HTMLElement;
}

describe("Trade — manual buy", () => {
  afterEach(() => {
    mockGet.mockReset();
    mockPost.mockReset();
    mockDel.mockReset();
    mockUseQuotes.mockReturnValue({});
  });

  it("shows bid/ask for reference once a valid symbol is entered", async () => {
    mockGetByPath({});
    mockUseQuotes.mockReturnValue({ AAPL: { bid: 209.9, ask: 210.1 } });

    renderTrade();
    expect(screen.queryByText(/bid/i)).not.toBeInTheDocument();
    fireEvent.change(within(buyForm()).getByLabelText(/symbol/i), { target: { value: "aapl" } });

    expect(await screen.findByText(/209\.90/)).toBeInTheDocument();
    expect(screen.getByText(/210\.10/)).toBeInTheDocument();
  });

  it("shows the total order value once qty is entered", async () => {
    mockGetByPath({});

    renderTrade();
    fireEvent.change(within(buyForm()).getByLabelText(/symbol/i), { target: { value: "AAPL" } });
    fireEvent.change(screen.getByLabelText(/entry price/i), { target: { value: "210" } });
    expect(screen.queryByText(/total/i)).not.toBeInTheDocument();

    fireEvent.change(within(buyForm()).getByLabelText(/qty/i), { target: { value: "5" } });
    expect(await screen.findByText(/total/i)).toHaveTextContent("1,050.00");
  });

  it("submits a buy order and shows the confirmation", async () => {
    mockGetByPath({});
    mockPost.mockResolvedValue({
      status: "submitted",
      order: { broker_order_id: "ord-1", symbol: "AAPL", qty: 10, status: "accepted" },
    });

    renderTrade();
    fireEvent.change(within(buyForm()).getByLabelText(/symbol/i), { target: { value: "aapl" } });
    fireEvent.change(screen.getByLabelText(/entry price/i), { target: { value: "210.50" } });
    fireEvent.change(within(buyForm()).getByLabelText(/qty/i), { target: { value: "10" } });
    fireEvent.click(screen.getByRole("button", { name: /place buy order/i }));

    await waitFor(() => expect(mockPost).toHaveBeenCalledWith("/execution/orders", {
      symbol: "AAPL", entry_price: 210.5, order_type: "market", qty: 10,
    }));
    expect(await screen.findByText(/order submitted/i)).toBeInTheDocument();
    expect(screen.getByText(/ord-1/)).toBeInTheDocument();
  });

  it("names the risk checks that had no data", async () => {
    mockGetByPath({});
    mockPost.mockResolvedValue({
      status: "submitted",
      order: { broker_order_id: "ord-1", symbol: "AAPL", qty: 10, status: "accepted" },
      risk: { passed: true, checks: [
        { name: "position_size", passed: true, checked: true },
        { name: "earnings_blackout", passed: true, checked: false },
      ] },
    });
    renderTrade();
    fireEvent.change(within(buyForm()).getByLabelText(/symbol/i), { target: { value: "AAPL" } });
    fireEvent.change(screen.getByLabelText(/entry price/i), { target: { value: "210.50" } });
    fireEvent.change(within(buyForm()).getByLabelText(/qty/i), { target: { value: "10" } });
    fireEvent.click(screen.getByRole("button", { name: /place buy order/i }));
    expect(await screen.findByText(/not checked.*: Earnings Blackout$/i)).toBeInTheDocument();
  });

  it("shows the failed risk checks when the order is rejected", async () => {
    mockGetByPath({});
    const { ApiError } = await import("../api/client");
    mockPost.mockRejectedValue(new ApiError(422, {
      status: "rejected",
      risk: { passed: false, checks: [
        { name: "position_size", passed: false },
        { name: "sector_exposure", passed: true },
      ] },
    }));

    renderTrade();
    fireEvent.change(within(buyForm()).getByLabelText(/symbol/i), { target: { value: "AAPL" } });
    fireEvent.change(screen.getByLabelText(/entry price/i), { target: { value: "210.50" } });
    fireEvent.change(within(buyForm()).getByLabelText(/qty/i), { target: { value: "10" } });
    fireEvent.click(screen.getByRole("button", { name: /place buy order/i }));

    expect(await screen.findByText(/position_size/)).toBeInTheDocument();
    expect(screen.queryByText(/sector_exposure/)).not.toBeInTheDocument();
  });

  it("shows why an order was refused before the risk checks", async () => {
    mockGetByPath({});
    const { ApiError } = await import("../api/client");
    mockPost.mockRejectedValue(new ApiError(422, {
      status: "rejected", risk: null, reason: "Entry price 96.00 is more than 3% from the last trade (100.00).",
    }));
    renderTrade();
    fireEvent.change(within(buyForm()).getByLabelText(/symbol/i), { target: { value: "AAPL" } });
    fireEvent.change(screen.getByLabelText(/entry price/i), { target: { value: "96" } });
    fireEvent.change(within(buyForm()).getByLabelText(/qty/i), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: /place buy order/i }));
    expect(await screen.findByText(/more than 3% from the last trade/i)).toBeInTheDocument();
  });

  const FIELDS = [/entry price/i, /limit price/i, /stop/i, /take.?profit/i, /qty/i];
  const values = () => FIELDS.map((f) => (within(buyForm()).getByLabelText(f) as HTMLInputElement).value);
  const typeSymbol = (value: string) =>
    fireEvent.change(within(buyForm()).getByLabelText(/symbol/i), { target: { value } });

  it("clears the previous symbol's prices and qty when the symbol changes", async () => {
    mockGetByPath({});
    renderTrade();
    typeSymbol("AAPL");
    fireEvent.change(screen.getByLabelText(/order type/i, { selector: "#trade-order-type" }), { target: { value: "limit" } });
    FIELDS.forEach((f, i) => fireEvent.change(within(buyForm()).getByLabelText(f), { target: { value: String(200 + i) } }));

    typeSymbol("aapl"); // same symbol, different case
    expect(values()).toEqual(["200", "201", "202", "203", "204"]);
    typeSymbol("MSFT");
    expect(values()).toEqual(["", "", "", "", ""]);
  });

  it("fills in the new symbol's own prices, also when switching back", async () => {
    mockGetByPath({});
    mockUseQuotes.mockReturnValue({ AAPL: { bid: 199, ask: 200 }, MSFT: { bid: 899, ask: 900 } });
    renderTrade();
    const prices = () => [/entry price/i, /stop/i, /take.?profit/i]
      .map((f) => (within(buyForm()).getByLabelText(f) as HTMLInputElement).value);
    typeSymbol("AAPL");
    expect(prices()).toEqual(["200", "186.00", "240.00"]);
    typeSymbol("MSFT");
    expect(prices()).toEqual(["900", "837.00", "1080.00"]);
    typeSymbol("AAPL");
    expect(prices()).toEqual(["200", "186.00", "240.00"]);
  });
});

describe("Trade — manual sell", () => {
  afterEach(() => {
    mockGet.mockReset();
    mockPost.mockReset();
    mockDel.mockReset();
    mockUseQuotes.mockReturnValue({});
  });

  function sellForm() {
    return screen.getByRole("button", { name: /place sell order/i }).closest("form") as HTMLElement;
  }

  it("offers a sell-all quick-fill from the matching open position", async () => {
    mockGetByPath({
      positions: [{ symbol: "AAPL", qty: 10, avg_entry_price: 200, current_price: 210,
                   market_value: 2100, unrealized_pl: 100, unrealized_plpc: 0.05 }],
    });

    renderTrade();
    fireEvent.change(within(sellForm()).getByLabelText(/symbol/i), { target: { value: "aapl" } });

    const fillBtn = await screen.findByRole("button", { name: /sell all/i });
    fireEvent.click(fillBtn);
    expect(within(sellForm()).getByLabelText(/qty/i)).toHaveValue(10);
  });

  it("submits a sell order and shows the confirmation", async () => {
    mockGetByPath({
      positions: [{ symbol: "AAPL", qty: 10, avg_entry_price: 200, current_price: 210,
                   market_value: 2100, unrealized_pl: 100, unrealized_plpc: 0.05 }],
    });
    mockPost.mockResolvedValue({
      status: "submitted",
      order: { broker_order_id: "ord-sell-1", symbol: "AAPL", qty: 5, status: "accepted" },
    });

    renderTrade();
    fireEvent.change(within(sellForm()).getByLabelText(/symbol/i), { target: { value: "aapl" } });
    // Wait for the held position to load — the qty guard needs it before submit will proceed.
    await screen.findByRole("button", { name: /sell all/i });
    fireEvent.change(within(sellForm()).getByLabelText(/qty/i), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: /place sell order/i }));

    await waitFor(() => expect(mockPost).toHaveBeenCalledWith("/execution/orders/sell", {
      symbol: "AAPL", qty: 5, order_type: "market",
    }));
    expect(await screen.findByText(/order submitted/i)).toBeInTheDocument();
    expect(screen.getByText(/ord-sell-1/)).toBeInTheDocument();
  });

  it("refuses to submit a sell with no held position, without calling the API", async () => {
    mockGetByPath({}); // no positions
    renderTrade();
    fireEvent.change(within(sellForm()).getByLabelText(/symbol/i), { target: { value: "aapl" } });
    await screen.findByText(/no position/i);
    fireEvent.change(within(sellForm()).getByLabelText(/qty/i), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: /place sell order/i }));

    expect(await screen.findByText(/don.t own any shares/i)).toBeInTheDocument();
    expect(mockPost).not.toHaveBeenCalled();
  });

  it("clears the previous symbol's limit price and qty when the symbol changes", () => {
    mockGetByPath({});
    renderTrade();
    const field = (f: RegExp) => within(sellForm()).getByLabelText(f) as HTMLInputElement;
    fireEvent.change(field(/symbol/i), { target: { value: "AAPL" } });
    fireEvent.change(field(/order type/i), { target: { value: "limit" } });
    fireEvent.change(field(/limit price/i), { target: { value: "200" } });
    fireEvent.change(field(/qty/i), { target: { value: "5" } });
    fireEvent.change(field(/symbol/i), { target: { value: "MSFT" } });
    expect([field(/limit price/i).value, field(/qty/i).value]).toEqual(["", ""]);
  });
});

describe("Trade — pending order queues", () => {
  afterEach(() => {
    mockGet.mockReset();
    mockPost.mockReset();
    mockDel.mockReset();
    mockUseQuotes.mockReturnValue({});
  });

  const BUY_ORDER = {
    broker_order_id: "ord-b1", symbol: "AAPL", side: "buy", qty: 10, filled_qty: 0,
    order_type: "limit", order_class: "bracket", limit_price: 200, stop_loss_price: 190,
    take_profit_price: 230, status: "new", strategy: null, paper: true,
    filled_avg_price: null, submitted_at: "2026-09-09T12:00:00", updated_at: "2026-09-09T12:00:00",
  };
  const SELL_ORDER = {
    broker_order_id: "ord-s1", symbol: "MSFT", side: "sell", qty: 3, filled_qty: 0,
    order_type: "market", order_class: "", limit_price: null, stop_loss_price: null,
    take_profit_price: null, status: "accepted", strategy: null, paper: true,
    filled_avg_price: null, submitted_at: "2026-09-09T12:05:00", updated_at: "2026-09-09T12:05:00",
  };

  it("splits pending orders into the buy and sell queues", async () => {
    mockGetByPath({ orders: [BUY_ORDER, SELL_ORDER] });

    renderTrade();
    const buyQueue = (await screen.findByText(/Buy queue/)).closest(".card") as HTMLElement;
    const sellQueue = screen.getByText(/Sell queue/).closest(".card") as HTMLElement;

    expect(within(buyQueue).getByText("AAPL")).toBeInTheDocument();
    expect(within(buyQueue).queryByText("MSFT")).not.toBeInTheDocument();
    expect(within(sellQueue).getByText("MSFT")).toBeInTheDocument();
    expect(within(sellQueue).queryByText("AAPL")).not.toBeInTheDocument();
  });

  it("shows an empty state when there are no pending orders", async () => {
    mockGetByPath({ orders: [] });
    renderTrade();
    expect(await screen.findAllByText(/no pending orders/i)).toHaveLength(2);
  });

  it("cancels a pending order only after a second confirming click", async () => {
    mockGetByPath({ orders: [BUY_ORDER] });
    mockDel.mockResolvedValue({});

    renderTrade();
    const cancelBtn = await screen.findByRole("button", { name: /cancel aapl/i });

    fireEvent.click(cancelBtn);
    expect(mockDel).not.toHaveBeenCalled();
    expect(await screen.findByRole("button", { name: /confirm/i })).toBeInTheDocument();

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /confirm/i }));
    });
    expect(mockDel).toHaveBeenCalledWith("/execution/orders/ord-b1");
  });
});

describe("Trade — close position", () => {
  afterEach(() => {
    mockGet.mockReset();
    mockPost.mockReset();
    mockDel.mockReset();
    mockUseQuotes.mockReturnValue({});
  });

  it("closes a position only after a second confirming click", async () => {
    mockGetByPath({
      positions: [{ symbol: "AAPL", qty: 10, avg_entry_price: 200, current_price: 210,
                    market_value: 2100, unrealized_pl: 100, unrealized_plpc: 0.05 }],
    });
    mockDel.mockResolvedValue({});

    renderTrade();
    const closeBtn = await screen.findByRole("button", { name: /close aapl/i });

    fireEvent.click(closeBtn);
    expect(mockDel).not.toHaveBeenCalled();
    expect(await screen.findByRole("button", { name: /confirm/i })).toBeInTheDocument();

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /confirm/i }));
    });
    expect(mockDel).toHaveBeenCalledWith("/execution/positions/AAPL");
  });
});
