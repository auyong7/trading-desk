import { FormEvent, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Plus } from "lucide-react";
import { api, isAbortError } from "../api/client";
import { OhlcvResponse } from "../api/types";
import ModuleGuide from "../components/ModuleGuide";
import { Empty, ErrorNote, Spinner, fmt } from "../components/ui";
import { Quote, useQuotes } from "../hooks/useQuotes";
import { pollWhileBackfilling } from "../lib/backfill";
import { Levels, computeLevels } from "../lib/levels";
import { isValidTicker, symbolExists } from "../lib/ticker";
import { useWatchlists } from "../stores/watchlist";
import { AsOfFooter } from "../lib/asOf";
import { useT, Dict } from "../i18n";

/** Plain-English one-sentence read of where the price sits and how it's moving. */
function summarize(sym: string, price: number, lv: Levels, t: Dict["easyModePage"]): string {
  const span = lv.resistance - lv.support;
  const pos = span > 0 ? (price - lv.support) / span : 0.5;
  const where =
    pos < 0.35
      ? t.summarizeNearFloor
      : pos > 0.65
        ? t.summarizeNearCeiling
        : t.summarizeMiddle;
  const trend =
    lv.trend === "up"
      ? t.summarizeUp(lv.monthChangePct.toFixed(1))
      : lv.trend === "down"
        ? t.summarizeDown(lv.monthChangePct.toFixed(1))
        : t.summarizeFlat;
  return `${sym} ${where}. ${trend}`;
}

