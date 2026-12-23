import { Fragment, ReactNode, useId, useLayoutEffect, useRef, useState } from "react";
import { Loader2 } from "lucide-react";
import { Glossy } from "./Glossy";
import { useT } from "../i18n";
import { useUi } from "../stores/ui";

export function Section({ title, children, right, className }: {
  title: string; children: ReactNode; right?: ReactNode; className?: string;
}) {
  const titleId = useId();
  const headerRef = useRef<HTMLDivElement>(null);
  const rightRef = useRef<HTMLDivElement>(null);
  const [stacked, setStacked] = useState(false);
  // Forces the single-line ("inline") layout for one measurement pass, so
  // `rightRef`'s natural width can be read via scrollWidth — its on-screen
  // width once wrapped/stacked no longer reflects that, which would make
  // comparing it against the header width unstable across resizes. Flips
  // back inside the same layout-effect flush, before the browser paints, so
  // there's no visible flash — same trick libraries like react-use-measure
  // use, just without a second (duplicate) DOM copy of `right`.
  const [measuring, setMeasuring] = useState(false);
  const inline = measuring || !stacked;

  useLayoutEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- intentional early exit: no `right` content means nothing to measure, so skip straight to the unstacked layout
    if (!right) { setStacked(false); return; }
    const ro = new ResizeObserver(() => setMeasuring(true));
    if (headerRef.current) ro.observe(headerRef.current);
    setMeasuring(true);
    return () => ro.disconnect();
  }, [right]);

  useLayoutEffect(() => {
    if (!measuring) return;
    const headerWidth = headerRef.current?.clientWidth ?? 0;
    const rightWidth = rightRef.current?.scrollWidth ?? 0;
    setStacked(headerWidth > 0 && rightWidth > headerWidth * 0.5);
    setMeasuring(false);
  }, [measuring]);

  return (
    <section aria-labelledby={titleId} className={`card flex h-full min-w-0 flex-col${className ? ` ${className}` : ""}`}>
      <div ref={headerRef} className={inline ? "flex items-start justify-between gap-2" : "flex flex-col gap-2"}>
        <h2 id={titleId} className={inline ? "card-title min-w-0 flex-1" : "card-title"}><Glossy>{title}</Glossy></h2>
        {right && (
          <div ref={rightRef} className={inline ? "shrink-0" : "flex flex-wrap justify-end gap-2"}>
            {right}
          </div>
        )}
      </div>
      {children}
    </section>
  );
}

export function StatCard({ label, value, sub, asOf, tone, delta, deltaLabel, onClick, loading, wide }: {
  label: string; value?: string; sub?: string; asOf?: string; tone?: "bull" | "bear" | "neutral";
  delta?: number | null; deltaLabel?: string; onClick?: () => void; loading?: boolean;
  /** Card spans the full row on mobile (see Overview's index cards) — lay
   * value/delta/sub out as a row there instead of stacking, since there's
   * width to spare; still stacks once the card narrows back down at sm+. */
  wide?: boolean;
}) {
  const t = useT();
  const color =
    tone === "bull" ? "text-bull" : tone === "bear" ? "text-bear" : "text-zinc-100";
  const Root = onClick ? "button" : "div";
  return (
    <Root className={`card flex h-full w-full flex-col text-left transition-colors hover:border-zinc-700 ${onClick ? "focus-ring cursor-pointer hover:bg-zinc-800/50" : ""}`}
          {...(onClick ? { type: "button" as const, onClick } : {})}>
      <div className="pb-2 text-[10px] uppercase tracking-widest text-zinc-500">{onClick ? label : <Glossy>{label}</Glossy>}</div>
      {loading ? (
        <div className="text-lg font-semibold tabular-nums text-zinc-100">—</div>
      ) : (
        <>
          <div className={wide ? "grid grid-cols-3 items-baseline gap-1 sm:block" : undefined}>
            <div className={`text-lg font-semibold tabular-nums ${color}`}>{value}</div>
            {delta != null && (
              <div className={`text-[11px] tabular-nums ${delta >= 0 ? "text-bull" : "text-bear"}`}>
                <span aria-hidden="true">{delta >= 0 ? "▲" : "▼"}</span>
                <span className="sr-only">{delta >= 0 ? t.common.up : t.common.down}</span>{" "}
                {delta >= 0 ? "+" : ""}{delta.toFixed(2)}%{deltaLabel ? ` · ${deltaLabel}` : ""}
              </div>
            )}
            {sub && <div className="text-[11px] text-zinc-500 tabular-nums">{sub}</div>}
          </div>
          {/* Its own line, always — folded into `sub` this used to wrap
              mid-phrase ("as of 9" / "Sept, 12:00 pm") on narrow cards.
              May only break between date and time: the Chinese text is too
              wide for one line on a narrow card. */}
          {asOf && (
            <div className="mt-auto pt-2 text-right text-[10px] italic text-zinc-500 tabular-nums">
              {`${t.common.asOfPrefix} ${asOf}`.split(", ").map((part, i) => (
                <Fragment key={i}>{i > 0 && ", "}<span className="whitespace-nowrap">{part}</span></Fragment>
              ))}
            </div>
          )}
        </>
      )}
    </Root>
  );
}

