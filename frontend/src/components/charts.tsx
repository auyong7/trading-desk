import { ReactNode } from "react";
import {
  Area, AreaChart, Bar, BarChart, Cell, Legend, Line, LineChart, Pie, PieChart,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { ChartColors, useChartColors } from "../theme/chartColors";
import { useMediaQuery } from "../hooks/useMediaQuery";
import { useT } from "../i18n";

const MAX_TABLE_ROWS = 12;

/** Text alternative for a chart: a labelled group plus a visually hidden data
 * table (sampled to MAX_TABLE_ROWS), so plotted values reach screen readers. */
function ChartFrame({ summary, headers, rows, children }: {
  summary: string; headers: string[]; rows: Array<Array<string | number>>; children: ReactNode;
}) {
  const t = useT();
  const step = Math.max(1, Math.ceil(rows.length / MAX_TABLE_ROWS));
  const sampled = rows.filter((_, i) => i % step === 0 || i === rows.length - 1);
  return (
    <div role="group" aria-label={summary}>
      {children}
      {/* sr-only goes on a wrapper div, not the <table>: a table ignores
          width:1px/overflow:hidden and sizes to its nowrap content, and with
          no positioned ancestor it escaped <main>'s clipping — widening the
          document so iOS Safari zoomed the whole page out on load. */}
      <div className="sr-only">
        <table>
          <caption>{t.common.chart.data}: {summary}</caption>
          <thead><tr>{headers.map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
          <tbody>
            {sampled.map((r, i) => (
              <tr key={i}>{r.map((cell, j) => <td key={j}>{cell}</td>)}</tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function seriesSummary(t: ReturnType<typeof useT>, label: string,
                       pts: Array<{ date: string; v: number | null }>): string {
  const valid = pts.filter((p): p is { date: string; v: number } => p.v != null);
  if (valid.length === 0) return label;
  const a = valid[0], b = valid[valid.length - 1];
  const pct = a.v !== 0 ? `${b.v >= a.v ? "+" : ""}${(((b.v - a.v) / Math.abs(a.v)) * 100).toFixed(2)}%` : "—";
  return t.common.chart.seriesSummary(label, a.date, b.date, a.v.toLocaleString(), b.v.toLocaleString(), pct);
}

const tooltipStyle = (c: ChartColors) => ({
  backgroundColor: c.tooltipBg, border: `1px solid ${c.tooltipBorder}`,
  fontSize: 11, borderRadius: 4,
});

export function EquityChart({ points, color, height = 220 }: {
  points: Array<{ date: string; value: number }>; color?: string; height?: number;
}) {
  const c = useChartColors();
  const narrow = useMediaQuery("(max-width: 639px)");
  const first = points[0]?.value;
  const last = points[points.length - 1]?.value;
  const gaining = first == null || last == null || last >= first;
  const stroke = color ?? (gaining ? c.up : c.down);
  const t = useT();
  return (
    <ChartFrame summary={seriesSummary(t, t.common.chart.value, points.map((p) => ({ date: p.date, v: p.value })))}
                headers={[t.common.chart.date, t.common.chart.value]}
                rows={points.map((p) => [p.date, p.value.toLocaleString()])}>
    <ResponsiveContainer width="100%" height={height}>
      <AreaChart data={points} margin={{ top: 4, right: 4, bottom: 0, left: 4 }}>
        <XAxis dataKey="date" tick={{ fontSize: 10, fill: c.axisText }}
               tickLine={false} axisLine={{ stroke: c.axisLine }} minTickGap={40} />
        <YAxis tick={{ fontSize: 10, fill: c.axisText }} tickLine={false}
               axisLine={{ stroke: c.axisLine }} width={narrow ? 40 : 50} domain={["auto", "auto"]}
               tickFormatter={(v: number) => v.toLocaleString()} />
        <Tooltip contentStyle={tooltipStyle(c)} labelStyle={{ color: c.tooltipText }}
                 itemStyle={{ color: c.tooltipText }} />
        <Area type="monotone" dataKey="value" stroke={stroke} strokeWidth={1.5}
              fill={stroke} fillOpacity={0.12} isAnimationActive={false} />
      </AreaChart>
    </ResponsiveContainer>
    </ChartFrame>
  );
}

/** Two normalized (base-100) series — portfolio vs benchmark. */
export function CompareChart({ points, labelA = "Portfolio", labelB = "SPY", height = 220 }: {
  points: Array<{ date: string; a: number | null; b: number | null }>;
  labelA?: string; labelB?: string; height?: number;
}) {
  const c = useChartColors();
  const t = useT();
  return (
    <ChartFrame summary={`${seriesSummary(t, labelA, points.map((p) => ({ date: p.date, v: p.a })))}; ${seriesSummary(t, labelB, points.map((p) => ({ date: p.date, v: p.b })))}`}
                headers={[t.common.chart.date, labelA, labelB]}
                rows={points.map((p) => [p.date, p.a?.toLocaleString() ?? "—", p.b?.toLocaleString() ?? "—"])}>
    <ResponsiveContainer width="100%" height={height}>
      <LineChart data={points} margin={{ top: 4, right: 4, bottom: 0, left: 4 }}>
        <XAxis dataKey="date" tick={{ fontSize: 10, fill: c.axisText }}
               tickLine={false} axisLine={{ stroke: c.axisLine }} minTickGap={40} />
        <YAxis tick={{ fontSize: 10, fill: c.axisText }} tickLine={false}
               axisLine={{ stroke: c.axisLine }} width={50} domain={["auto", "auto"]} />
        <Tooltip contentStyle={tooltipStyle(c)} labelStyle={{ color: c.tooltipText }}
                 itemStyle={{ color: c.tooltipText }} />
        <Legend wrapperStyle={{ fontSize: 10 }} />
        <Line type="monotone" dataKey="a" name={labelA} stroke={c.up}
              strokeWidth={1.5} dot={false} isAnimationActive={false} />
        <Line type="monotone" dataKey="b" name={labelB} stroke="#38bdf8"
              strokeWidth={1.5} dot={false} isAnimationActive={false} />
      </LineChart>
    </ResponsiveContainer>
    </ChartFrame>
  );
}

// Deliberately avoids green/red — those read as bullish/bearish elsewhere in
// the app, which would wrongly imply a slice's holding is up or down.
const DONUT_COLORS = ["#38bdf8", "#a78bfa", "#f59e0b", "#f472b6", "#818cf8",
                      "#2dd4bf", "#fb923c", "#e879f9", "#60a5fa", "#c084fc"];

export function AllocationDonut({ slices, height = 220 }: {
  slices: Array<{ name: string; value: number }>; height?: number;
}) {
  const c = useChartColors();
  const t = useT();
  return (
    <ChartFrame summary={t.common.chart.categorySummary(slices.length)}
                headers={[t.common.chart.name, t.common.chart.value]}
                rows={slices.map((sl) => [sl.name, `$${sl.value.toLocaleString()}`])}>
    <ResponsiveContainer width="100%" height={height}>
      <PieChart>
        <Pie data={slices} dataKey="value" nameKey="name" innerRadius="48%"
             outerRadius="75%" stroke={c.donutStroke} isAnimationActive={false}
             label={({ name }) => name} fontSize={10}>
          {slices.map((_, i) => (
            <Cell key={i} fill={DONUT_COLORS[i % DONUT_COLORS.length]} />
          ))}
        </Pie>
        <Tooltip contentStyle={tooltipStyle(c)} itemStyle={{ color: c.tooltipText }}
                 formatter={(v) => `$${Number(v).toLocaleString()}`} />
      </PieChart>
    </ResponsiveContainer>
    </ChartFrame>
  );
}

type SectorBarRow = { symbol: string; change: number; name?: string };

const sectorAxisLabel = (d: Pick<SectorBarRow, "symbol" | "name">) =>
  d.name ? `${d.symbol} — ${d.name}` : d.symbol;

/** Approximate width at the axis's 11px font: CJK characters and the em dash
 * are a full em wide, about twice a Latin letter. */
const axisTextWidth = (text: string) =>
  Array.from(text).reduce((w, ch) => w + (/[\u2014\u3000-\u9fff\uff00-\uffef]/.test(ch) ? 11 : 6.5), 0);

/** Sized to the longest "SYMBOL — Name" in the data, so the axis column is
 * fixed and never depends on a bar's length (unlike the old inline label,
 * which got clipped when a long name sat next to a long bar). */
function sectorAxisWidth(data: SectorBarRow[]) {
  const longest = data.reduce((max, d) => Math.max(max, axisTextWidth(sectorAxisLabel(d))), 0);
  return Math.min(200, Math.max(56, Math.ceil(longest) + 12));
}

const NARROW_AXIS_WIDTH = 92;
const NARROW_AXIS_MAX_CHARS = 13;

function wrapWords(text: string, maxChars: number): string[] {
  const words = text.split(" ");
  const lines: string[] = [];
  let current = "";
  for (const w of words) {
    const next = current ? `${current} ${w}` : w;
    if (current && next.length > maxChars) {
      lines.push(current);
      current = w;
    } else {
      current = next;
    }
  }
  if (current) lines.push(current);
  return lines;
}

/** On narrow screens the "SYMBOL — Name" single-line label (sectorAxisWidth)
 * would either get clipped or crowd out the bars/value labels — wrap the
 * symbol and name onto their own lines instead, so the axis column can stay
 * narrow (NARROW_AXIS_WIDTH) without losing any text. */
function sectorAxisTick(data: SectorBarRow[], narrow: boolean, fill: string) {
  return (props: unknown) => {
    const { x, y, payload } = props as { x: number; y: number; payload: { value: string } };
    const d = data.find((row) => row.symbol === payload.value);
    if (!d) return <g />;
    const lines = narrow
      ? [d.symbol, ...(d.name ? wrapWords(d.name, NARROW_AXIS_MAX_CHARS) : [])]
      : [sectorAxisLabel(d)];
    const lineHeight = 11;
    const startDy = -((lines.length - 1) * lineHeight) / 2 + 4;
    return (
      <text x={x} y={y} textAnchor="end" fontSize={11} fill={fill}>
        {lines.map((line, i) => (
          <tspan key={i} x={x} dy={i === 0 ? startDy : lineHeight}>{line}</tspan>
        ))}
      </text>
    );
  };
}

/** Every bar has one end pinned to the zero line (0% = no change) and the
 * other at its value — recharts reports each bar's `x` as that shared
 * zero-line pixel regardless of sign (with a *signed* `width` reaching from
 * there to the value, negative for a red bar), so anchoring labels at `x`
 * — not `x + width`, which lands at the bar's own tip — keeps them in one
 * aligned column: a green (positive) bar grows right from `x`, so its label
 * sits just left of `x`, right-aligned to butt up against the bar; a red
 * (negative) bar grows left from `x`, so its label sits just right of `x`,
 * left-aligned. Only the % value goes here — the symbol/name live on the
 * Y-axis instead (see sectorAxisWidth) so this stays short enough to always
 * fit regardless of bar length. */
function barChangeLabel(c: ChartColors, data: SectorBarRow[]) {
  return (props: unknown) => {
    const { x, y, height, index } =
      props as { x: number; y: number; height: number; index: number };
    const d = data[index];
    if (!d) return <g />;
    const label = `${d.change >= 0 ? "+" : ""}${d.change.toFixed(2)}%`;
    const positive = d.change >= 0;
    const tx = positive ? x - 6 : x + 6;
    return (
      <text x={tx} y={y + height / 2} dy={4} fontSize={11}
            textAnchor={positive ? "end" : "start"} fill={c.chartText}>
        {label}
      </text>
    );
  };
}

/** Horizontal bars of per-symbol % change, green/red by sign. The ETF
 * symbol and full name sit on the Y-axis (fixed width, always fully
 * visible); the % value sits next to the zero line (see barChangeLabel):
 * before a green bar, right-aligned; after a red bar, left-aligned. */
export function SectorBars({ data, height = 240, onSelect, changeLabel = "change" }: {
  data: SectorBarRow[];
  height?: number;
  onSelect?: (symbol: string) => void;
  changeLabel?: string;
}) {
  const c = useChartColors();
  const narrow = useMediaQuery("(max-width: 639px)");
  // The row height driven by the incoming `height` prop (Overview passes
  // ~34px/row) doesn't leave any breathing room between one row's label and
  // the next — especially once it wraps onto up to 3 lines on narrow
  // screens (see sectorAxisTick) — so give each row more height here rather
  // than changing the bar thickness itself.
  const effectiveHeight = Math.max(height, data.length * 44);
  const t = useT();
  return (
    <ChartFrame summary={t.common.chart.categorySummary(data.length)}
                headers={[t.common.chart.name, changeLabel]}
                rows={data.map((d) => [d.name ?? d.symbol, `${d.change >= 0 ? "+" : ""}${d.change.toFixed(2)}%`])}>
    <ResponsiveContainer width="100%" height={effectiveHeight}>
      <BarChart data={data} layout="vertical"
                margin={{ top: 4, right: 12, bottom: 0, left: 4 }}>
        {/* Always include 0%, where the bars start; the padding keeps the %
            labels beside it visible when every bar goes the same way. */}
        <XAxis type="number" tick={{ fontSize: 11, fill: c.chartText }}
               domain={[(min: number) => Math.min(0, Math.floor(min)), (max: number) => Math.max(0, Math.ceil(max))]}
               padding={{ left: 60, right: 60 }}
               tickLine={false} axisLine={{ stroke: c.axisLine }}
               tickFormatter={(v: number) => `${v}%`} />
        <YAxis type="category" dataKey="symbol" width={narrow ? NARROW_AXIS_WIDTH : sectorAxisWidth(data)}
               tick={sectorAxisTick(data, narrow, c.chartText)}
               tickLine={false} axisLine={{ stroke: c.axisLine }} interval={0} />
        <Tooltip contentStyle={tooltipStyle(c)} labelStyle={{ color: c.tooltipText }}
                 itemStyle={{ color: c.tooltipText }}
                 labelFormatter={(label, payload) => {
                   const name = payload?.[0]?.payload?.name as string | undefined;
                   return name ? `${String(label)} — ${name}` : label;
                 }}
                 formatter={(v) => [`${Number(v).toFixed(2)}%`, changeLabel]} cursor={{ fill: c.grid }} />
        <Bar dataKey="change" isAnimationActive={false} radius={[0, 2, 2, 0]}
             label={barChangeLabel(c, data)}
             onClick={(entry) => onSelect?.((entry.payload as SectorBarRow).symbol)}>
          {data.map((d, i) => (
            <Cell key={i} fill={d.change >= 0 ? c.up : c.down}
                  cursor={onSelect ? "pointer" : undefined} />
          ))}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
    </ChartFrame>
  );
}
