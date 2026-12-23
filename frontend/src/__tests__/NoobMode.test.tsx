import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../api/client";
import { NAV_GROUPS } from "../nav";
import NoobMode from "../pages/NoobMode";

vi.mock("../api/client", async () => {
  const actual = await vi.importActual<typeof import("../api/client")>("../api/client");
  return { ...actual, api: { get: vi.fn(), post: vi.fn(), del: vi.fn(), put: vi.fn() } };
});

const mockGet = vi.mocked(api.get);
const mockPost = vi.mocked(api.post);
const mockDel = vi.mocked(api.del);
const mockPut = vi.mocked(api.put);

const STATUS_NO_CONFIG = {
  enabled: false, amount_usd: null, risk_tier: null, horizon: null,
  paused_until: null, ai_configured: true, paper_mode: true, has_open_positions: false,
};
const STATUS_READY = {
  enabled: false, amount_usd: 500, risk_tier: "medium" as const, horizon: "day" as const,
  paused_until: null, ai_configured: true, paper_mode: true, has_open_positions: false,
};
const PNL = { realized_pnl: 12.5, unrealized_pnl: -3.25, total_pnl: 9.25 };

function mockGetByPath(byPath: { status?: unknown; pnl?: unknown; pnlError?: ApiError }) {
  mockGet.mockImplementation((path: string) => {
    if (path.startsWith("/noob-mode/status")) {
      return Promise.resolve(byPath.status ?? STATUS_NO_CONFIG);
    }
    if (path.startsWith("/noob-mode/pnl")) {
      if (byPath.pnlError) return Promise.reject(byPath.pnlError);
      return Promise.resolve(byPath.pnl ?? PNL);
    }
    return Promise.reject(new Error(`unexpected path ${path}`));
  });
}

function renderNoobMode() {
  return render(<NoobMode />, { wrapper: MemoryRouter });
}