/** 0-100 composite score, color-coded red → yellow → green. */
export function ScoreBadge({ score }: { score: number | null | undefined }) {
  if (score === null || score === undefined) {
    return <span className="text-zinc-600">—</span>;
  }
  const cls =
    score >= 60 ? "bg-emerald-900/60 text-bull" :
    score <= 40 ? "bg-red-900/50 text-bear" :
    "bg-yellow-900/40 text-caution";
  return (
    <span className={`rounded px-1.5 py-0.5 text-[11px] font-semibold tabular-nums ${cls}`}>
      {score.toFixed(1)}
    </span>
  );
}

export function Pnl({ value, suffix = "" }: { value: number | null | undefined; suffix?: string }) {
  if (value === null || value === undefined) return <span className="text-zinc-600">—</span>;
  const cls = value > 0 ? "text-bull" : value < 0 ? "text-bear" : "text-zinc-400";
  return (
    <span className={`tabular-nums ${cls}`}>
      {value > 0 ? "+" : ""}{value.toFixed(2)}{suffix}
    </span>
  );
}

export function Spinner() {
  const t = useT();
  return (
    <div className="flex items-center gap-1.5 p-4 text-xs text-zinc-500">
      <Loader2 size={14} aria-hidden="true" className="animate-spin" />
      {t.common.loading}
    </div>
  );
}

export function Empty({ text }: { text: string }) {
  return <div className="p-4 text-xs text-zinc-600">{text}</div>;
}

export function ErrorNote({ text, className = "my-2", id }: { text: string; className?: string; id?: string }) {
  return (
    <div id={id} role="alert" className={`rounded border border-red-900/60 bg-red-950/40 p-3 text-xs text-red-300 ${className}`}>
      {text}
    </div>
  );
}

/** Segments that are acronyms in their own right (e.g. the "ema"/"rsi" in
 * "ema_crossover"/"rsi_extremes") — rendered in full caps rather than
 * title-cased into "Ema"/"Rsi". */
const ACRONYM_SEGMENTS = new Set(["ai", "ema", "rsi"]);

/** Format a snake_case (or SCREAMING_SNAKE_CASE) identifier for display,
 * e.g. order status, strategy category, or market regime ("RANGE_BOUND").
 * A "pct" segment (e.g. "gap_pct", "daily_loss_pct") renders as "%" rather
 * than the literal word. */
// eslint-disable-next-line react-refresh/only-export-components -- ui.tsx is a shared component+utils module used by ~15 pages; splitting the pure formatters into their own file just for Fast Refresh (a dev-only HMR concern) isn't worth the import churn
export function humanize(s: string): string {
  return s
    .toLowerCase()
    .split("_")
    .map((w) => {
      if (w === "pct") return "%";
      if (ACRONYM_SEGMENTS.has(w)) return w.toUpperCase();
      return w.charAt(0).toUpperCase() + w.slice(1);
    })
    .join(" ");
}

/** Format a raw metric value for display given its snake_case key — appends
 * "%" when the key ends in "_pct" (the backend already scales those ×100
 * into true percentages; every other key, e.g. a beta or a raw correlation
 * coefficient, is shown as-is so a "%" isn't wrongly implied). */
// eslint-disable-next-line react-refresh/only-export-components -- see humanize() above: same shared module/HMR tradeoff
export function formatMetricValue(key: string, value: number): string {
  const locale = useUi.getState().language === "zh-TW" ? "zh-TW" : "en-US";
  return key.endsWith("_pct") ? `${value.toLocaleString(locale)}%` : value.toLocaleString(locale);
}

// eslint-disable-next-line react-refresh/only-export-components -- see humanize() above: same shared module/HMR tradeoff
export function fmt(n: number | null | undefined, digits = 2): string {
  const locale = useUi.getState().language === "zh-TW" ? "zh-TW" : "en-US";
  return n === null || n === undefined ? "—" : n.toLocaleString(locale, {
    minimumFractionDigits: digits, maximumFractionDigits: digits,
  });
}
