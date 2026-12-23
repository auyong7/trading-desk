import { cloneElement, type ReactElement } from "react";
import { render } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { AllocationDonut } from "../components/charts";

// jsdom has no layout, so give the chart the size it gets on the page.
vi.mock("recharts", async (orig) => {
  const actual = await orig<typeof import("recharts")>();
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: ReactElement<{ width: number; height: number }> }) =>
      cloneElement(children, { width: 400, height: 220 }),
  };
});

it("keeps labels at the top and bottom of the ring inside the chart", () => {
  // The middle of A is at the very top, the middle of C at the very bottom.
  const { container } = render(<AllocationDonut slices={[
    { name: "B1", value: 1 }, { name: "A", value: 2 },
    { name: "B2", value: 2 }, { name: "C", value: 2 }, { name: "B3", value: 1 },
  ]} />);
  const labels = [...container.querySelectorAll("text.recharts-pie-label-text")];
  expect(labels).toHaveLength(5);
  const ys = labels.map((l) => Number(l.getAttribute("y")));
  // y is the text's middle; 10px text needs about 6px either side.
  expect(Math.min(...ys)).toBeGreaterThanOrEqual(6);
  expect(Math.max(...ys)).toBeLessThanOrEqual(214);
});