describe("NoobMode page", () => {
  afterEach(() => {
    mockGet.mockReset();
    mockPost.mockReset();
    mockDel.mockReset();
    mockPut.mockReset();
  });

  it("shows a loading state, then renders status and P&L data", async () => {
    mockGetByPath({ status: STATUS_READY, pnl: PNL });
    renderNoobMode();

    expect(screen.getAllByText(/loading/i).length).toBeGreaterThan(0);

    await waitFor(() => expect(screen.getByText("+12.50")).toBeInTheDocument());
    expect(screen.getByText("-3.25")).toBeInTheDocument();
    expect(screen.getByText("+9.25")).toBeInTheDocument();
  });

  it("submits the config form and calls PUT /noob-mode/config", async () => {
    mockGetByPath({ status: STATUS_NO_CONFIG, pnl: PNL });
    mockPut.mockResolvedValue({
      id: 1, user_id: 1, enabled: false, amount_usd: 250, risk_tier: "low", horizon: "week",
      paused_until: null, created_at: "2026-09-22T00:00:00Z", updated_at: "2026-09-22T00:00:00Z",
    });
    renderNoobMode();

    await waitFor(() => expect(screen.getByLabelText(/amount/i)).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText(/amount/i), { target: { value: "250" } });
    fireEvent.change(screen.getByLabelText(/risk tier/i), { target: { value: "low" } });
    fireEvent.change(screen.getByLabelText(/horizon/i), { target: { value: "week" } });
    fireEvent.click(screen.getByRole("button", { name: /save/i }));

    await waitFor(() => expect(mockPut).toHaveBeenCalledWith("/noob-mode/config", {
      amount_usd: 250, risk_tier: "low", horizon: "week",
    }));
  });

  it("disables the enable toggle when no config exists yet", async () => {
    mockGetByPath({ status: STATUS_NO_CONFIG, pnl: PNL });
    renderNoobMode();

    const toggle = await screen.findByRole("button", { name: /turn noob mode on/i });
    expect(toggle).toBeDisabled();
    expect(screen.getByText(/no amount configured/i)).toBeInTheDocument();
  });

  it("disables the enable toggle when the AI layer isn't configured", async () => {
    mockGetByPath({ status: { ...STATUS_READY, ai_configured: false }, pnl: PNL });
    renderNoobMode();

    const toggle = await screen.findByRole("button", { name: /turn noob mode on/i });
    expect(toggle).toBeDisabled();
    expect(screen.getByText(/ai not configured/i)).toBeInTheDocument();
  });

  it("disables the enable toggle when not in paper mode", async () => {
    mockGetByPath({ status: { ...STATUS_READY, paper_mode: false }, pnl: PNL });
    renderNoobMode();

    const toggle = await screen.findByRole("button", { name: /turn noob mode on/i });
    expect(toggle).toBeDisabled();
    expect(screen.getByText(/live mode/i)).toBeInTheDocument();
  });

  it("enables the toggle and calls POST /noob-mode/enable once config is ready", async () => {
    mockGetByPath({ status: STATUS_READY, pnl: PNL });
    mockPost.mockResolvedValue({ enabled: true });
    renderNoobMode();

    const toggle = await screen.findByRole("button", { name: /turn noob mode on/i });
    expect(toggle).not.toBeDisabled();
    fireEvent.click(toggle);

    await waitFor(() => expect(mockPost).toHaveBeenCalledWith("/noob-mode/enable"));
    expect(await screen.findByRole("button", { name: /turn noob mode off/i })).toBeInTheDocument();
  });

  it("calls DELETE /noob-mode/enable to disable when already on", async () => {
    mockGetByPath({ status: { ...STATUS_READY, enabled: true }, pnl: PNL });
    mockDel.mockResolvedValue({ enabled: false });
    renderNoobMode();

    const toggle = await screen.findByRole("button", { name: /turn noob mode off/i });
    fireEvent.click(toggle);

    await waitFor(() => expect(mockDel).toHaveBeenCalledWith("/noob-mode/enable"));
  });

  it("shows a current-status line reflecting the real saved config, not the editable form", async () => {
    mockGetByPath({ status: { ...STATUS_READY, enabled: true, amount_usd: 1000, risk_tier: "high", horizon: "day" }, pnl: PNL });
    renderNoobMode();

    await waitFor(() => expect(screen.getByText(/currently/i)).toBeInTheDocument());
    expect(screen.getByText(/ON.*\$1,000\.00.*Aggressive.*Day trade/)).toBeInTheDocument();
  });

  it("shows 'not configured' in the status line when no config exists yet", async () => {
    mockGetByPath({ status: STATUS_NO_CONFIG, pnl: PNL });
    renderNoobMode();

    await waitFor(() => expect(screen.getByText(/not configured yet/i)).toBeInTheDocument());
  });

  it("locks the config form when a noob-mode position is open", async () => {
    mockGetByPath({ status: { ...STATUS_READY, has_open_positions: true }, pnl: PNL });
    renderNoobMode();

    await waitFor(() => expect(screen.getByText(/locked/i)).toBeInTheDocument());
    expect(screen.getByLabelText(/amount/i)).toBeDisabled();
    expect(screen.getByLabelText(/risk tier/i)).toBeDisabled();
    expect(screen.getByLabelText(/horizon/i)).toBeDisabled();
    expect(screen.getByRole("button", { name: /save/i })).toBeDisabled();
  });

  it("leaves the config form editable when no noob-mode position is open", async () => {
    mockGetByPath({ status: STATUS_READY, pnl: PNL });
    renderNoobMode();

    await waitFor(() => expect(screen.getByLabelText(/amount/i)).toBeInTheDocument());
    expect(screen.queryByText(/locked/i)).not.toBeInTheDocument();
    expect(screen.getByLabelText(/amount/i)).not.toBeDisabled();
    expect(screen.getByRole("button", { name: /save/i })).not.toBeDisabled();
  });

  it("shows a 'Saved' confirmation after a successful config save, cleared on further edits", async () => {
    mockGetByPath({ status: STATUS_NO_CONFIG, pnl: PNL });
    mockPut.mockResolvedValue({
      id: 1, user_id: 1, enabled: false, amount_usd: 250, risk_tier: "low", horizon: "week",
      paused_until: null, created_at: "2026-09-22T00:00:00Z", updated_at: "2026-09-22T00:00:00Z",
    });
    renderNoobMode();

    await waitFor(() => expect(screen.getByLabelText(/amount/i)).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText(/amount/i), { target: { value: "250" } });
    fireEvent.click(screen.getByRole("button", { name: /save/i }));

    expect(await screen.findByText(/^saved$/i)).toBeInTheDocument();
    // the current-status line also updates to the newly saved config
    expect(screen.getByText(/OFF.*\$250\.00.*Cautious.*Week trade/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/amount/i), { target: { value: "300" } });
    expect(screen.queryByText(/^saved$/i)).not.toBeInTheDocument();
  });

  it("doesn't block the page when the P&L endpoint 503s (broker not configured)", async () => {
    mockGetByPath({ status: STATUS_READY, pnlError: new ApiError(503, "Broker not configured") });
    renderNoobMode();

    await waitFor(() => expect(screen.getAllByText(/broker not configured/i).length).toBeGreaterThan(0));
    // the rest of the page still renders
    expect(screen.getByRole("button", { name: /turn noob mode on/i })).toBeInTheDocument();
  });
});

describe("Noob mode nav + route registration", () => {
  it("has a nav item in the trading group pointing at /noob-mode", () => {
    const tradingGroup = NAV_GROUPS.find((g) => g.labelKey === "trading");
    const item = tradingGroup?.items.find((i) => i.path === "/noob-mode");
    expect(item).toBeDefined();
    expect(item?.nameKey).toBe("noobMode");
  });

  it("renders the page at the /noob-mode route", async () => {
    mockGetByPath({ status: STATUS_NO_CONFIG, pnl: PNL });
    render(
      <MemoryRouter initialEntries={["/noob-mode"]}>
        <Routes>
          <Route path="/noob-mode" element={<NoobMode />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(await screen.findByText(/configure noob mode/i)).toBeInTheDocument();
  });
});
