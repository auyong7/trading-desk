import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Treemap, ResponsiveContainer, Tooltip } from "recharts";
import { api, errorText } from "../api/client";
import { ChangeBatchResponse, SocialBuzzRow, SymbolMetaBatchResponse } from "../api/types";
import { useDataFreshness } from "../stores/dataFreshness";
import { ChartColors, useChartColors } from "../theme/chartColors";
import { Empty, ErrorNote, Spinner } from "./ui";
import { useT } from "../i18n";

function hexToRgb(hex: string): [number, number, number] {
  const n = parseInt(hex.replace("#", ""), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function rgbToHex([r, g, b]: [number, number, number]): string {
  return `#${[r, g, b].map((v) => Math.round(v).toString(16).padStart(2, "0")).join("")}`;
}

function lerpColor(a: string, b: string, t: number): string {
  const [ar, ag, ab] = hexToRgb(a);
  const [br, bg, bb] = hexToRgb(b);
  return rgbToHex([ar + (br - ar) * t, ag + (bg - ag) * t, ab + (bb - ab) * t]);
}

// score is a rough upvotes/mentions heuristic, not a true bullish/bearish
// signal (see score_apewisdom on the backend) — it skews positive almost
// always, so a green/red bull-bear palette read as "everything is
// bullish". A single-hue scale keyed to |score| instead reads as buzz
// intensity, not market direction: neutral gray for a mild lean, the
// app's own brand indigo (same as the TRADINGDESK wordmark / primary
// buttons) for a strong one. Used as a fallback for symbols /data/change-batch
// has no real price move for (many ApeWisdom "tickers" are meme-slang, not
// real symbols).
function scoreColor(score: number, c: ChartColors): string {
  const t = Math.min(1, Math.abs(score));
  return lerpColor(c.axisLine, c.brand, t);
}

// A flat move (a fraction of a percent) still needs to read as "up" or
// "down" rather than invisible, so opacity is scaled within this floor..1
// range instead of 0..1 — capped at _FULL_OPACITY_CHANGE_PCT, a big enough
// single-day move that it already reads as a strong mover on a normal
// ticker.
const _MIN_OPACITY = 0.35;
const _FULL_OPACITY_CHANGE_PCT = 5;

// Real day-over-day price direction, same green/red as any other ticker's
// last-close change — takes priority over the buzz-intensity fallback above.
// Opacity scales with |change_pct| so a symbol that moved 5%+ reads as a
// solid, vivid color and a symbol that barely moved reads as a faint tint —
// distinguishing the big movers from the flat ones at a glance, the same
// way a market-map heatmap does.
function priceColor(changePct: number, c: ChartColors): string {
  const base = changePct >= 0 ? c.up : c.down;
  const magnitude = Math.min(1, Math.abs(changePct) / _FULL_OPACITY_CHANGE_PCT);
  const alpha = _MIN_OPACITY + magnitude * (1 - _MIN_OPACITY);
  const alphaHex = Math.round(alpha * 255).toString(16).padStart(2, "0");
  return `${base}${alphaHex}`;
}

interface CellProps {
  x: number; y: number; width: number; height: number;
  symbol: string; mentions: number; score: number; colors: ChartColors;
  // not `name`: recharts' Treemap overwrites each node's `name` with its
  // nameKey value (the symbol), which made every subtitle repeat the ticker
  companyName?: string; changePct?: number; depth?: number;
}

// A company name only fits (and only reads as a label rather than clutter)
// in the handful of boxes big enough for two lines — most of the 50 boxes
// are ticker-only, same as before.
const _NAME_MIN_WIDTH = 70;
const _NAME_MIN_HEIGHT = 46;
// Ticker labels are bold caps; ~0.68em per character covers wide letters
// (M, W) so a label sized to fit never spills into the neighbouring box.
const _LABEL_CHAR_EM = 0.68;
const _LABEL_PAD_PX = 4;
const _LABEL_MIN_FONT = 8;

export function BuzzCell(props: CellProps) {
  const { x, y, width, height, symbol, score, colors, companyName: name, changePct, depth } = props;
  // Recharts' Treemap renders a node per depth, including the synthetic
  // depth-0 "root" spanning the whole chart — without this guard it paints
  // a full-size background rect under the real cells, which peeks through
  // as a stray dark line wherever the squarified layout's rounding leaves a
  // sub-pixel gap between rows (most visible at the first row boundary).
  if (depth === 0) return null;
  if (width <= 0 || height <= 0) return null;
  // Sized by area, then capped so the whole ticker fits the box width — a
  // tall, narrow box otherwise got an area-sized label wider than itself.
  const fitWidth = (width - _LABEL_PAD_PX) / (Math.max(1, symbol.length) * _LABEL_CHAR_EM);
  const fontSize = Math.min(22, Math.max(9, Math.sqrt(width * height) / 4), fitWidth);
  const showLabel = fontSize >= _LABEL_MIN_FONT && height > fontSize + _LABEL_PAD_PX;
  const nameFontSize = Math.max(8, Math.min(12, fontSize * 0.5));
  const showName = showLabel && !!name && width >= _NAME_MIN_WIDTH && height >= _NAME_MIN_HEIGHT;
  const maxNameChars = Math.max(4, Math.floor(width / (nameFontSize * 0.6)));
  const displayName = name && name.length > maxNameChars
    ? `${name.slice(0, maxNameChars - 1)}…` : name;
  const fill = changePct !== undefined ? priceColor(changePct, colors) : scoreColor(score, colors);
  return (
    <g style={{ cursor: "pointer" }}>
      <rect x={x} y={y} width={width} height={height}
            fill={fill} stroke={colors.tooltipBg} strokeWidth={1} />
      {showLabel && (
        <text x={x + width / 2} y={y + height / 2 - (showName ? nameFontSize * 0.7 : 0)}
              textAnchor="middle" dominantBaseline="middle"
              fill="#fff" fontSize={fontSize} fontWeight={600} pointerEvents="none">
          {symbol}
        </text>
      )}
      {showName && (
        <text x={x + width / 2} y={y + height / 2 + fontSize * 0.7} textAnchor="middle"
              dominantBaseline="middle" fill="#fff" fillOpacity={0.75}
              fontSize={nameFontSize} fontWeight={400} pointerEvents="none">
          {displayName}
        </text>
      )}
    </g>
  );
}

function BuzzTooltip({ active, payload, t }: {
  active?: boolean; payload?: Array<{ payload: SocialBuzzRow & { changePct?: number } }>;
  t?: ReturnType<typeof useT>["socialBuzz"];
}) {
  const c = useChartColors();
  if (!active || !payload?.length || !t) return null;
  const row = payload[0].payload;
  return (
    <div style={{
      backgroundColor: c.tooltipBg, border: `1px solid ${c.tooltipBorder}`,
      color: c.tooltipText, fontSize: 11, borderRadius: 4, padding: "6px 8px",
    }}>
      <div style={{ fontWeight: 600, color: "#fff" }}>#{row.rank} {row.symbol}</div>
      <div>{row.mentions.toLocaleString()} {t.mentions} · {row.upvotes.toLocaleString()} {t.upvotes}</div>
      <div>{t.sentiment} {row.score >= 0 ? "+" : ""}{row.score.toFixed(2)}</div>
      {row.changePct !== undefined && (
        <div style={{ color: row.changePct >= 0 ? c.up : c.down }}>
          {row.changePct >= 0 ? "+" : ""}{row.changePct.toFixed(2)}% {t.lastClose}
        </div>
      )}
    </div>
  );
}

export default function SocialBuzzHeatmap() {
  const t = useT().socialBuzz;
  const navigate = useNavigate();
  const colors = useChartColors();
  const [rows, setRows] = useState<SocialBuzzRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [names, setNames] = useState<Record<string, string>>({});
  const [changes, setChanges] = useState<ChangeBatchResponse["changes"]>({});

  useEffect(() => {
    const load = () => {
      api.get<{ rows: SocialBuzzRow[]; fetched_at: string }>("/data/social-buzz")
        .then((r) => { setRows(r.rows); useDataFreshness.getState().report("socialBuzz", r.fetched_at); })
        .catch((e) => setError(errorText(e)));
    };
    load();
    const id = setInterval(load, 60 * 60 * 1000);
    return () => { clearInterval(id); useDataFreshness.getState().clear("socialBuzz"); };
  }, []);

  // Company names for the boxes big enough to show one — /data/meta-batch
  // returns whatever's already on file and kicks off a background backfill
  // for the rest, so a symbol missing on this load may show up after the
  // next hourly refresh.
  useEffect(() => {
    if (!rows || rows.length === 0) return;
    const symbols = rows.map((r) => r.symbol).join(",");
    api.get<SymbolMetaBatchResponse>(`/data/meta-batch?symbols=${encodeURIComponent(symbols)}`)
      .then((r) => setNames(r.names))
      .catch(() => {});
  }, [rows]);

  // Day-over-day % change for the boxes — colors them green/red like a
  // normal ticker's last-close move. Best-effort: a symbol with no daily
  // OHLCV on file (e.g. meme-slang ApeWisdom "tickers") just falls back to
  // the buzz-intensity color instead.
  useEffect(() => {
    if (!rows || rows.length === 0) return;
    const symbols = rows.map((r) => r.symbol).join(",");
    api.get<ChangeBatchResponse>(`/data/change-batch?symbols=${encodeURIComponent(symbols)}`)
      .then((r) => setChanges(r.changes))
      .catch(() => {});
  }, [rows]);

  if (error) return <ErrorNote text={error} />;
  if (!rows) return <Spinner />;
  if (rows.length === 0) return <Empty text={t.noData} />;

  const rowsWithNames = rows.map((r) => ({
    ...r, companyName: names[r.symbol], changePct: changes[r.symbol]?.change_pct,
  }));

  return (
    <ResponsiveContainer width="100%" height="100%">
      <Treemap data={rowsWithNames} dataKey="mentions" nameKey="symbol" type="flat"
                isAnimationActive={false}
                content={<BuzzCell colors={colors} x={0} y={0} width={0} height={0} symbol="" mentions={0} score={0} />}
                onClick={(node) => { if (node?.symbol) navigate(`/stocks/${node.symbol}`); }}>
        <Tooltip content={<BuzzTooltip t={t} />} />
      </Treemap>
    </ResponsiveContainer>
  );
}
