import { forwardRef, useEffect, useImperativeHandle, useRef } from "react";
import {
  ColorType, createChart, IChartApi, IPriceLine, ISeriesApi, LineStyle, Time, UTCTimestamp,
} from "lightweight-charts";
import { computeLevels } from "../lib/levels";
import { useChartColors } from "../theme/chartColors";

export interface Candle {
  time: string; open: number; high: number; low: number; close: number;
  volume: number | null;
}

export interface CandleChartHandle {
  /** Re-fit the visible range to all loaded candles, undoing any scroll/drag zoom-pan. */
  resetZoom: () => void;
}

/** Below this many candles, fitContent() would stretch too few bars across
 * the whole width (see the effect below) — not worth auto-fitting. Exported
 * so callers (e.g. StockDetail) can hold off rendering the chart at all
 * while a symbol's history is still this sparse mid-backfill, rather than
 * showing a handful of candles pinned to one edge. */
export const MIN_CANDLES_TO_AUTOFIT = 10;

function ema(values: number[], span: number): (number | null)[] {
  const k = 2 / (span + 1);
  const out: (number | null)[] = [];
  let prev: number | null = null;
  values.forEach((v, i) => {
    prev = prev === null ? v : v * k + prev * (1 - k);
    out.push(i < span - 1 ? null : prev);
  });
  return out;
}

/**
 * TradingView Lightweight Charts candlestick + volume, with optional EMA
 * 9/21 and support/resistance overlays.
 */
