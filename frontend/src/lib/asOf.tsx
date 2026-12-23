import { useT } from "../i18n";
import { useUi } from "../stores/ui";

// A bare "YYYY-MM-DD" (no time at all, e.g. a FRED macro series' report_date)
// is a pure calendar-day marker with no time-of-day claim.
const BARE_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

// All real (non-calendar-day) timestamps display in US market time, not the
// viewer's local timezone — the DB stores UTC, but "as of 3:30 PM" is only
// meaningful site-wide if everyone reads it as the same Eastern clock time
// the market itself runs on.
export const MARKET_TZ = "America/New_York";

function displayLocale() {
  return useUi.getState().language === "zh-TW" ? "zh-TW" : "en-US";
}

/** True if `d`, read on the US market's own clock, lands on the dot at
 * midnight. That's not a real trade — it's how Polygon timestamps a daily
 * OHLCV bar (session *start*, in exchange-local time, converted to UTC for
 * storage — e.g. 2026-09-09 04:00 UTC is midnight ET on Sep 9 during EDT).
 * The bar itself covers the whole session through the close. */
function isMarketSessionMarker(d: Date): boolean {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: MARKET_TZ, hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
  }).formatToParts(d);
  const get = (type: string) => parts.find((p) => p.type === type)?.value;
  return get("hour") === "00" && get("minute") === "00" && get("second") === "00";
}

/** Compact "Sep 9" (bare calendar date), "Sep 9, 4:00 PM ET" (a daily OHLCV
 * bar — the session's close, not its midnight start marker), or
 * "Sep 9, 3:30 PM ET" (a real intraday timestamp) from an ISO date/datetime
 * string. A real instant is converted to US Eastern (market time) regardless
 * of where the viewer is; a bare date has no time-of-day to convert. */
// eslint-disable-next-line react-refresh/only-export-components -- asOf.tsx is a shared formatting-helpers+components module used by ~11 pages; splitting the pure formatters into their own file just for Fast Refresh (a dev-only HMR concern) isn't worth the import churn
export function formatAsOf(iso: string | null | undefined): string | null {
  if (!iso) return null;

  if (BARE_DATE_RE.test(iso)) {
    const d = new Date(`${iso}T00:00:00`);
    if (Number.isNaN(d.getTime())) return null;
    return d.toLocaleDateString(displayLocale(), { month: "short", day: "numeric" });
  }

  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  const locale = displayLocale();
  const dateStr = d.toLocaleDateString(locale, { month: "short", day: "numeric", timeZone: MARKET_TZ });
  const et = locale === "zh-TW" ? "美東時間" : "ET";
  if (isMarketSessionMarker(d)) return `${dateStr}, 4:00 PM ${et}`;
  const timeStr = d.toLocaleTimeString(locale, { hour: "numeric", minute: "2-digit", timeZone: MARKET_TZ });
  return `${dateStr}, ${timeStr} ${et}`;
}

/** "MM-DD HH:mm" in US market time, for chart axes/tooltips and table cells
 * that need a compact, sortable-looking timestamp for a real instant (order
 * submission, trade fill, snapshot time, ...). Not for calendar-day data. */
// eslint-disable-next-line react-refresh/only-export-components -- see formatAsOf() above: same shared module/HMR tradeoff
export function formatMarketDateTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const parts = new Intl.DateTimeFormat(displayLocale(), {
    timeZone: MARKET_TZ, month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hour12: false,
  }).formatToParts(d);
  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
  return `${get("month")}-${get("day")} ${get("hour")}:${get("minute")}`;
}

/** "YYYY-MM-DD" date-only in US market time, for a real instant (e.g. a
 * trade's fill timestamp) displayed without time-of-day. Do not use this on
 * calendar-day data — it would needlessly round-trip through a timezone. */
// eslint-disable-next-line react-refresh/only-export-components -- see formatAsOf() above: same shared module/HMR tradeoff
export function formatMarketDate(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const parts = new Intl.DateTimeFormat(displayLocale(), {
    timeZone: MARKET_TZ, year: "numeric", month: "2-digit", day: "2-digit",
  }).formatToParts(d);
  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
  return `${get("year")}-${get("month")}-${get("day")}`;
}

/** Oldest timestamp among a set, so a group-level "as of" reflects the
 * least-fresh item rather than overstating freshness. */
// eslint-disable-next-line react-refresh/only-export-components -- see formatAsOf() above: same shared module/HMR tradeoff
export function oldestIso(isos: Array<string | null | undefined>): string | null {
  return isos.reduce<string | null>((min, iso) => (iso && (!min || iso < min) ? iso : min), null);
}

// Matches backend risk/monitor.py's ON_DEMAND_STALE_AFTER: outside market
// hours, GET /risk/history backfills one equity snapshot at most this often.
export const EQUITY_SNAPSHOT_FRESH_MS = 30 * 60 * 1000;

/** For a data point captured on a throttled cadence (equity snapshots
 * outside market hours): if the last point is within `freshWindowMs`, show
 * "now" so it reads the same as the page's other as-of cards. If it's
 * older, the throttled catch-up isn't keeping up (broker down, etc.) — show
 * the real stale timestamp so that failure stays visible instead of being
 * papered over. */
// eslint-disable-next-line react-refresh/only-export-components -- see formatAsOf() above: same shared module/HMR tradeoff
export function effectiveAsOf(
  iso: string | null | undefined, freshWindowMs: number,
): string | null | undefined {
  if (!iso) return iso;
  const age = Date.now() - new Date(iso).getTime();
  if (Number.isNaN(age)) return iso;
  return age < freshWindowMs ? new Date().toISOString() : iso;
}

export function AsOf({ iso, title }: { iso: string | null | undefined; title?: string }) {
  const t = useT();
  const label = formatAsOf(iso);
  if (!label) return null;
  return <span className="text-[11px] text-zinc-500" title={title}>{t.common.asOfPrefix} {label}</span>;
}

/** Bottom-right "as of" footer for a card — the standard placement/style
 * used across the app instead of a header-line AsOf. */
export function AsOfFooter({ iso, title }: { iso: string | null | undefined; title?: string }) {
  const t = useT();
  const label = formatAsOf(iso);
  if (!label) return null;
  return (
    <div className="mt-auto pt-2 text-right text-[10px] italic text-zinc-500" title={title}>
      {t.common.asOfPrefix} {label}
    </div>
  );
}
