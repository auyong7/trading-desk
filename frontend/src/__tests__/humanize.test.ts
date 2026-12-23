import { expect, it } from "vitest";
import { humanize } from "../components/ui";

it("writes AI in capitals", () => {
  expect(humanize("ai_auto_setup")).toBe("AI Auto Setup");
});

it("leaves words that merely contain ai alone", () => {
  expect(humanize("daily_gain")).toBe("Daily Gain");
});