const CandleChart = forwardRef<CandleChartHandle, {
  candles: Candle[]; showEma?: boolean; showLevels?: boolean; height?: number;
  supportLabel?: string; resistanceLabel?: string;
  /** Live mid-price from the quote stream (see StockDetail) — drawn as a
   * moving dashed price line so the chart doesn't sit frozen on yesterday's
   * close while the market is open, without touching the daily candles
   * themselves (today's isn't ingested until after close). */
  livePrice?: number | null; liveLabel?: string;
}>(function CandleChart({
  candles, showEma = false, showLevels = false, height = 380,
  supportLabel = "Support", resistanceLabel = "Resistance",
  livePrice = null, liveLabel = "Live",
}, ref) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const liveLineRef = useRef<IPriceLine | null>(null);
  const lastCloseRef = useRef<number | null>(null);
  const colors = useChartColors();

  useImperativeHandle(ref, () => ({
    resetZoom: () => chartRef.current?.timeScale().fitContent(),
  }), []);

  useEffect(() => {
    const container = containerRef.current;
    if (!container || candles.length === 0) return;

    const chart = createChart(container, {
      height,
      layout: {
        background: { type: ColorType.Solid, color: "transparent" },
        textColor: colors.chartText,
        fontSize: 11,
      },
      grid: {
        vertLines: { color: colors.grid },
        horzLines: { color: colors.grid },
      },
      timeScale: { borderColor: colors.axisLine },
      rightPriceScale: {
        borderColor: colors.axisLine,
        scaleMargins: { top: 0.1 },
      },
    });
    chartRef.current = chart;

    const toTime = (iso: string): Time =>
      Math.floor(new Date(iso).getTime() / 1000) as UTCTimestamp;

    // The last-value price line defaults to the last *bar's* own open/close
    // color, which can disagree with the header's day-over-day change (e.g.
    // today's candle opened above yesterday's close but slipped intraday,
    // rendering red even though the stock is still up vs. yesterday) — key
    // it off the same day-over-day comparison the header uses instead.
    const lastClose = candles.length > 0 ? candles[candles.length - 1].close : null;
    const prevClose = candles.length > 1 ? candles[candles.length - 2].close : null;
    const priceLineColor =
      lastClose !== null && prevClose !== null && lastClose < prevClose ? colors.down : colors.up;

    const candleSeries = chart.addCandlestickSeries({
      upColor: colors.up, downColor: colors.down,
      wickUpColor: colors.up, wickDownColor: colors.down,
      borderVisible: false,
      priceLineColor,
    });
    candleSeries.setData(candles.map((c) => ({
      time: toTime(c.time), open: c.open, high: c.high, low: c.low, close: c.close,
    })));
    seriesRef.current = candleSeries;
    lastCloseRef.current = lastClose;
    liveLineRef.current = null;

    const volumeSeries = chart.addHistogramSeries({
      priceScaleId: "volume", priceFormat: { type: "volume" },
    });
    chart.priceScale("volume").applyOptions({
      scaleMargins: { top: 0.82, bottom: 0 },
    });
    volumeSeries.setData(candles.map((c) => ({
      time: toTime(c.time),
      value: c.volume ?? 0,
      color: c.close >= c.open ? colors.upFaint : colors.downFaint,
    })));

    if (showEma) {
      const closes = candles.map((c) => c.close);
      for (const [span, color] of [[9, "#38bdf8"], [21, "#f59e0b"]] as const) {
        const series = chart.addLineSeries({
          color, lineWidth: 1, lineStyle: LineStyle.Solid,
          priceLineVisible: false, lastValueVisible: false,
        });
        series.setData(
          ema(closes, span)
            .map((v, i) => (v === null ? null : { time: toTime(candles[i].time), value: v }))
            .filter((p): p is { time: Time; value: number } => p !== null),
        );
      }
    }

    // Same classic pivot-point floor/ceiling Easy Mode shows (lib/levels.ts)
    // — static horizontal lines rather than a series, since they only need
    // to mark the current pivot-derived levels, not a value per candle.
    if (showLevels) {
      const levels = computeLevels(candles);
      if (levels) {
        candleSeries.createPriceLine({
          price: levels.support, color: colors.up, lineWidth: 1,
          lineStyle: LineStyle.Dotted, axisLabelVisible: true, title: supportLabel,
        });
        candleSeries.createPriceLine({
          price: levels.resistance, color: colors.down, lineWidth: 1,
          lineStyle: LineStyle.Dotted, axisLabelVisible: true, title: resistanceLabel,
        });
      }
    }

    // fitContent() stretches whatever bars exist to fill the full width —
    // great for a normal multi-month history, but with only a handful of
    // candles (e.g. a symbol whose on-demand backfill hasn't landed yet) it
    // blows up 1-2 candles into a giant full-width rectangle. Below the
    // threshold, leave the default bar spacing instead.
    if (candles.length >= MIN_CANDLES_TO_AUTOFIT) {
      chart.timeScale().fitContent();
    }
    const onResize = () => chart.applyOptions({ width: container.clientWidth });
    onResize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      chart.remove();
      chartRef.current = null;
      seriesRef.current = null;
      liveLineRef.current = null;
    };
  }, [candles, showEma, showLevels, height, colors, supportLabel, resistanceLabel]);

  // Separate from the effect above: a live quote tick shouldn't tear down
  // and rebuild the whole chart (zoom/pan, EMA lines, etc.) — just move the
  // price line. Re-runs on every tick, so it self-heals onto a fresh
  // series/line whenever the effect above recreates the chart.
  useEffect(() => {
    const series = seriesRef.current;
    if (!series) return;
    if (livePrice === null) {
      if (liveLineRef.current) {
        series.removePriceLine(liveLineRef.current);
        liveLineRef.current = null;
      }
      return;
    }
    const color =
      lastCloseRef.current !== null && livePrice < lastCloseRef.current ? colors.down : colors.up;
    if (liveLineRef.current) {
      liveLineRef.current.applyOptions({ price: livePrice, color });
    } else {
      liveLineRef.current = series.createPriceLine({
        price: livePrice, color, lineWidth: 1,
        lineStyle: LineStyle.Dashed, axisLabelVisible: true, title: liveLabel,
      });
    }
  }, [livePrice, colors, liveLabel]);

  return <div ref={containerRef} className="w-full" />;
});

export default CandleChart;
