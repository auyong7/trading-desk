import { Theme, useUi } from "../stores/ui";

/**
 * Chart colors can't come from CSS variables — recharts and lightweight-charts
 * take literal color values — so both themes are defined here and components
 * re-render on theme change via useChartColors().
 */
const DARK = {
  tooltipBg: "#18181b",
  tooltipBorder: "#3f3f46",
  tooltipText: "#a1a1aa",
  axisText: "#71717a",
  axisLine: "#27272a",
  grid: "#18181b",
  up: "#22c55e",
  down: "#ef4444",
  upFaint: "#22c55e33",
  downFaint: "#ef444433",
  donutStroke: "#09090b",
  chartText: "#a1a1aa",
  brand: "#6366f1", // same indigo as the TRADINGDESK wordmark / primary buttons (--em-500)
};

const LIGHT: typeof DARK = {
  tooltipBg: "#ffffff",
  tooltipBorder: "#d4d4d8",
  tooltipText: "#52525b",
  axisText: "#71717a",
  axisLine: "#d4d4d8",
  grid: "#f0f0f1",
  up: "#16a34a",
  down: "#dc2626",
  upFaint: "#16a34a33",
  downFaint: "#dc262633",
  donutStroke: "#ffffff",
  chartText: "#52525b",
  brand: "#4f46e5", // same indigo as the TRADINGDESK wordmark / primary buttons (--em-500, light theme)
};

export type ChartColors = typeof DARK;

// Stable per-theme identities: components use the result in effect deps.
export function chartColors(theme: Theme): ChartColors {
  return theme === "dark" ? DARK : LIGHT;
}

export function useChartColors(): ChartColors {
  const theme = useUi((s) => s.theme);
  return chartColors(theme);
}
