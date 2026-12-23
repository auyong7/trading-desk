import { act, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import Overview from "../pages/Overview";

vi.mock("../hooks/useQuotes", () => ({ useQuotes: () => ({}) }));
vi.mock("../components/charts", () => ({
  AllocationDonut: () => null, EquityChart: () => null, SectorBars: () => null,
}));
vi.mock("../components/RiskWidget", () => ({ default: () => null }));
vi.mock("../components/SocialBuzzHeatmap", () => ({ default: () => null }));
vi.mock("../api/client", () => ({
  api: { get: vi.fn(), post: vi.fn(), del: vi.fn() },
  errorText: () => "error",
  isAbortError: () => false,
}));

describe("Overview — AI brief / sector rotation once per day", () => {
  beforeEach(() => {
    vi.mocked(api.get).mockReset();
    vi.mocked(api.get).mockImplementation(async (url: string) => {
      if (url === "/ai/daily-brief") {
        return { brief: "Today's brief", generated_at: "2026-11-13T12:00:00Z", generated_today: true };
      }
      if (url === "/ai/sector-rotation") {
        return { report: "Last week's rotation", generated_at: "2026-11-09T23:00:00Z", generated_today: false };
      }
      throw new Error(`unmocked url: ${url}`);
    });
  });

  it("disables the brief button when today's brief exists, keeps rotation enabled otherwise", async () => {
    await act(async () => { render(<MemoryRouter><Overview /></MemoryRouter>); });

    const briefCard = screen.getByText("🤖 AI daily brief").closest(".card") as HTMLElement;
    const rotationCard = screen.getByText("🤖 AI sector rotation").closest(".card") as HTMLElement;
    await waitFor(() => expect(within(briefCard).getByText("Today's brief")).toBeInTheDocument());
    expect(within(briefCard).getByRole("button", { name: /generated today/i })).toBeDisabled();
    await waitFor(() => expect(within(rotationCard).getByText("Last week's rotation")).toBeInTheDocument());
    expect(within(rotationCard).getByRole("button", { name: /^generate$/i })).not.toBeDisabled();
  });

  it("empty states point to Generate, not to a schedule that no longer runs", async () => {
    vi.mocked(api.get).mockImplementation(async (url: string) => {
      if (url === "/ai/daily-brief") return { brief: null, generated_today: false };
      if (url === "/ai/sector-rotation") return { report: null, generated_today: false };
      throw new Error(`unmocked url: ${url}`);
    });
    await act(async () => { render(<MemoryRouter><Overview /></MemoryRouter>); });

    const briefCard = screen.getByText("🤖 AI daily brief").closest(".card") as HTMLElement;
    const rotationCard = screen.getByText("🤖 AI sector rotation").closest(".card") as HTMLElement;
    for (const card of [briefCard, rotationCard]) {
      expect(within(card).getByText(/press Generate/i)).toBeInTheDocument();
      expect(within(card).queryByText(/6:45|Sunday evening|Refresh/i)).toBeNull();
    }
  });
});
