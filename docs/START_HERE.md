# Docs Guide — Start Here

You've been handed this platform and need to understand it end to end. This page tells you what's in `docs/`, why it's grouped the way it is, and — most importantly — **the order to read it in**. Don't open files randomly; each stage below builds on the last.

## How `docs/` is organized

```
docs/
├── START_HERE.md                       # this file
├── WallStreet_Trading_Platform_Plan.md # the original spec — what was planned
├── PLATFORM_STATUS.md                  # the current reality — what's actually built
├── phases/                             # how each phase was built (1 file per phase, chronological)
├── deployment/                         # how to run it — locally, tested, in production
└── superpowers/                        # internal AI-agent planning artifacts — skip unless curious
```

Two documents live at the top level on purpose: the **plan** (what was intended) and the **status** (what's true today) are the platform's two poles, and everything else — phase write-ups, deploy guides — is detail hanging off one or both of them.

## Reading order

### Stage 0 — Orientation (~15 min)
1. **[`/README.md`](../README.md)** (repo root) — architecture map, feature list, stack, quickstart. This is the 30,000-ft view; skim all of it once before anything else.

### Stage 1 — What was supposed to be built (~20 min, skim don't read cover-to-cover)
2. **[`WallStreet_Trading_Platform_Plan.md`](WallStreet_Trading_Platform_Plan.md)** — the original ~2,200-line spec, written before a line of code existed. You do **not** need to read this front to back now. Read the Table of Contents and §1–3 (Executive Summary, Architecture, Tech Stack) to get the intent behind the design. Come back to individual sections later — every phase doc and report links directly to the exact section it implements or deviates from, so you'll land here with context instead of cold.

### Stage 2 — What actually exists today (~20 min) — the most important document in this repo
3. **[`PLATFORM_STATUS.md`](PLATFORM_STATUS.md)** — read this **in full**. It's the single reference for what's built, what's deliberately deferred, what's broken, and what to watch out for, phase by phase. Pay special attention to:
   - The "Cleanly disabled" pattern note near the top (how the platform behaves with no API keys configured)
   - The **Cross-phase themes** section near the bottom — five gaps (GICS sector data, shorting, email/SMS alerting, JWT refresh, AI rate limiting) that recur across multiple phases
   - The **Go-live checklist** — non-negotiable before any real money touches this platform

### Stage 3 — Get it running (~1–2 hours, hands-on)
4. **[`deployment/DEPLOY_LOCALHOST.md`](deployment/DEPLOY_LOCALHOST.md)** — follow this yourself. Reading about the platform only gets you so far; running it end to end (backend, worker, beat, frontend) is what makes Stage 2's descriptions concrete.
5. **[`deployment/TESTING_STEPS.md`](deployment/TESTING_STEPS.md)** — run the backend and frontend test suites, then work through the manual QA checklist for at least two or three dashboard modules. This is where you'll start recognizing the codebase by touch.

### Stage 4 — How each phase was actually built (go in order — each phase builds on the last)
6. **[`phases/phase1-summary.md`](phases/phase1-summary.md)** through **[`phases/phase8-summary.md`](phases/phase8-summary.md)** — one file per phase, read in numeric order:

   | Phase | What it covers |
   |---|---|
   | [1](phases/phase1-summary.md) | Data pipeline: TimescaleDB schema, Polygon/EDGAR/FRED ingestion, Celery scheduling |
   | [2](phases/phase2-summary.md) | Analysis engine: indicators, scoring, sentiment, the data-serving API, auth |
   | [3](phases/phase3-summary.md) | AI layer: Claude-powered briefs, trade setups, chat |
   | [4](phases/phase4-summary.md) | Backtesting engine: strategies, walk-forward validation, approval checklist |
   | [5](phases/phase5-summary.md) | Execution: Alpaca integration, RiskGate, circuit breakers |
   | [6](phases/phase6-summary.md) | Dashboard: the React SPA, all 9 modules |
   | [7](phases/phase7-summary.md) | Risk management: VaR/CVaR, stress testing, live monitor |
   | [8](phases/phase8-summary.md) | Trade journal: FIFO accounting, P&L analytics, wash-sale/tax handling |

   Each file follows the same shape: **what was built → file map → verification steps (commands you can run) → known gaps → what's next**. Every file is self-contained — you can run its verification steps in isolation to prove that phase still works. Phases 1 and 2 have the deepest verification sections (they double as onboarding guides); phases 4–8 use a shorter "Live Verification" section that records the results of one specific test run rather than a full runnable checklist.

### Stage 5 — Shipping it (when you're ready to deploy)
7. **[`deployment/DEPLOY_DIGITALOCEAN.md`](deployment/DEPLOY_DIGITALOCEAN.md)** — step-by-step production deployment. Don't skip straight here — Stage 2's go-live checklist tells you *whether* you should be deploying yet, this doc only tells you *how*.

## If you only have 30 minutes

Read the repo root `README.md`, then `PLATFORM_STATUS.md` in full. That combination gives you an accurate picture of the whole platform faster than anything else in this folder.

## What to skip (for now)

`docs/superpowers/` holds planning artifacts an AI coding agent wrote for itself while building each phase (task breakdowns, specs). They're implementation history, not platform documentation — useful only if you're curious exactly how a phase was planned before it was built. Nothing you need for understanding or operating the platform lives there.

## One more thing

If you'll be writing code here, also read `/CLAUDE.md` (repo root) — it's the behavioral contract for how changes get made in this codebase (surgical diffs, no speculative abstractions, state assumptions before coding), not a platform description, but it'll save you a round of feedback on your first PR.
