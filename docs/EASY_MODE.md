# Easy Mode — Beginner-Friendly Stock Panel

*Written for review: what was built, why, and how it works. No prior investing
knowledge needed to read this document.*

---

## 1. The goal

Make the platform usable by someone with **zero stock-market knowledge**:

- Add any US stock by typing its ticker (the short code for a company —
  `AAPL` = Apple, `TSLA` = Tesla, `MSFT` = Microsoft).
- Instantly see the four numbers that matter most, each explained in plain
  English:
  | Number | Plain-English meaning |
  |---|---|
  | 💵 **Current price** | What one share costs right now |
  | 🛡️ **Support (floor)** | A price where the stock stopped falling before — buyers tend to step in here |
  | 🚧 **Resistance (ceiling)** | A price where the stock struggled to rise before — sellers tend to show up here |
  | 🎯 **Target price** | If the stock breaks above the ceiling, a common next goal |

Everything lives in a new **"Easy Mode"** page in the sidebar (✨ icon, right
under Overview).

## 2. What you'll see on the page

1. **A friendly header + input box** — "Type a ticker, e.g. AAPL" with an
   *Add stock* button. Input is validated (letters, dots, dashes only) and
   duplicates are ignored. Your list is saved in the browser, so it's still
   there when you come back.
2. **One card per stock**, containing:
   - The ticker (click it to open the full research page), the current price,
     and today's change vs. yesterday (green ▲ / red ▼). When the live quote
     stream is running, the price updates in real time and shows a small
     "live" tag; otherwise it falls back to the latest daily closing price.
   - **Four explained numbers** — price, floor, ceiling, target — each with a
     one-line description directly underneath, so no memorization is needed.
   - **A visual range bar** — a colored bar from floor (green side) to target,
     with a white marker showing where the price is *right now*. Near the
     green end = close to its floor; near the red end = close to its ceiling.
   - **A plain-English summary sentence**, auto-generated. Example:
     > 💡 AAPL is close to its floor — the area where it has stopped falling
     > before. It has been rising lately (+4.2% over the past month).
3. **Friendly error handling** — mistype a ticker (e.g. `APPL`) and the card
   says: *"We couldn't find price history for 'APPL'. Double-check the ticker
   spelling…"* with a ✕ to remove it.
4. **"About this module" guide** at the bottom (same pattern as every other
   page) explaining the concepts, with a link to the Glossary.
5. **A permanent disclaimer**: educational information only, not financial
   advice.

## 3. How the numbers are calculated (the honest details)

We deliberately chose the **classic pivot-point formula** — a real, textbook
method used by traders for decades — because it is simple enough to verify
with a calculator, and it always produces sensibly-ordered numbers.

Using the **last month (~20 trading days) of daily prices**:

```
H = highest price of the month        L = lowest price of the month
C = latest closing price              P = (H + L + C) / 3   ← the "pivot"

Support (floor)       = 2 × P − H
Resistance (ceiling)  = 2 × P − L
Target                = P + (H − L)
```

**Worked example.** Suppose over the last month a stock's high was $110, its
low was $90, and it closed today at $105:

- Pivot `P` = (110 + 90 + 105) / 3 = **$101.67**
- Support = 2 × 101.67 − 110 = **$93.33**
- Resistance = 2 × 101.67 − 90 = **$113.33**
- Target = 101.67 + (110 − 90) = **$121.67**

A useful property of this formula (and the reason we picked it): it
mathematically guarantees **support ≤ current price ≤ resistance ≤ target**,
so the visual range bar always makes sense. This ordering is covered by a
unit test.

Also computed per stock:

- **Change vs. yesterday** — latest close vs. the prior close.
- **Monthly trend** — up / down / flat, based on the price change over the
  last ~20 sessions (±2% threshold). Drives the summary sentence.

**What these numbers are NOT.** Support/resistance/target are *reference
points* derived from recent history, not predictions. Prices break through
floors and ceilings all the time. The UI says this explicitly.

## 4. What was changed (for code review)

Frontend-only change, as requested. No backend or API changes — the page
reuses the existing `/data/ohlcv` endpoint and the existing live-quote
websocket hook.

| File | Change |
|---|---|
| `frontend/src/lib/levels.ts` | **New.** Pure `computeLevels()` function: pivot formula, daily change, monthly trend. No UI, fully unit-testable. |
| `frontend/src/pages/EasyMode.tsx` | **New.** The panel: input form, per-stock cards, range bar, summary sentence, error/loading/empty states. Reads/writes the same active watchlist as the Watchlist page (`stores/watchlist.ts`) — see §4a. |
| `frontend/src/App.tsx` | Added the `/easy` route. |
| `frontend/src/nav.ts` | Added "Easy Mode" (✨ Sparkles icon) to the sidebar, right under Overview. |
| `frontend/src/content/guides.tsx` | Added the `easy` module guide (rendered by the existing `ModuleGuide` component). |
| `frontend/src/__tests__/levels.test.ts` | **New.** 5 unit tests for the level math. |
| `docs/EASY_MODE.md` | This document. |

Design decisions:

- **Frontend-only math.** The pivot formula needs only candles the API
  already serves, so no new endpoint, no migration, no caching job.
- **No chart on the card.** The full candlestick chart already exists on the
  stock detail page; every card links to it ("See full chart →"). The range
  bar communicates position-in-range more directly for a beginner.

### 4a. Ticker list: originally separate, now shared (2026-09-07)

Easy Mode originally kept its own tiny persisted store
(`stores/easylist.ts`, localStorage key `tp-easy-list`), synced
bidirectionally with the Watchlist page's store on every add/remove so the
two stayed in step. That worked for mutations but not for *initial* state:
when watchlists moved to backend-loaded state (§ watchlist persistence,
`docs/PLATFORM_STATUS.md`), Easy Mode's store had no way to learn about
symbols it didn't personally add — it kept showing whatever was left in
its own stale local state (in practice, just the hardcoded single-symbol
default) regardless of what the real watchlist now held.

Fixed by deleting `easylist.ts` and having Easy Mode read/write the active
watchlist directly (`stores/watchlist.ts`'s `lists[active]` / `addSymbol` /
`removeSymbol`) — the same symbol list the Watchlist page uses. One source
of truth, no separate list to fall out of sync.

## 5. How to try it

```bash
cd frontend
npm ci
npm test          # 29 tests, incl. 5 new level-math tests — all passing
npm run build     # tsc --noEmit + vite build — passing
npm run dev       # then log in and click "Easy Mode" in the sidebar
```

Note: cards need daily OHLCV history in the database (populated by the
ingest tasks). A ticker with no stored history shows the friendly
"couldn't find price history" message — the same thing a misspelled ticker
shows.

## 6. Known limits & sensible next steps

- **"Any US stock" = any symbol the platform ingests.** The data pipeline
  controls coverage; a valid ticker that isn't ingested yet will show the
  not-found message. A next step could be triggering on-demand ingestion when
  an unknown-but-valid ticker is added.
- The month window (20 sessions) is fixed. A weekly/quarterly toggle could be
  added later — deliberately left out to keep the beginner surface simple.
- Company names (Apple vs. AAPL) aren't shown because the current API has no
  name lookup; adding one would make the page friendlier still.
- One-click "alert me near the floor" (wiring into the existing alerts API)
  would be a natural follow-up.

---

*Not financial advice. Easy Mode is an educational view of recent price
history — always do your own research before investing.*