/** Horizontal bar showing where the price sits between floor, ceiling, and target. */
function RangeBar({ price, lv, t }: { price: number; lv: Levels; t: Dict["easyModePage"] }) {
  const span = lv.target - lv.support;
  const pct = (v: number) =>
    span > 0 ? Math.min(100, Math.max(0, ((v - lv.support) / span) * 100)) : 50;
  const marks: Array<[string, number, string]> = [
    [t.floor, pct(lv.support), "text-bull"],
    [t.ceiling, pct(lv.resistance), "text-bear"],
    [t.target, pct(lv.target), "text-zinc-400"],
  ];
  return (
    <div className="pb-5 pt-3">
      <div className="relative h-2 rounded bg-gradient-to-r from-emerald-800/70 via-zinc-700 to-red-900/70">
        <div
          className="absolute -top-1 h-4 w-1 rounded bg-zinc-100 shadow"
          style={{ left: `${pct(price)}%` }}
          title={t.nowTooltip(fmt(price))}
        />
        {marks.map(([label, left, cls]) => {
          const translate =
            left <= 5 ? "translate-x-0" : left >= 95 ? "-translate-x-full" : "-translate-x-1/2";
          return (
            <div key={label} className={`absolute top-3 ${translate} whitespace-nowrap`}
                 style={{ left: `${left}%` }}>
              <div className={`text-[9px] uppercase tracking-wider ${cls}`}>{label}</div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

/** Splits "Support (floor)" / "支撐（地板價）" into ["Support", "(floor)"] —
 * rendered as two explicit (non-wrapping) lines so the break always lands
 * at the term/parenthetical boundary, instead of wherever the browser's
 * default line-wrap (character-by-character for CJK, with no spaces to
 * guide it) happens to land, or overflowing the card if forced onto one
 * line instead. Labels with no parenthetical ("Target price") fall back to
 * splitting on the last space, so every card still gets two short lines
 * that fit without wrapping. */
function splitParenLabel(label: string): [string, string | null] {
  const parenMatch = label.match(/^(.*?)\s*([（(].*[）)])\s*$/);
  if (parenMatch) return [parenMatch[1], parenMatch[2]];
  const lastSpace = label.lastIndexOf(" ");
  return lastSpace > 0 ? [label.slice(0, lastSpace), label.slice(lastSpace + 1)] : [label, null];
}

const EXPLAINERS: Array<{
  key: "price" | "support" | "resistance" | "target";
  emoji: string;
  cls: string;
}> = [
  { key: "price", emoji: "💵", cls: "text-zinc-100" },
  { key: "support", emoji: "🛡️", cls: "text-bull" },
  { key: "resistance", emoji: "🚧", cls: "text-bear" },
  { key: "target", emoji: "🎯", cls: "text-zinc-200" },
];

function StockCard({ sym, quote, onRemove, t }: {
  sym: string; quote: Quote | undefined; onRemove: () => void; t: Dict["easyModePage"];
}) {
  // undefined = loading/backfilling, null = confirmed no data
  const [levels, setLevels] = useState<Levels | null | undefined>(undefined);
  const [asOf, setAsOf] = useState<string | null>(null);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- intentional: clears the previous symbol's levels/asOf immediately so the card shows a loading spinner instead of stale data while `sym` changes
    setLevels(undefined);
    setAsOf(null);
    return pollWhileBackfilling(
      (signal) => api.get<OhlcvResponse>(`/data/ohlcv?symbol=${sym}&timeframe=1d&limit=250`, signal)
        .then((r) => {
          const computed = computeLevels(r.candles);
          // Show whatever we can already compute even while `backfilling`
          // is true — a symbol can already clear MIN_CANDLES (see
          // lib/levels.ts) while the on-demand backfill is still filling in
          // the rest of the year, and stopping as soon as `computed` is
          // non-null would strand the card on that partial computation.
          // But while still backfilling with nothing computable yet, leave
          // the spinner (`undefined`) up rather than jumping to the
          // confirmed "no data" state early.
          if (computed !== null || !r.backfilling) {
            setLevels(computed);
            const withClose = r.candles.filter((c) => c.close !== null);
            setAsOf(withClose.length ? withClose[withClose.length - 1].time : null);
          }
          return Boolean(r.backfilling);
        })
        .catch((err) => {
          if (isAbortError(err)) return false;  // symbol changed mid-request — a newer effect owns state now
          setLevels(null);
          return false;
        }),
      () => setLevels(null),
    );
  }, [sym]);

  // prefer the live mid-price when the quote stream is up
  const live = quote?.bid && quote?.ask ? (quote.bid + quote.ask) / 2 : null;
  const price = live ?? levels?.price ?? null;
  // live vs. yesterday's close when the quote stream is up (matches the
  // "live" badge below); otherwise fall back to the static EOD change.
  const changePct =
    live !== null && levels?.price
      ? ((live - levels.price) / levels.price) * 100
      : levels?.changePct ?? null;
  // The footer date must track whichever value `price` actually is — the
  // live quote's own timestamp when live, else the daily candle's ingest
  // time — so it doesn't sit stuck on a stale date next to a "live" price.
  const cardAsOf = live !== null ? quote?.timestamp ?? null : asOf;
  const cardAsOfTitle = live !== null
    ? t.liveQuoteTimestamp
    : t.lastDailyCandle;

  return (
    <div className="card">
      <div className="flex items-center justify-between">
        <div className="flex items-baseline gap-3">
          <Link to={`/stocks/${sym}`}
                className="focus-ring text-lg font-bold text-emerald-400 hover:underline">
            {sym}
          </Link>
          {price !== null && (
            <span className={`text-lg font-semibold tabular-nums ${
              changePct == null ? "text-zinc-100" : changePct >= 0 ? "text-bull" : "text-bear"}`}>
              ${fmt(price)}
            </span>
          )}
          {changePct != null && (
            <span className={`text-xs tabular-nums ${
              changePct >= 0 ? "text-bull" : "text-bear"}`}>
              {changePct >= 0 ? "▲" : "▼"} {Math.abs(changePct).toFixed(2)}%
              <span className="text-zinc-500">
                {" "}<span className="sm:hidden">{t.vsYesterdayShort}</span>
                <span className="hidden sm:inline">{t.vsYesterday}</span>
              </span>
            </span>
          )}
          {live !== null && <span className="text-[10px] text-zinc-500">{t.live}</span>}
        </div>
        <button className="focus-ring rounded text-zinc-600 hover:text-red-400"
                aria-label={t.removeAria(sym)} onClick={onRemove}>✕</button>
      </div>

      {levels === undefined ? (
        <Spinner />
      ) : levels === null ? (
        <Empty text={t.noPriceHistory(sym)} />
      ) : (
        <>
          <div className="mt-2 grid grid-cols-3 gap-2">
            {EXPLAINERS.filter(({ key }) => key !== "price").map(({ key, emoji, cls }) => {
              const [labelMain, labelParen] = splitParenLabel(t.explainerLabels[key]);
              return (
              <div key={key} className="min-w-0 rounded border border-zinc-800 bg-zinc-900/40 p-2 text-center">
                {/* Icon on its own line, then the term and its parenthetical
                    each on their own line. Always render that 3rd line —
                    invisible when a label has no parenthetical (e.g. "Target
                    price") — so every card reserves the same 3 lines' worth
                    of height and the price rows line up, instead of relying
                    on a guessed min-height that a 2-line label could still
                    grow past. */}
                <div className="text-[10px] uppercase tracking-widest text-zinc-500">
                  <div>{emoji}</div>
                  <div className="whitespace-nowrap">{labelMain}</div>
                  <div className={`whitespace-nowrap ${labelParen ? "" : "invisible"}`}>
                    {labelParen ?? " "}
                  </div>
                </div>
                {/* min-w-0 above lets this card shrink to its equal 1/3
                    grid share instead of forcing the column wider than its
                    siblings whenever a 4-digit price ("$1,614.39") can't
                    wrap — truncate keeps a price that still doesn't fit
                    contained within its own (now equal-width) box rather
                    than bleeding past it, which is what actually made the
                    columns look unevenly centered. */}
                <div className={`truncate text-sm font-semibold tabular-nums ${cls}`}>
                  ${fmt(levels[key])}
                </div>
              </div>
              );
            })}
          </div>

          <RangeBar price={price ?? levels.price} lv={levels} t={t} />

          <div className="rounded border border-zinc-800 bg-zinc-900/60 p-2 text-xs text-zinc-300">
            <span className="mr-1">💡</span>
            {summarize(sym, price ?? levels.price, levels, t)}{" "}
            <Link className="focus-ring text-emerald-400 hover:underline" to={`/stocks/${sym}`}>
              {t.seeFullChart}
            </Link>
          </div>
          <AsOfFooter iso={cardAsOf} title={cardAsOfTitle} />
        </>
      )}
    </div>
  );
}

export default function EasyMode() {
  // Same active watchlist as the Watchlist page, not a separate list — this
  // used to be its own store (easylist.ts) kept in sync via bidirectional
  // add/remove calls, but that only synced on mutation, not on initial
  // load, so a symbol added elsewhere (or loaded from the backend) never
  // showed up here until you touched it from this page.
  const t = useT().easyModePage;
  const { lists, active, loaded: watchlistsLoaded, addSymbol, removeSymbol } = useWatchlists();
  const symbols = lists[active] ?? [];
  const quotes = useQuotes(symbols);
  const [input, setInput] = useState("");
  const [checking, setChecking] = useState(false);
  const [inputError, setInputError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const sym = input.trim().toUpperCase();
    setInputError(null);
    if (!isValidTicker(sym)) {
      setInputError(`"${input}" isn't a valid ticker format.`);
      return;
    }
    setChecking(true);
    const found = await symbolExists(sym);
    setChecking(false);
    if (!found) {
      setInputError(`Couldn't find "${sym}" — check the ticker spelling.`);
      return;
    }
    addSymbol(sym);
    setInput("");
  };

  return (
    <div className="space-y-4">
      <div className="card">
        <div className="card-title">{t.title}</div>
        <p className="mt-1 text-xs text-zinc-400">
          {t.introPart1}{" "}
          <span className="text-zinc-200">{t.aaplIsApple}</span>{" "}
          <span className="text-zinc-200">{t.tslaIsTesla}</span>{" "}
          <span className="text-zinc-200">{t.msftIsMicrosoft}</span> {t.introPart2}
        </p>
        <form onSubmit={submit} className="mt-3 flex gap-2">
          <input className="input min-w-0 flex-1 sm:w-56 sm:flex-none" placeholder={t.tickerPlaceholder}
                 aria-label={t.tickerAriaLabel} disabled={checking}
                 value={input} onChange={(e) => setInput(e.target.value)}
                 onBlur={() => setInputError(null)} />
          <button className="btn-primary shrink-0" type="submit" disabled={checking}>
            <Plus size={14} aria-hidden="true" />{checking ? t.checking : t.addStock}
          </button>
        </form>
        {inputError && <ErrorNote text={inputError} />}
      </div>

      {!watchlistsLoaded ? (
        <div className="card">
          <Spinner />
        </div>
      ) : symbols.length === 0 ? (
        <div className="card">
          <Empty text={t.noStocks} />
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {symbols.map((sym) => (
            <StockCard key={sym} sym={sym} quote={quotes[sym]}
                       onRemove={() => removeSymbol(sym)} t={t} />
          ))}
        </div>
      )}

      <div className="card">
        <div className="text-sm font-semibold text-zinc-200">{t.remarksTitle}</div>
        <ul className="mt-2 space-y-1.5 text-[11px] leading-snug text-zinc-500">
          {EXPLAINERS.map(({ key, emoji }) => (
            <li key={key}>
              <span className="text-zinc-400">{emoji} {t.explainerLabels[key]}:</span> {t.explainerTexts[key]}
            </li>
          ))}
          <li>{t.whiteMarkerNote}</li>
          <li>
            {t.levelsNote}
          </li>
        </ul>
      </div>

      <ModuleGuide id="easy" />
    </div>
  );
}
