import { Fragment, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { GLOSSARY, GlossaryEntry, glossaryDef, slugify } from "../content/glossary";
import { useUi } from "../stores/ui";

function escapeRegExp(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** Every glossary term in both supported languages, plus its pre-parenthesis
 * short label (e.g. "EMA" out of "EMA (exponential moving average)"), mapped
 * back to its full entry. */
const TERM_TO_ENTRY = new Map<string, GlossaryEntry>();
for (const entry of GLOSSARY) {
  const variants = [entry.term, entry.term.split(" (")[0].trim()];
  if (entry.termZh) {
    variants.push(entry.termZh, entry.termZh.split(/[（(]/)[0].trim());
  }
  for (const variant of variants) {
    if (!variant) continue;
    const key = variant.toLowerCase();
    if (!TERM_TO_ENTRY.has(key)) TERM_TO_ENTRY.set(key, entry);
  }
}

/** Extra short forms seen in the UI that aren't a plain prefix of their
 * glossary term (e.g. table headers abbreviate "Sharpe ratio" to "Sharpe"). */
const ALIASES: Record<string, string> = {
  "Sharpe": "Sharpe Ratio",
  "Sortino": "Sortino Ratio",
  "Calmar": "Calmar Ratio",
  "PF": "Profit Factor",
  "Max DD": "Drawdown",
  "R/R": "Risk/Reward",
  "SPDR": "Sector ETF",
  "CVaR / ES": "CVaR (Conditional Value at Risk / Expected Shortfall)",
  "Score": "Composite Score",
  "Regime": "Market Regime",
  "Wash Sales": "Wash Sale",
};
for (const [alias, target] of Object.entries(ALIASES)) {
  const entry = TERM_TO_ENTRY.get(target.toLowerCase());
  if (entry) TERM_TO_ENTRY.set(alias.toLowerCase(), entry);
}

const VARIANTS = [...TERM_TO_ENTRY.keys()].sort((a, b) => b.length - a.length);
// \b requires a word/non-word transition, which never holds at end-of-string
// right after a punctuation char (e.g. "Avg corr.", "Illiquid %") — so terms
// ending in punctuation would never match. (?<!\w)/(?!\w) give the same
// whole-token guard without that failure mode.
const MATCH_RE = new RegExp(`(?<!\\w)(${VARIANTS.map(escapeRegExp).join("|")})(?!\\w)`, "i");

/** Wraps any glossary term/abbreviation found in a plain label string with a
 * tap/hover tooltip explaining it. Falls back to plain text when nothing
 * matches, so it's safe to drop around any short label. */
export function Glossy({ children }: { children: string }) {
  if (!children) return <>{children}</>;
  const parts = children.split(MATCH_RE);
  if (parts.length === 1) return <>{children}</>;
  return (
    <>
      {parts.map((part, i) =>
        i % 2 === 1 ? <TermTip key={i} term={part} /> : part ? <Fragment key={i}>{part}</Fragment> : null,
      )}
    </>
  );
}

const TOOLTIP_WIDTH = 224; // w-56 = 14rem

function TermTip({ term }: { term: string }) {
  const entry = TERM_TO_ENTRY.get(term.toLowerCase());
  const language = useUi((s) => s.language);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLSpanElement>(null);
  const tipRef = useRef<HTMLSpanElement>(null);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDocClick = (e: MouseEvent) => {
      const target = e.target as Node;
      if (ref.current?.contains(target)) return;
      if (tipRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  // Rendered through a portal (see below) rather than as a normal
  // absolutely-positioned child, because most callers sit inside a
  // `.ttable`'s `overflow-x-auto` wrapper — an `overflow` ancestor clips an
  // absolutely-positioned descendant that extends past its box, which cut
  // the tooltip off mid-sentence in any scrollable table. Position is
  // measured directly off the trigger via getBoundingClientRect() instead,
  // clamped so it never bleeds off the left or right edge of the viewport.
  useLayoutEffect(() => {
    if (!open || !ref.current) { setPos(null); return; }
    const margin = 8;
    const rect = ref.current.getBoundingClientRect();
    const left = Math.min(
      Math.max(rect.left, margin),
      window.innerWidth - margin - TOOLTIP_WIDTH,
    );
    setPos({ top: rect.bottom + 4, left });
  }, [open]);

  if (!entry) return <>{term}</>;
  const id = `termtip-${slugify(entry.term)}`;

  return (
    <span ref={ref} className="relative inline-block">
      <span
        role="button"
        tabIndex={0}
        // Plain <span role="button">, not a real <button> — callers (e.g.
        // SortHeader) render Glossy inside their own <button>, and a nested
        // <button> is invalid HTML that also double-fires the ancestor's
        // onClick (a click on the term was silently re-sorting the table
        // it lives in). stopPropagation below is belt-and-suspenders for
        // any other interactive ancestor.
        className="focus-ring cursor-help underline decoration-dotted decoration-zinc-600 underline-offset-2 [text-transform:inherit]"
        aria-describedby={open ? id : undefined}
        onMouseEnter={() => setOpen(true)}
        onMouseLeave={() => setOpen(false)}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onClick={(e) => { e.stopPropagation(); setOpen((o) => !o); }}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            e.stopPropagation();
            setOpen((o) => !o);
          }
        }}
      >
        {term}
      </span>
      {open && pos && createPortal(
        <span
          ref={tipRef}
          id={id}
          role="tooltip"
          style={{ position: "fixed", top: pos.top, left: pos.left, width: TOOLTIP_WIDTH }}
          className="z-50 whitespace-normal rounded border border-zinc-700 bg-zinc-800 p-2
                     text-[11px] font-normal normal-case leading-relaxed tracking-normal
                     text-zinc-300 shadow-lg"
        >
          {glossaryDef(entry, language)}
        </span>,
        document.body,
      )}
    </span>
  );
}
