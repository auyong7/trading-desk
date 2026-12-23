import { cloneElement, ReactElement } from "react";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import SocialBuzzHeatmap, { BuzzCell } from "../components/SocialBuzzHeatmap";
import { ChartColors } from "../theme/chartColors";

// jsdom has no layout, so ResponsiveContainer measures 0x0 and renders
// nothing — give the chart a fixed size instead.
vi.mock("recharts", async (importOriginal) => {
  const actual = await importOriginal<typeof import("recharts")>();
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: ReactElement }) =>
      cloneElement(children as ReactElement<{ width: number; height: number }>, { width: 800, height: 400 }),
  };
});

vi.mock("../api/client", () => ({
  errorText: (e: unknown) => String(e),
  api: {
    get: vi.fn((url: string) => {
      if (url.startsWith("/data/social-buzz")) {
        return Promise.resolve({
          fetched_at: "2026-11-27T07:00:00Z",
          rows: [
            { rank: 1, symbol: "NVDA", mentions: 900, upvotes: 50, score: 0.4 },
            { rank: 2, symbol: "MEME", mentions: 100, upvotes: 5, score: 0.1 },
          ],
        });
      }
      if (url.startsWith("/data/meta-batch")) return Promise.resolve({ names: { NVDA: "Nvidia Corp" } });
      return Promise.resolve({ changes: {} });
    }),
  },
}));

const colors = {
  axisLine: "#334155", brand: "#6366f1", up: "#22c55e", down: "#ef4444", tooltipBg: "#0f172a",
} as ChartColors;

const cell = (width: number, height: number, symbol: string) => render(
  <svg>
    <BuzzCell x={0} y={0} width={width} height={height} symbol={symbol}
              mentions={1} score={0} colors={colors} depth={1} />
  </svg>,
);

describe("SocialBuzzHeatmap", () => {
  it("subtitles a box with its company name, not its ticker again", async () => {
    render(<SocialBuzzHeatmap />, { wrapper: MemoryRouter });
    expect(await screen.findByText("Nvidia Corp")).toBeInTheDocument();
    expect(screen.getAllByText("NVDA")).toHaveLength(1);
  });

  it("shrinks a ticker label to fit a narrow box", () => {
    const { container } = cell(30, 80, "VXUS");
    const fontSize = Number(container.querySelector("text")!.getAttribute("font-size"));
    expect(fontSize * "VXUS".length * 0.68).toBeLessThanOrEqual(30 - 4);
  });

  it("hides the label when even the minimum font would not fit", () => {
    const { container } = cell(14, 80, "VXUS");
    expect(container.querySelector("text")).toBeNull();
  });

  it("keeps the area-based size when the box is wide enough", () => {
    const { container } = cell(300, 200, "NVDA");
    expect(container.querySelector("text")!.getAttribute("font-size")).toBe("22");
  });
});
