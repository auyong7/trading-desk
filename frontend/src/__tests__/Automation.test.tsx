import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import Automation from "../pages/Automation";

vi.mock("../api/client", async () => {
  const actual = await vi.importActual<typeof import("../api/client")>("../api/client");
  return { ...actual, api: { get: vi.fn(), post: vi.fn(), del: vi.fn(), put: vi.fn() } };
});

const mockGet = vi.mocked(api.get);
const mockPost = vi.mocked(api.post);

const RISK = {
  halted: null, limits: {}, daily_pnl_pct: null, drawdown_from_peak_pct: null,
  account: { equity: 10000, last_equity: 10000, cash: 5000, buying_power: 5000, paper: true },
};
const AUTO_EXEC_OFF = { enabled: false, ai_configured: true, paper_mode: true };

function mockGetByPath(autoExec: unknown, risk: unknown = RISK) {
  mockGet.mockImplementation((path: string) => {
    if (path.startsWith("/execution/risk")) return Promise.resolve(risk);
    if (path.startsWith("/execution/orders")) return Promise.resolve({ orders: [] });
    if (path.startsWith("/execution/auto-execute")) return Promise.resolve(autoExec);
    return Promise.reject(new Error(`unexpected path ${path}`));
  });
}

function renderAutomation() {
  return render(<Automation />, { wrapper: MemoryRouter });
}

describe("Automation page — auto-buy status indicator", () => {
  afterEach(() => {
    mockGet.mockReset();
    mockPost.mockReset();
  });

  it("shows 'Currently: OFF' when auto-buy is off", async () => {
    mockGetByPath(AUTO_EXEC_OFF);
    renderAutomation();

    expect(await screen.findByText(/currently: off/i)).toBeInTheDocument();
  });

  it("updates to 'Currently: ON' immediately after toggling on", async () => {
    mockGetByPath(AUTO_EXEC_OFF);
    mockPost.mockResolvedValue({ enabled: true });
    renderAutomation();

    const toggle = await screen.findByRole("button", { name: /turn auto-buy on/i });
    expect(screen.getByText(/currently: off/i)).toBeInTheDocument();
    fireEvent.click(toggle);

    await waitFor(() => expect(mockPost).toHaveBeenCalledWith(
      "/execution/auto-execute", { enabled: true }));
    expect(await screen.findByText(/currently: on/i)).toBeInTheDocument();
    expect(screen.queryByText(/currently: off/i)).not.toBeInTheDocument();
  });

  it("disables the toggle when the AI layer isn't configured", async () => {
    mockGetByPath({ ...AUTO_EXEC_OFF, ai_configured: false });
    renderAutomation();

    const toggle = await screen.findByRole("button", { name: /turn auto-buy on/i });
    expect(toggle).toBeDisabled();
    expect(screen.getByText(/ai not configured/i)).toBeInTheDocument();
  });

  it("leaves the toggle enabled when the AI layer is configured", async () => {
    mockGetByPath(AUTO_EXEC_OFF);
    renderAutomation();

    const toggle = await screen.findByRole("button", { name: /turn auto-buy on/i });
    expect(toggle).not.toBeDisabled();
  });
});

describe("Automation page — force close all", () => {
  afterEach(() => {
    mockGet.mockReset();
    mockPost.mockReset();
  });

  it("names the positions the broker did not close", async () => {
    mockGetByPath(AUTO_EXEC_OFF);
    mockPost.mockResolvedValue({ closed_positions: 1, not_closed: ["MSFT", "NVDA"], halted: "close-all" });
    renderAutomation();
    fireEvent.change(await screen.findByPlaceholderText("CLOSE ALL"), { target: { value: "CLOSE ALL" } });
    fireEvent.click(screen.getByRole("button", { name: /force close all/i }));
    expect(await screen.findByText(/not closed.*MSFT, NVDA/i)).toBeInTheDocument();
  });
});

describe("Automation page — resume after a halt", () => {
  it("needs a reason and sends it", async () => {
    mockGetByPath(AUTO_EXEC_OFF, { ...RISK, halted: "drawdown" });
    vi.mocked(api.del).mockResolvedValue({ halted: null });
    renderAutomation();
    const resume = await screen.findByRole("button", { name: /resume automation/i });
    expect(resume).toBeDisabled();

    fireEvent.change(screen.getByLabelText(/safe to resume/i), { target: { value: " book checked & fine " } });
    fireEvent.click(resume);
    await waitFor(() => expect(api.del).toHaveBeenCalledWith(
      "/execution/halt?reason=book%20checked%20%26%20fine"));
  });
});
