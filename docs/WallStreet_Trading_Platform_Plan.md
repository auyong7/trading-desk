# Personal Wall Street Trading Platform
## Comprehensive Build Plan — Analyst Edition

**Document Version:** 1.1  
**Date:** June 2026  
**Audience:** Solo Analyst / Quant Developer  
**Scope:** Full-stack personal trading intelligence platform covering data, analysis, AI, automation, and execution

> **v1.1 Changes:** Updated Claude model IDs, added prompt caching and structured output patterns, fixed Alpaca SDK to `alpaca-py`, resolved Kafka/Celery architecture decision, added universe management, multi-timeframe framework, survivorship/look-ahead bias handling, CVaR/portfolio Greeks, authentication layer, testing strategy, and connection resilience patterns.

---

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [Platform Architecture](#2-platform-architecture)
3. [Technology Stack](#3-technology-stack)
4. [Phase 1 — Data Pipeline & Market Feed](#4-phase-1--data-pipeline--market-feed)
5. [Phase 2 — Analysis Engine](#5-phase-2--analysis-engine)
6. [Phase 3 — AI Intelligence Layer](#6-phase-3--ai-intelligence-layer)
7. [Phase 4 — Strategy & Backtesting Engine](#7-phase-4--strategy--backtesting-engine)
8. [Phase 5 — Automated Execution Engine](#8-phase-5--automated-execution-engine)
9. [Phase 6 — Dashboard & UI](#9-phase-6--dashboard--ui)
10. [Phase 7 — Risk Management System](#10-phase-7--risk-management-system)
11. [Phase 8 — Trade Journaling & Performance Analytics](#11-phase-8--trade-journaling--performance-analytics)
12. [Infrastructure & DevOps](#12-infrastructure--devops)
13. [Testing Strategy](#13-testing-strategy)
14. [API Keys & Service Accounts](#14-api-keys--service-accounts)
15. [Cost Estimation](#15-cost-estimation)
16. [Build Roadmap & Sprint Plan](#16-build-roadmap--sprint-plan)
17. [Compliance & Legal Considerations](#17-compliance--legal-considerations)
18. [Future Enhancements](#18-future-enhancements)

---

## 1. Executive Summary

This document outlines the complete plan for building a **personal, AI-powered trading platform** tailored to a Wall Street analyst workflow. The platform will consolidate real-time market data, deep technical and fundamental analysis, AI-generated trade ideas, automated strategy execution, and performance tracking into a single cohesive system.

### Core Objectives

- **Analyze** — Real-time technical, fundamental, and sentiment analysis on US equities, ETFs, and options
- **Summarize** — AI-generated daily briefings, earnings summaries, and sector rotation reports
- **Suggest** — Claude-powered trade recommendations with entry, target, stop, and thesis
- **Automate** — Rule-based and AI-driven order execution with full risk controls
- **Review** — Trade journaling, P&L attribution, and strategy performance analytics

### Design Principles

- **Data-first:** Every decision must be grounded in clean, normalized, real-time data
- **Risk-first:** No automation without hard circuit breakers and position sizing rules
- **Paper-first:** All automated strategies must be validated in paper trading before live deployment
- **Modular:** Each phase is independently deployable and testable
- **Analyst-grade:** Built for a professional who understands markets, not a retail gamification tool

---

## 2. Platform Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        FRONTEND LAYER                           │
│         React Dashboard · TradingView Charts · AI Chat          │
└───────────────────────────┬─────────────────────────────────────┘
                            │ REST / WebSocket
┌───────────────────────────▼─────────────────────────────────────┐
│                         API GATEWAY                             │
│              FastAPI · Auth · Rate Limiting · Logging           │
└──────┬─────────────┬─────────────┬──────────────┬───────────────┘
       │             │             │              │
┌──────▼──────┐ ┌────▼────┐ ┌──────▼─────┐ ┌──────▼──────┐
│  Analysis   │ │   AI    │ │  Strategy  │ │  Execution  │
│   Engine    │ │ Engine  │ │   Engine   │ │    Engine   │
└──────┬──────┘ └────┬────┘ └──────┬─────┘ └──────┬──────┘
       └─────────────┴─────────────┴──────────────┘
                            │
┌───────────────────────────▼─────────────────────────────────────┐
│                       DATA LAYER                                │
│   TimescaleDB · Redis · S3/MinIO · Kafka · PostgreSQL           │
└───────────────────────────┬─────────────────────────────────────┘
                            │
┌───────────────────────────▼─────────────────────────────────────┐
│                    EXTERNAL INTEGRATIONS                        │
│  Polygon.io · Alpaca · IBKR · SEC EDGAR · FRED · FinBERT        │
└─────────────────────────────────────────────────────────────────┘
```

### Key Architectural Decisions

| Decision | Choice | Reason |
|----------|--------|--------|
| Backend framework | FastAPI (Python) | Async support, fast, great for data APIs |
| Primary database | TimescaleDB | Purpose-built for time-series financial data |
| Cache layer | Redis | Sub-millisecond latency for live tick data |
| Message queue | Celery + Redis | Task scheduling, async jobs (Kafka excluded — over-engineered for solo use; Celery+Redis covers all ingest and scheduling needs) |
| AI provider | Anthropic Claude API | Best-in-class reasoning over structured data |
| Frontend | React + TailwindCSS | Flexible, component-based UI |
| Broker primary | Alpaca | Commission-free, REST + WebSocket, paper trading |
| Broker secondary | Interactive Brokers | Options, futures, institutional execution |

---

## 3. Technology Stack

### Backend
- **Language:** Python 3.11+
- **Web Framework:** FastAPI
- **Task Queue:** Celery + Redis (Kafka excluded — over-engineered for solo use)
- **ORM:** SQLAlchemy + Alembic
- **Data Processing:** Pandas, NumPy, Polars (for speed)
- **Technical Analysis:** TA-Lib, pandas-ta
- **Backtesting:** VectorBT, Backtrader
- **NLP/Sentiment:** FinBERT (HuggingFace), OpenAI Whisper (earnings call transcripts)
- **Broker SDK:** `alpaca-py` (current SDK; not deprecated `alpaca_trade_api`)
- **Resilience:** `tenacity` (retry + exponential backoff for broker and AI API calls)
- **Auth:** `python-jose` (JWT), `passlib[bcrypt]` (password hashing)
- **Testing:** `pytest`, `pytest-mock`, `pytest-asyncio`
- **Optimization:** `optuna` (hyperparameter search for strategies)

### Databases
- **TimescaleDB** — OHLCV time-series, tick data
- **PostgreSQL** — Trades, strategies, portfolios, users
- **Redis** — Real-time quotes, session cache, Celery broker
- **S3 / MinIO** — Historical data archive, trade logs, model artifacts

### Frontend
- **Framework:** React 18 + TypeScript
- **Styling:** TailwindCSS + shadcn/ui
- **Charts:** TradingView Lightweight Charts (price), Recharts (analytics)
- **State Management:** Zustand
- **Real-time:** WebSocket (native)

### Infrastructure
- **Containerization:** Docker + Docker Compose
- **Orchestration:** Kubernetes (optional, for scaling)
- **CI/CD:** GitHub Actions
- **Monitoring:** Prometheus + Grafana
- **Logging:** ELK Stack (Elasticsearch, Logstash, Kibana)
- **Hosting:** DigitalOcean (self-hosted for data control + cost efficiency)

### External APIs
- **Market Data:** Polygon.io, IEX Cloud, Yahoo Finance (yfinance fallback)
- **Options:** Tradier API, CBOE DataShop
- **Fundamentals:** SEC EDGAR, Macroaxis, Simplywall.st
- **Macro:** FRED (Federal Reserve), BLS
- **Sentiment:** Pushshift (Reddit), StockTwits API
- **Broker:** Alpaca Markets, Interactive Brokers (IBKR TWS API)
- **AI:** Anthropic Claude API (claude-sonnet-4)
- **News:** NewsAPI, Benzinga API

---

## 4. Phase 1 — Data Pipeline & Market Feed

**Goal:** Build a reliable, real-time and historical data foundation. Everything downstream depends on clean, normalized data.

**Estimated Duration:** 2 weeks

### 4.1 Data Sources & Coverage

#### Real-Time Feeds
| Data Type | Source | Update Frequency | Cost |
|-----------|--------|-----------------|------|
| US Stock Quotes (NBBO) | Polygon.io | Real-time (WebSocket) | $29/mo Starter |
| Options Chain | Tradier API | Real-time | Free tier available |
| Level 2 / Order Book | Polygon.io Advanced | Real-time | $79/mo |
| Futures (ES, NQ) | Alpaca | Real-time | Free |
| Crypto (BTC, ETH) | Alpaca | Real-time | Free |

#### Historical Data
| Data Type | Source | Lookback | Format |
|-----------|--------|---------|--------|
| Daily OHLCV | Polygon.io | 20+ years | REST API |
| Minute OHLCV | Polygon.io | 2 years | REST API |
| Tick data | Polygon.io | 30 days | REST API |
| Earnings history | SEC EDGAR | All time | REST API |
| Dividend history | yfinance | 10 years | Python |
| Short interest | FINRA | Weekly | Download |

#### Fundamental Data
| Data Type | Source | Frequency |
|-----------|--------|----------|
| Income statement | SEC EDGAR / yfinance | Quarterly |
| Balance sheet | SEC EDGAR / yfinance | Quarterly |
| Cash flow | SEC EDGAR / yfinance | Quarterly |
| Analyst estimates | Alpha Vantage | Weekly |
| Institutional holdings (13F) | SEC EDGAR | Quarterly |
| Insider transactions | SEC EDGAR Form 4 | Real-time |

#### Alternative Data
| Data Type | Source | Frequency |
|-----------|--------|----------|
| Earnings call transcripts | Seeking Alpha / Motley Fool | Per event |
| Reddit/WSB mentions | Pushshift / Reddit API | Hourly |
| Twitter/X volume | RapidAPI Twitter | Hourly |
| News headlines | NewsAPI / Benzinga | Real-time |
| Options flow (unusual) | Unusual Whales API | Real-time |
| Dark pool prints | FINRA ATS data | T+1 |

#### Macro Data
| Data Type | Source | Frequency |
|-----------|--------|----------|
| Fed funds rate | FRED | Per meeting |
| CPI / PCE | BLS / FRED | Monthly |
| Jobs (NFP, unemployment) | BLS | Monthly |
| Treasury yields (2Y, 10Y, 30Y) | FRED / Treasury | Daily |
| VIX | CBOE / Polygon | Real-time |
| Dollar Index (DXY) | Polygon.io | Real-time |

### 4.2 Data Pipeline Architecture

```
[Source APIs]
      │
      ▼
[Ingestion Workers] ← Celery beat scheduler
      │
      ├── Real-time: Polygon WebSocket → Redis (tick cache)
      │
      ├── Scheduled: REST polling → Celery task → TimescaleDB
      │
      └── Batch: Historical backfill → S3 → TimescaleDB
```

#### Ingestion Scripts to Build
1. `ingest/polygon_websocket.py` — Real-time quotes, trades, aggregates
2. `ingest/polygon_rest.py` — Historical OHLCV backfill
3. `ingest/options_chain.py` — Full options chain per symbol
4. `ingest/earnings_calendar.py` — Upcoming earnings dates
5. `ingest/sec_edgar.py` — 10-Q, 10-K, 8-K, Form 4 filings
6. `ingest/fred_macro.py` — Treasury yields, CPI, Fed data
7. `ingest/sentiment_scraper.py` — Reddit, news headlines
8. `ingest/unusual_whales.py` — Options flow alerts

### 4.3 Database Schema (TimescaleDB)

```sql
-- Price data (hypertable partitioned by time)
CREATE TABLE ohlcv (
    time        TIMESTAMPTZ NOT NULL,
    symbol      TEXT NOT NULL,
    open        NUMERIC,
    high        NUMERIC,
    low         NUMERIC,
    close       NUMERIC,
    volume      BIGINT,
    vwap        NUMERIC,
    timeframe   TEXT  -- '1m', '5m', '1h', '1d'
);
SELECT create_hypertable('ohlcv', 'time');
CREATE INDEX ON ohlcv (symbol, time DESC);

-- Options data
CREATE TABLE options_chain (
    time            TIMESTAMPTZ NOT NULL,
    underlying      TEXT NOT NULL,
    expiration      DATE,
    strike          NUMERIC,
    call_put        CHAR(1),
    bid             NUMERIC,
    ask             NUMERIC,
    last            NUMERIC,
    volume          INTEGER,
    open_interest   INTEGER,
    implied_vol     NUMERIC,
    delta           NUMERIC,
    gamma           NUMERIC,
    theta           NUMERIC,
    vega            NUMERIC
);

-- Fundamentals (PostgreSQL)
CREATE TABLE fundamentals (
    symbol          TEXT,
    report_date     DATE,
    period          TEXT,  -- 'Q', 'A'
    revenue         BIGINT,
    net_income      BIGINT,
    eps             NUMERIC,
    eps_estimate    NUMERIC,
    eps_beat_pct    NUMERIC,
    gross_margin    NUMERIC,
    operating_margin NUMERIC,
    debt_to_equity  NUMERIC,
    pe_ratio        NUMERIC,
    ev_ebitda       NUMERIC,
    free_cash_flow  BIGINT
);

-- Sentiment scores
CREATE TABLE sentiment (
    time        TIMESTAMPTZ NOT NULL,
    symbol      TEXT NOT NULL,
    source      TEXT,  -- 'reddit', 'news', 'twitter'
    score       NUMERIC,  -- -1.0 to +1.0
    volume      INTEGER,  -- mention count
    raw_text    TEXT
);
```

### 4.4 Universe Management

The market universe is dynamic: stocks get added/removed from indices, IPOs arrive, delistings occur, and tickers change. Without proper universe management, the screener and scanner break silently.

#### Universe Sources
| Universe | Source | Update Frequency |
|----------|--------|-----------------|
| S&P 500 constituents | Wikipedia scrape + Polygon reference | Daily |
| Russell 2000 | iShares ETF holdings (IWM) | Daily |
| Nasdaq 100 | Invesco ETF holdings (QQQ) | Daily |
| Full US listed equities | Polygon tickers endpoint | Daily |
| Custom watchlist | User-defined | Real-time |

#### Universe Events to Handle
```python
class UniverseEvent(Enum):
    ADDED        = "added"        # New constituent (IPO, index addition)
    REMOVED      = "removed"      # Delisted or index removal
    TICKER_CHANGE = "ticker_change"  # Symbol rename (e.g., FB → META)
    SPLIT        = "split"        # Forward/reverse split → adjust historical data
    SPINOFF      = "spinoff"      # New symbol, adjust parent historical price

# Nightly universe sync job
async def sync_universe():
    current = await fetch_polygon_active_tickers()
    stored  = await db.get_active_universe()
    added   = current - stored
    removed = stored - current
    for symbol in added:
        await trigger_historical_backfill(symbol)
        await db.mark_active(symbol)
    for symbol in removed:
        await db.mark_inactive(symbol, reason="delisted_or_removed")
```

#### Corporate Actions Pipeline
- **Stock splits:** Polygon provides split history via `/v3/reference/splits`. Auto-adjust all OHLCV rows for that symbol on detection.
- **Dividends:** Adjust close prices for total-return calculations. Store both adjusted and unadjusted series.
- **Ticker changes:** Maintain a `ticker_aliases` table so historical data is queryable by both old and new symbol.
- **Delistings:** Mark symbol `is_active = false`; retain all history for backtesting.

#### Schema addition
```sql
CREATE TABLE universe_events (
    event_date  DATE NOT NULL,
    symbol      TEXT NOT NULL,
    event_type  TEXT NOT NULL,  -- 'added', 'removed', 'split', 'ticker_change'
    detail      JSONB,          -- e.g., {"ratio": 4, "new_symbol": "META"}
    processed   BOOLEAN DEFAULT false
);

CREATE TABLE ticker_aliases (
    old_symbol  TEXT NOT NULL,
    new_symbol  TEXT NOT NULL,
    effective   DATE NOT NULL,
    PRIMARY KEY (old_symbol, effective)
);
```

### 4.5 Data Quality & Validation

- **Missing data checks:** Alert if symbol has > 5 consecutive missing candles during market hours
- **Outlier detection:** Flag price moves > 20% in a single candle as potential bad ticks
- **Corporate actions:** Auto-adjust historical data for splits and dividends
- **Deduplication:** Upsert on (time, symbol, timeframe) to prevent duplicates
- **Latency monitoring:** Track and alert if feed latency > 500ms

### 4.6 Deliverables for Phase 1

- [ ] TimescaleDB + PostgreSQL + Redis running locally (Docker)
- [ ] Polygon.io WebSocket connected, quotes streaming into Redis
- [ ] Historical OHLCV backfill script (10 years of daily data) with split/dividend adjustment
- [ ] Universe management: nightly sync, ticker alias table, delisting handler
- [ ] Earnings calendar ingestion (next 30 days)
- [ ] SEC EDGAR Form 4 (insider transactions) parser
- [ ] FRED macro data ingestion
- [ ] Basic data health dashboard (missing data, latency, errors)

---

## 5. Phase 2 — Analysis Engine

**Goal:** Automated scoring of every symbol across technical, fundamental, and sentiment dimensions. Output a single composite Bull/Bear Score (0–100) per ticker.

**Estimated Duration:** 2 weeks

### 5.1 Technical Analysis Module

**Library:** `pandas-ta` (primary), `TA-Lib` (fallback)

#### Indicators to Implement

**Trend**
- EMA 9, 21, 50, 200 (crossover signals)
- ADX (Average Directional Index) — trend strength
- Supertrend indicator
- Ichimoku Cloud (Tenkan, Kijun, Senkou spans)

**Momentum**
- RSI (14) with overbought/oversold zones
- MACD (12, 26, 9) — histogram, signal crossovers
- Stochastic Oscillator (14, 3)
- Williams %R
- Rate of Change (ROC)

**Volume**
- VWAP (Volume Weighted Average Price)
- OBV (On-Balance Volume)
- A/D Line (Accumulation/Distribution)
- Volume Profile (POC, Value Area)
- Relative Volume (vs 20-day average)

**Volatility**
- Bollinger Bands (20, 2) — squeeze detection
- ATR (Average True Range) — for stop placement
- Historical Volatility (HV) vs Implied Volatility (IV)
- Keltner Channels

**Support / Resistance**
- Pivot Points (daily, weekly, monthly)
- 52-week high/low proximity
- Round number levels

#### Pattern Recognition

```python
# Patterns to detect using TA-Lib
PATTERNS = [
    'CDL_DOJI', 'CDL_HAMMER', 'CDL_ENGULFING',
    'CDL_MORNING_STAR', 'CDL_EVENING_STAR',
    'CDL_HARAMI', 'CDL_SHOOTING_STAR',
    # Chart patterns (custom)
    'CUP_AND_HANDLE', 'HEAD_AND_SHOULDERS',
    'DOUBLE_BOTTOM', 'DOUBLE_TOP',
    'BULL_FLAG', 'BEAR_FLAG',
    'ASCENDING_TRIANGLE', 'WEDGE_BREAKOUT'
]
```

#### Technical Scoring Algorithm

```
Technical Score (0-100) =
    Trend Component (30%) +
    Momentum Component (25%) +
    Volume Confirmation (20%) +
    Pattern Recognition (15%) +
    Support/Resistance (10%)

Each component scored 0-100, weighted, then combined.
```

### 5.2 Fundamental Analysis Module

#### Valuation Models
1. **DCF (Discounted Cash Flow)** — 5-year projection, WACC-based discount
2. **Comparable Analysis** — P/E, EV/EBITDA, P/S vs sector median
3. **PEG Ratio** — Growth-adjusted valuation screen
4. **Graham Number** — Conservative intrinsic value
5. **Altman Z-Score** — Bankruptcy risk (financial health)

#### Earnings Quality Checks
- EPS beat/miss percentage vs analyst consensus
- Revenue growth (YoY, QoQ)
- Gross margin expansion/contraction trend
- Operating leverage analysis
- Free cash flow conversion (FCF / Net Income)
- Earnings revision direction (up vs down)

#### Balance Sheet Health
- Debt-to-equity ratio vs sector
- Current ratio (liquidity)
- Interest coverage ratio
- Cash runway (if pre-profit company)
- Buyback yield + dividend yield

#### Fundamental Scoring Algorithm

```
Fundamental Score (0-100) =
    Valuation vs Intrinsic Value (25%) +
    Earnings Quality & Growth (30%) +
    Balance Sheet Health (20%) +
    Management Efficiency (15%) +
    Analyst Consensus Direction (10%)
```

### 5.3 Sentiment Analysis Module

#### News Sentiment (FinBERT)
- Ingest news headlines for each symbol every 15 minutes
- Run through `ProsusAI/finbert` model (finance-tuned BERT)
- Score: Positive / Neutral / Negative → convert to -1.0 to +1.0
- Track 7-day rolling sentiment trend

#### Social Sentiment
- Reddit (r/WallStreetBets, r/stocks, r/investing) mention volume
- Twitter/X ticker cashtag ($TSLA) volume spike detection
- StockTwits bullish/bearish ratio
- Sentiment velocity: is it accelerating or decelerating?

#### Earnings Call NLP
- Transcribe audio via OpenAI Whisper
- Key phrase extraction: guidance language, management tone
- Management sentiment score: confident vs hedging language
- YoY tone comparison: is CEO more or less bullish than last quarter?

#### Options Flow (Smart Money Proxy)
- Unusual call/put sweeps > $100K premium
- OTM call buying (speculative bullish bets)
- Dark pool prints above VWAP
- Put/Call ratio vs 30-day average (fear gauge)

#### Sentiment Scoring Algorithm

```
Sentiment Score (0-100) =
    News Sentiment (30%) +
    Social Volume & Tone (20%) +
    Options Flow Signal (30%) +
    Insider Transactions (20%)
```

### 5.4 Multi-Timeframe (MTF) Analysis Framework

A single-timeframe score is insufficient: a stock can be a strong daily buy but in a weekly downtrend. MTF resolves conflicting signals.

#### Timeframe Hierarchy
```
Monthly (1M)   → Primary trend direction (regime filter)
Weekly  (1W)   → Secondary trend + major S/R levels
Daily   (1D)   → Entry/exit timing + score generation
4-Hour  (4H)   → Intraday swing entry precision
1-Hour  (1H)   → Intraday scalp / short-duration swings
```

#### MTF Score Aggregation
```python
def mtf_score(symbol: str) -> MTFScore:
    scores = {
        "1M": compute_technical_score(symbol, "1M"),
        "1W": compute_technical_score(symbol, "1W"),
        "1D": compute_technical_score(symbol, "1D"),
        "4H": compute_technical_score(symbol, "4H"),
    }

    # Higher timeframes vote with more weight
    weights = {"1M": 0.30, "1W": 0.30, "1D": 0.25, "4H": 0.15}
    composite = sum(scores[tf] * w for tf, w in weights.items())

    # Alignment bonus: if all TFs agree direction, boost conviction
    all_bullish = all(s > 60 for s in scores.values())
    all_bearish = all(s < 40 for s in scores.values())
    alignment = "aligned_bull" if all_bullish else "aligned_bear" if all_bearish else "mixed"

    return MTFScore(composite=composite, by_timeframe=scores, alignment=alignment)
```

**Alignment rule:** Only generate trade setups when at least 3 of 4 timeframes agree direction. Mixed alignment = wait.

#### Market Regime Detection
The composite scoring weights should shift based on market regime. In strong trend environments, technicals dominate; in range-bound choppy markets, fundamentals and sentiment matter more.

```python
class MarketRegime(Enum):
    TRENDING_BULL  = "trending_bull"   # ADX > 25, SPY above 200 EMA
    TRENDING_BEAR  = "trending_bear"   # ADX > 25, SPY below 200 EMA
    RANGE_BOUND    = "range_bound"     # ADX < 20, VIX 15–25
    HIGH_VOL_RISK  = "high_vol_risk"   # VIX > 30, broad selling

REGIME_WEIGHTS = {
    MarketRegime.TRENDING_BULL:  {"tech": 0.45, "fundamental": 0.30, "sentiment": 0.25},
    MarketRegime.TRENDING_BEAR:  {"tech": 0.45, "fundamental": 0.35, "sentiment": 0.20},
    MarketRegime.RANGE_BOUND:    {"tech": 0.30, "fundamental": 0.45, "sentiment": 0.25},
    MarketRegime.HIGH_VOL_RISK:  {"tech": 0.25, "fundamental": 0.45, "sentiment": 0.30},
}
```

The regime is detected nightly using SPY, VIX, and ADX readings and stored in Redis for the session.

### 5.5 Composite Bull/Bear Score

```
Final Score (0-100) =
    Technical Score  × regime_weights["tech"] +
    Fundamental Score × regime_weights["fundamental"] +
    Sentiment Score   × regime_weights["sentiment"]

# Default weights (TRENDING_BULL regime, the most common regime):
#   Technical × 0.45 + Fundamental × 0.30 + Sentiment × 0.25

Score Interpretation:
  0–20   → Strong Bear (High conviction short)
  21–40  → Mild Bear (Cautious / avoid)
  41–59  → Neutral (Wait for catalyst)
  60–79  → Mild Bull (Watch / small position)
  80–100 → Strong Bull (High conviction long)
```

### 5.6 Screener & Scanner

Build a real-time scanner that filters the entire US market (5,000+ symbols) by:

- Bull/Bear Score threshold
- Sector / Industry filter
- Market cap tier (Mega, Large, Mid, Small, Micro)
- Specific indicator triggers (RSI oversold, MACD crossover, etc.)
- Unusual volume (> 2x 20-day average)
- Earnings date proximity (within 5 trading days)
- 52-week high/low breakout
- Options unusual activity

**Pre-built scan templates:**
1. `High-Score Momentum` — Score > 75, volume > 1.5x average, trending up
2. `Earnings Breakout` — Strong beat + technical breakout within 5 days
3. `Oversold Quality` — Score > 60 fundamental, RSI < 35, near 52-week low
4. `Options Flow Surge` — Unusual call sweeps + score > 60
5. `Sector Leader` — Top 10% score within each GICS sector

### 5.7 Deliverables for Phase 2

- [ ] Full TA module with all indicators per symbol, per timeframe
- [ ] Multi-timeframe score aggregation (1M, 1W, 1D, 4H) with alignment signal
- [ ] Market regime detector (TRENDING_BULL / BEAR / RANGE_BOUND / HIGH_VOL_RISK)
- [ ] Fundamental scoring model with DCF calculator
- [ ] FinBERT sentiment pipeline (news headlines → score)
- [ ] Options flow anomaly detector
- [ ] Composite Bull/Bear Score engine (live, regime-weighted, per symbol)
- [ ] Pre-market scanner that runs at 6:30 AM ET daily
- [ ] 5 pre-built scan templates

---

## 6. Phase 3 — AI Intelligence Layer

**Goal:** Transform raw data and scores into analyst-quality insights using Claude. This is the highest-leverage layer — it synthesizes everything into actionable intelligence.

**Estimated Duration:** 1.5 weeks

### 6.1 AI Architecture

#### Model Tier Strategy

Not all tasks need the same model. Using the right tier cuts API costs by 60–80% while maintaining quality where it matters.

| Task | Model | Reason |
|------|-------|--------|
| Daily brief, earnings playbook, portfolio risk | `claude-sonnet-4-6` | Complex multi-step reasoning |
| Trade setup generator | `claude-sonnet-4-6` | Needs nuanced judgment |
| Quick score interpretation, alert summaries | `claude-haiku-4-5-20251001` | Simple structured output, low latency |
| AI trade chat (casual queries) | `claude-haiku-4-5-20251001` | Interactive, cost-sensitive |
| AI trade chat (deep analysis queries) | `claude-sonnet-4-6` | Route based on query complexity |

#### Prompt Caching (Critical for Cost Control)

The system prompt and static market context are the same across most calls. Without caching, you pay full token cost per request. With prompt caching, cached tokens cost 90% less.

```python
# ai/claude_client.py
import anthropic

client = anthropic.Anthropic()

# Mark the system prompt and static context as cacheable
# Cache TTL: 5 minutes (sufficient for most market data freshness)
CACHED_SYSTEM_BLOCK = {
    "type": "text",
    "text": ANALYST_SYSTEM_PROMPT,
    "cache_control": {"type": "ephemeral"}  # Anthropic prompt caching
}

async def get_trade_setup(symbol: str, market_data: dict) -> dict:
    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1500,
        system=[CACHED_SYSTEM_BLOCK],          # cached portion
        messages=[{
            "role": "user",
            "content": build_trade_setup_prompt(symbol, market_data)  # dynamic portion
        }]
    )
    return parse_structured_response(response)
```

**Estimated savings:** Pre-market brief runs daily on 10+ symbols. Each call has ~2K token system prompt. Without caching: 10 × 2K × $3/MTok = $0.06/day = ~$22/year. With caching: ~$2.20/year. At scale across all AI features, caching saves $100–200/month.

#### Structured Outputs via Tool Use

Parse-from-text is fragile. Use Claude's tool use to get guaranteed-schema JSON responses.

```python
TRADE_SETUP_TOOL = {
    "name": "submit_trade_setup",
    "description": "Submit a structured trade setup analysis",
    "input_schema": {
        "type": "object",
        "properties": {
            "thesis":           {"type": "string"},
            "entry_low":        {"type": "number"},
            "entry_high":       {"type": "number"},
            "target_primary":   {"type": "number"},
            "target_stretch":   {"type": "number"},
            "stop_loss":        {"type": "number"},
            "risk_reward":      {"type": "number"},
            "confidence":       {"type": "string", "enum": ["High", "Medium", "Low"]},
            "key_risks":        {"type": "array", "items": {"type": "string"}},
            "position_size_pct":{"type": "number"},
            "options_strategy": {"type": "string"}
        },
        "required": ["thesis", "entry_low", "entry_high", "target_primary",
                     "stop_loss", "risk_reward", "confidence", "key_risks"]
    }
}

async def get_trade_setup(symbol: str, market_data: dict) -> dict:
    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1500,
        system=[CACHED_SYSTEM_BLOCK],
        tools=[TRADE_SETUP_TOOL],
        tool_choice={"type": "tool", "name": "submit_trade_setup"},  # force tool use
        messages=[{"role": "user", "content": build_trade_setup_prompt(symbol, market_data)}]
    )
    # Response is guaranteed-schema JSON — no parsing fragility
    tool_use_block = next(b for b in response.content if b.type == "tool_use")
    return tool_use_block.input
```

#### Core Pattern
```python
async def ai_analyze(symbol: str, context: dict) -> AIInsight:
    prompt = build_prompt(symbol, context)
    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1500,
        system=[CACHED_SYSTEM_BLOCK],
        messages=[{"role": "user", "content": prompt}]
    )
    return parse_ai_response(response)
```

### 6.2 AI Features

#### Pre-Market Daily Brief (6:45 AM ET)
Auto-generated every morning before market open:

```
Contents:
  • Macro overnight (futures, Asia/Europe moves, key headlines)
  • Fed/macro calendar for the day
  • Top 5 earnings reports today + AI preview for each
  • Top 10 watchlist stocks — current score, catalyst, setup
  • Sector rotation observation (which sectors see inflow/outflow)
  • Options market sentiment (put/call ratio, VIX level/trend)
  • Key levels to watch (S&P 500, Nasdaq, key ETFs)
```

#### Trade Setup Generator
Triggered on demand or when a stock crosses score thresholds:

```
Input:  Symbol + timeframe preference
Output:
  • Trade thesis (2-3 sentences, analyst-quality)
  • Entry zone (price range, not just single price)
  • Primary target (with % gain)
  • Stretch target (if thesis plays out fully)
  • Stop loss level (with rationale)
  • Risk/reward ratio
  • Confidence level (High / Medium / Low) with reasoning
  • Key risks that would invalidate the thesis
  • Suggested position size (% of portfolio)
  • Best options strategy if applicable (covered call, debit spread, etc.)
```

#### Earnings Playbook (per event)
Generated 48 hours before each earnings report:

```
  • Revenue & EPS consensus vs whisper numbers
  • Historical beat/miss rate (last 8 quarters)
  • Post-earnings average move (±%)
  • Implied move from options pricing (IV crush analysis)
  • Options strategy recommendation (straddle, iron condor, directional)
  • Key metrics to watch beyond headline EPS
  • Management language patterns from prior calls
  • Suggested trade: pre-earnings play + post-earnings reaction play
```

#### Portfolio Risk Analyst
On-demand portfolio-wide analysis:

```
  • Sector concentration breakdown (over/underweight vs S&P 500)
  • Factor exposures (growth vs value, large vs small, domestic vs intl)
  • Correlation matrix — identify hidden correlated risk
  • Beta-adjusted portfolio risk
  • Scenario analysis: "What happens to your portfolio if..."
      - Tech selloff (-15%)
      - Interest rates spike +100bps
      - Recession scenario
      - Dollar strengthens 10%
  • Recommended hedges (puts, VIX products, sector rotation)
```

#### Sector Rotation Radar (Weekly)
Every Sunday evening:

```
  • Capital flow analysis: which sectors gained/lost institutional money
  • Relative strength ranking across all 11 GICS sectors
  • Economic cycle positioning recommendation
  • Top 3 sectors to overweight, top 3 to underweight
  • Emerging themes and catalyst calendar for the week
```

#### AI Trade Chat (Interactive)
A conversational interface where you can ask anything:

```
Example queries:
  "What's the setup on NVDA heading into next week?"
  "Compare MSFT vs GOOG fundamentals right now"
  "Is the tech sector overbought relative to history?"
  "What's the best options strategy for TSLA earnings?"
  "Show me all stocks with RSI < 30 and score > 65"
  "Explain why my AAPL position is underperforming SPY"
  "What insider buying happened this week in energy?"
```

### 6.3 Prompt Engineering Standards

**System Prompt (Analyst Persona):**
```
You are an elite Wall Street analyst with deep expertise in equity research,
technical analysis, options strategy, and quantitative methods. You have access
to real-time market data, fundamentals, and sentiment signals.

Always structure your analysis as:
1. Bottom-line conclusion first (what to do)
2. Supporting evidence (why)
3. Key risks (what could go wrong)
4. Specific levels (where — entry, target, stop)

Be direct, precise, and quantitative. Use analyst-grade language.
Avoid vague statements. Every recommendation must have a clear rationale.
```

**Data injection pattern:**
- Always pass structured JSON data, not raw numbers
- Include context: market regime, sector trend, macro backdrop
- Include your own score as a prior to anchor the AI's reasoning

### 6.4 Claude API Integration

```python
# ai/claude_client.py
import anthropic
from tenacity import retry, stop_after_attempt, wait_exponential

client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from env

SONNET = "claude-sonnet-4-6"    # complex analysis
HAIKU  = "claude-haiku-4-5-20251001"  # fast/cheap tasks

CACHED_SYSTEM = [{"type": "text", "text": ANALYST_SYSTEM_PROMPT,
                  "cache_control": {"type": "ephemeral"}}]

class ClaudeAnalyst:

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
    def get_trade_setup(self, symbol: str, market_data: dict) -> dict:
        response = client.messages.create(
            model=SONNET,
            max_tokens=1500,
            system=CACHED_SYSTEM,
            tools=[TRADE_SETUP_TOOL],
            tool_choice={"type": "tool", "name": "submit_trade_setup"},
            messages=[{"role": "user",
                       "content": build_trade_setup_prompt(symbol, market_data)}]
        )
        return next(b for b in response.content if b.type == "tool_use").input

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
    def generate_daily_brief(self, market_context: dict) -> str:
        response = client.messages.create(
            model=SONNET, max_tokens=2500,
            system=CACHED_SYSTEM,
            messages=[{"role": "user", "content": build_daily_brief_prompt(market_context)}]
        )
        return response.content[0].text

    def chat(self, messages: list, live_data: dict, is_complex: bool = False) -> str:
        model = SONNET if is_complex else HAIKU  # route by query complexity
        response = client.messages.create(
            model=model, max_tokens=1000,
            system=CACHED_SYSTEM,
            messages=messages
        )
        return response.content[0].text
```

**Retry rationale:** Claude API occasionally returns 529 (overload) or 529. Exponential backoff with 3 attempts handles transient failures without blocking the trading workflow. Use `tenacity` for this — don't roll your own retry loop.

### 6.5 Deliverables for Phase 3

- [ ] Claude API integration (claude_client.py)
- [ ] Pre-market daily brief generator (automated, 6:45 AM ET)
- [ ] Trade setup generator (on-demand + auto-trigger at score > 75)
- [ ] Earnings playbook generator (48hr pre-event)
- [ ] Portfolio risk analyzer (on-demand)
- [ ] AI trade chat interface (interactive)
- [ ] Sector rotation weekly report (Sunday auto-run)
- [ ] Prompt library (versioned, A/B testable)

---

## 7. Phase 4 — Strategy & Backtesting Engine

**Goal:** Rigorously test all trading strategies on historical data before any live capital deployment.

**Estimated Duration:** 2 weeks

### 7.1 Backtesting Framework

**Primary Library:** VectorBT (fast, vectorized, ideal for parameter sweeps)
**Secondary Library:** Backtrader (event-driven, better for complex strategies)
**Cloud Option:** QuantConnect (full institutional-grade, LEAN engine)

### 7.2 Strategy Types to Support

#### Category 1 — Trend Following
- EMA crossover strategies (e.g., 9/21 EMA cross)
- Momentum breakout (52-week high breakout with volume confirmation)
- Trend + RSI pullback (trend up, RSI dips to 40, enter long)

#### Category 2 — Mean Reversion
- Bollinger Band extremes + RSI divergence
- Sector rotation: sell strongest, buy weakest (weekly rebalancing)
- Earnings gap fade (fade the initial reaction after 2 days)

#### Category 3 — Event-Driven
- Pre-earnings IV run-up (buy 14 days out, sell day before)
- Post-earnings breakout (buy close day after if stock beats + breaks out)
- Dividend capture strategy
- Fed announcement plays (buy quality tech the day before dovish meetings)

#### Category 4 — AI-Driven
- Trade when AI score crosses 75 (bullish) or drops below 25 (bearish)
- Combine AI score + technical confirmation before entry
- AI-suggested setups with auto-execution

#### Category 5 — Options Strategies
- Covered call writing on long equity holdings
- Cash-secured puts on high-conviction names
- Iron condor on high-IV stocks (post-earnings)
- Long debit spreads on high-conviction directional plays

### 7.3 Bias Prevention (Critical)

These are the two most common sources of unrealistically optimistic backtests.

#### Survivorship Bias
Testing only against currently-listed stocks systematically overstates returns: you implicitly exclude all the stocks that went bankrupt or were delisted during your test period. The universe in 2015 contained hundreds of names that no longer exist.

**Fix:** Use the `universe_events` table (Phase 1) to reconstruct the correct universe *as of each test date*. A stock that was delisted in 2019 should be excluded from any test running past that delisting date, but included for dates before it.

```python
def get_tradeable_universe(as_of_date: date) -> list[str]:
    """Return symbols that were actively listed on the given date."""
    return db.query("""
        SELECT DISTINCT symbol FROM universe_events
        WHERE event_date <= :d
        AND symbol NOT IN (
            SELECT symbol FROM universe_events
            WHERE event_type = 'removed' AND event_date <= :d
        )
    """, d=as_of_date)
```

#### Look-Ahead Bias in Fundamentals
Quarterly earnings reports are filed weeks after the quarter ends (10-Q due 45 days after quarter-end). Using Q1 earnings data on April 1 is look-ahead bias — that report wasn't available until mid-May.

**Fix:** Always access fundamentals using the `report_date` (filing date), not the quarter end date.

```python
def get_fundamentals_as_of(symbol: str, as_of_date: date) -> dict:
    """Return the most recent fundamentals that were *publicly available* on as_of_date."""
    return db.query("""
        SELECT * FROM fundamentals
        WHERE symbol = :s AND report_date <= :d
        ORDER BY report_date DESC LIMIT 1
    """, s=symbol, d=as_of_date)
```

#### Market Impact & Realistic Slippage
For any position > 0.5% of the stock's average daily volume, assume additional slippage:

```python
SLIPPAGE_TABLE = {
    "mega_cap":  0.001,   # < 0.1% ADV → 0.1% slippage
    "large_cap": 0.002,   # Standard assumption
    "mid_cap":   0.005,   # Wider spreads
    "small_cap": 0.015,   # Illiquid, meaningful impact
    "micro_cap": 0.030,   # Assume 3% additional friction
}
```

Do not test small/micro-cap strategies without market-impact modeling. Backtest Sharpe ratios above 3.0 on small-cap universes are almost always a product of unrealistic fill assumptions.

### 7.4 Backtesting Standards

#### Configuration Template
```python
backtest_config = {
    "strategy": "EMA_9_21_Crossover",
    "universe": ["AAPL", "MSFT", "GOOGL", "NVDA"],  # or use screener output
    "start_date": "2018-01-01",
    "end_date": "2024-12-31",
    "timeframe": "1d",
    "initial_capital": 100_000,
    "position_size": 0.05,         # 5% of portfolio per trade
    "max_positions": 10,
    "commission": 0.001,           # 0.1% per trade (realistic)
    "slippage": 0.002,             # 0.2% per trade (realistic)
    "stop_loss_pct": 0.07,         # 7% hard stop
    "take_profit_pct": 0.20,       # 20% take profit
}
```

#### Required Metrics
| Metric | Minimum Threshold |
|--------|-----------------|
| Annual Return | > S&P 500 benchmark |
| Sharpe Ratio | > 1.5 |
| Sortino Ratio | > 2.0 |
| Maximum Drawdown | < 20% |
| Win Rate | > 45% (with R/R > 2:1) |
| Profit Factor | > 1.5 |
| Calmar Ratio | > 1.0 |
| Avg Win / Avg Loss | > 2.0 |

#### Validation Protocol
1. **In-sample period:** 2015–2021 (optimization)
2. **Out-of-sample period:** 2022–present (validation)
3. **Walk-forward analysis:** 12-month optimization window, 3-month test window
4. **Monte Carlo simulation:** 1,000 runs to assess drawdown distribution
5. **Stress testing:** 2008 crisis, 2020 COVID crash, 2022 rate hike cycle

### 7.5 Parameter Optimization

```python
# Use Optuna for hyperparameter search
import optuna

def objective(trial):
    ema_fast = trial.suggest_int("ema_fast", 5, 20)
    ema_slow = trial.suggest_int("ema_slow", 21, 100)
    rsi_threshold = trial.suggest_float("rsi_threshold", 25, 45)

    results = run_backtest(ema_fast, ema_slow, rsi_threshold)
    return results["sharpe_ratio"]

study = optuna.create_study(direction="maximize")
study.optimize(objective, n_trials=500)
```

**Warning:** Always validate optimized parameters out-of-sample. Overfitting is the #1 backtesting failure mode.

### 7.6 Backtesting Dashboard

- Interactive results viewer (equity curve, drawdown chart)
- Trade-by-trade log with entry/exit rationale
- Monthly/annual returns heatmap
- Comparison vs SPY benchmark
- Parameter sensitivity analysis (how much does changing X affect Sharpe?)

### 7.7 Deliverables for Phase 4

- [ ] VectorBT integration for fast backtesting
- [ ] Point-in-time universe reconstruction (survivorship bias fix)
- [ ] Point-in-time fundamentals access (look-ahead bias fix)
- [ ] Market-impact slippage model by market cap tier
- [ ] 10 pre-built strategy templates (across all 5 categories)
- [ ] Walk-forward validation framework
- [ ] Monte Carlo simulation module
- [ ] Parameter optimization with Optuna
- [ ] Backtesting dashboard (equity curve, metrics, trade log)
- [ ] Strategy approval checklist (must pass all thresholds before live)

---

## 8. Phase 5 — Automated Execution Engine

**Goal:** Execute trading strategies automatically with institutional-grade risk controls.

**Estimated Duration:** 2.5 weeks

### 8.1 Broker Integration

#### Primary: Alpaca Markets

> **Important:** Use the current `alpaca-py` SDK (v0.x+), not the deprecated `alpaca_trade_api` package. The old SDK is unmaintained and incompatible with newer Alpaca API features.

```python
# alpaca_client.py
from alpaca.trading.client import TradingClient
from alpaca.trading.requests import (
    MarketOrderRequest, LimitOrderRequest, StopLimitOrderRequest,
    TakeProfitRequest, StopLossRequest
)
from alpaca.trading.enums import OrderSide, TimeInForce, OrderClass

class AlpacaExecutor:
    def __init__(self, paper: bool = True):
        self.client = TradingClient(API_KEY, SECRET_KEY, paper=paper)

    def submit_order(self, symbol: str, qty: int, side: OrderSide,
                     limit_price: float = None):
        if limit_price:
            req = LimitOrderRequest(symbol=symbol, qty=qty, side=side,
                                    limit_price=limit_price,
                                    time_in_force=TimeInForce.DAY)
        else:
            req = MarketOrderRequest(symbol=symbol, qty=qty, side=side,
                                     time_in_force=TimeInForce.DAY)
        return self.client.submit_order(req)

    def submit_bracket(self, symbol: str, qty: int, side: OrderSide,
                       limit_price: float, take_profit: float, stop_loss: float):
        req = LimitOrderRequest(
            symbol=symbol, qty=qty, side=side,
            limit_price=limit_price, time_in_force=TimeInForce.DAY,
            order_class=OrderClass.BRACKET,
            take_profit=TakeProfitRequest(limit_price=take_profit),
            stop_loss=StopLossRequest(stop_price=stop_loss)
        )
        return self.client.submit_order(req)

    def handle_partial_fill(self, order_id: str) -> None:
        order = self.client.get_order_by_id(order_id)
        filled_qty = int(order.filled_qty)
        remaining  = int(order.qty) - filled_qty
        # Partial fills are tracked; remaining qty retried or cancelled per strategy config
        if remaining > 0 and order.status not in ("canceled", "expired"):
            trade_logger.warning(f"Partial fill: {symbol} {filled_qty}/{order.qty}")
```

#### WebSocket Feed Resilience

The data feed WebSocket will disconnect. Without reconnect logic, the platform goes blind mid-session.

```python
# ingest/polygon_websocket.py
import asyncio, websockets, json

class PolygonFeed:
    def __init__(self, symbols: list[str]):
        self.symbols = symbols
        self.reconnect_delay = 1  # seconds, doubles on each failure

    async def connect_with_retry(self):
        while True:
            try:
                async with websockets.connect(WS_URL) as ws:
                    await self.authenticate(ws)
                    await self.subscribe(ws, self.symbols)
                    self.reconnect_delay = 1  # reset on successful connect
                    async for message in ws:
                        await self.process(json.loads(message))
            except (websockets.ConnectionClosed, OSError) as e:
                logger.warning(f"WebSocket disconnected: {e}. Reconnecting in {self.reconnect_delay}s")
                await asyncio.sleep(self.reconnect_delay)
                self.reconnect_delay = min(self.reconnect_delay * 2, 60)  # cap at 60s
```

#### Secondary: Interactive Brokers (IBKR)
```python
# ibkr_client.py
from ibapi.client import EClient
from ibapi.wrapper import EWrapper

class IBKRExecutor(EWrapper, EClient):
    # For options, futures, and more complex order types
    # Requires TWS or IB Gateway running locally
    pass
```

### 8.2 Order Types Supported

| Order Type | Use Case |
|-----------|---------|
| Market | Quick entry when conviction is high and spread is tight |
| Limit | Standard entry with price discipline |
| Stop | Protective stop loss (becomes market at trigger) |
| Stop-Limit | Stop loss with slippage protection |
| OCO (One-Cancels-Other) | Target + stop in one order |
| Trailing Stop | Lock in profits as price moves favorably |
| Bracket | Entry + target + stop in one instruction |

### 8.3 Position Sizing Engine

```python
# risk/position_sizing.py

def calculate_position_size(
    portfolio_value: float,
    entry_price: float,
    stop_price: float,
    risk_per_trade_pct: float = 0.02  # Default: risk 2% of portfolio
) -> int:
    """
    Kelly Criterion / Fixed Fractional position sizing.
    Risk a fixed % of portfolio per trade, sized by stop distance.
    """
    dollar_risk = portfolio_value * risk_per_trade_pct
    stop_distance = abs(entry_price - stop_price)
    shares = int(dollar_risk / stop_distance)

    # Apply max position cap (never > 10% of portfolio in one stock)
    max_shares = int((portfolio_value * 0.10) / entry_price)
    return min(shares, max_shares)
```

### 8.4 Risk Controls (Non-Negotiable)

These controls run on every order before submission. A failed check blocks the order.

#### Pre-Trade Risk Checks
```python
class RiskGate:
    def check_all(self, order: Order, portfolio: Portfolio) -> RiskResult:
        checks = [
            self.check_daily_loss_limit(portfolio),      # Halt if -3% day
            self.check_position_size(order, portfolio),  # Max 10% per stock
            self.check_sector_concentration(portfolio),  # Max 40% per sector
            self.check_earnings_blackout(order),         # No new positions 2 days pre-earnings
            self.check_market_hours(order),              # No off-hours market orders
            self.check_liquidity(order),                 # Min avg volume 500K shares/day
            self.check_spread(order),                    # Max bid-ask spread 0.5%
            self.check_portfolio_beta(portfolio),        # Beta-weighted exposure limit
            self.check_correlation(order, portfolio),    # No 2 positions > 0.85 correlation
            self.check_drawdown(portfolio),              # Halt if portfolio drawdown > 15%
        ]
        return RiskResult(all_passed=all(c.passed for c in checks), checks=checks)
```

#### Hard Limits Table
| Control | Limit | Action if Breached |
|---------|-------|-------------------|
| Max position size | 10% of portfolio | Order rejected |
| Max sector exposure | 40% of portfolio | Order rejected |
| Daily loss limit | -3% of portfolio | All automation halted until next day |
| Portfolio drawdown | -15% from peak | All automation halted, alert sent |
| Pre-earnings blackout | 2 trading days | New position entry blocked |
| Minimum liquidity | 500K shares/day avg | Order rejected |
| Max bid-ask spread | 0.5% | Order rejected |
| Correlation limit | 0.85 between positions | Alert + optional rejection |
| Beta exposure | Portfolio beta < 1.5 | Alert + position reduction suggestion |

### 8.5 Execution Workflow

```
Signal Generated (by strategy or AI)
         │
         ▼
Pre-Trade Risk Check (RiskGate)
         │
    ┌────┴────┐
  PASS      FAIL
    │          └─→ Log rejection reason, alert analyst
    ▼
Position Sizing Engine
         │
         ▼
Order Construction (type, price, quantity)
         │
         ▼
Broker Submission (Alpaca / IBKR)
         │
         ▼
Order Monitoring (fill confirmation, partial fills)
         │
         ▼
Position Tracking (P&L, stop management)
         │
         ▼
Exit Management (target hit, stop hit, or manual)
         │
         ▼
Trade Journal Entry (auto-logged)
```

### 8.6 Alert System

Alerts sent via multiple channels:
- **Email** (all alerts)
- **SMS/Push notification** (high priority: stops hit, circuit breakers)
- **Slack/Telegram bot** (all trading activity)
- **Dashboard notification** (all activity)

#### Alert Types
| Alert | Priority | Channel |
|-------|---------|--------|
| New trade entered | Medium | Slack + Email |
| Stop loss hit | High | SMS + Slack + Email |
| Daily loss circuit breaker triggered | Critical | SMS + All |
| AI score crosses 80 (strong bull) | Medium | Slack |
| Earnings report in 48 hours | Low | Email |
| Portfolio drawdown > 10% | High | SMS + All |
| Unusual options flow detected | Medium | Slack |
| System error / feed interruption | Critical | SMS + All |

### 8.7 Paper Trading Protocol

**Mandatory before any live automation:**

1. Paper trade each strategy for minimum 60 trading days
2. Paper performance must match backtest within 15% (accounting for live slippage)
3. No live deployment without sign-off checklist completion
4. Start live with 25% of intended position sizes for first 30 days
5. Full position sizing only after live performance validates expectations

### 8.8 Deliverables for Phase 5

- [ ] Alpaca paper trading integration using `alpaca-py` SDK (full order lifecycle)
- [ ] Partial fill handler + bracket order support
- [ ] WebSocket reconnect logic (exponential backoff)
- [ ] IBKR integration (optional, for options; use IB Gateway not TWS for headless operation)
- [ ] Position sizing engine (fixed fractional + Kelly)
- [ ] RiskGate with all 10 pre-trade checks
- [ ] Circuit breakers (daily loss limit, drawdown halt)
- [ ] Alert system (email + SMS + Slack)
- [ ] Order monitoring and fill confirmation
- [ ] Paper trading mode toggle (zero code changes to go paper ↔ live)
- [ ] Paper trading validation checklist

---

## 9. Phase 6 — Dashboard & UI

**Goal:** A professional, data-dense trading dashboard that surfaces the right information at the right time.

**Estimated Duration:** 2 weeks

### 9.1 Dashboard Modules

#### Module 1: Market Overview (Home)
- Live S&P 500, Nasdaq, Russell 2000 with change %
- VIX level and 5-day trend
- Treasury yield curve (2Y, 5Y, 10Y, 30Y)
- Sector heatmap (11 GICS sectors, % change)
- Market breadth: advance/decline ratio, new highs vs lows
- Pre-market movers (top 10 gainers + losers)
- AI daily brief (expandable card)

#### Module 2: Watchlist
- Configurable multi-watchlist support
- Columns: Price, Change %, Bull/Bear Score, Volume Ratio, RSI, MACD signal
- Color-coded score column (red → neutral → green)
- One-click to full chart view
- Earnings date indicator
- Alert bell (set price + score alerts per symbol)

#### Module 3: Stock Detail Page
- TradingView chart embed (or custom Lightweight Charts implementation)
- Overlay toggles: EMAs, VWAP, Bollinger Bands, volume profile
- Technical score breakdown (per component)
- Fundamental data panel (key ratios, last 4 quarters earnings)
- Sentiment timeline (news flow + social score over time)
- AI trade setup card (on-demand generation)
- Options chain (embedded, filterable by expiration + strike)
- Insider transactions table (last 6 months)

#### Module 4: Scanner
- Real-time filter builder (drag-and-drop condition logic)
- Pre-built scan templates (load with one click)
- Results table with all key metrics
- Save custom scans
- Schedule scans (run at market open daily, alert on results)

#### Module 5: Portfolio View
- Holdings table (symbol, shares, avg cost, current price, P&L $, P&L %)
- Sector allocation pie chart
- Performance chart (portfolio vs SPY vs Nasdaq)
- Open orders table
- Closed trades history (last 30 / 90 / 365 days)
- Risk metrics panel: beta, VaR, max drawdown, Sharpe ratio

#### Module 6: AI Trade Chat
- Full-screen conversational interface
- Persistent chat history
- Context-aware: AI has access to your portfolio + live market data
- Voice input option (using Whisper API)
- Suggested prompts for common queries
- Export chat to PDF for record-keeping

#### Module 7: Backtester UI
- Strategy selector (pick from library or build custom)
- Parameter inputs (date range, universe, position sizing)
- One-click backtest run
- Results: equity curve, drawdown chart, monthly returns heatmap
- Trade-by-trade breakdown table
- Export results to Excel

#### Module 8: Automation Control Panel
- Strategy list with ON/OFF toggle per strategy
- Current live positions opened by each strategy
- Daily P&L per strategy
- Risk utilization gauges (position size, sector exposure, beta)
- Circuit breaker status indicator
- Manual override: pause all automation, force close all positions

#### Module 9: Trade Journal
- Auto-populated from all executed trades
- Add notes, tags, screenshots per trade
- AI post-mortem: "Here's what went right/wrong with this trade"
- Performance filter: by strategy, sector, market condition, timeframe
- Win/loss patterns analysis

### 9.2 Authentication & Authorization

The dashboard has access to live broker credentials and can trigger real orders. It must not be internet-accessible without auth, even for personal use.

#### Recommended Approach: JWT + IP Restriction
```
Personal use (recommended):
  - Single-user JWT auth (FastAPI + python-jose)
  - Login with username/password (bcrypt hashed, stored in PostgreSQL)
  - JWT token: 8-hour expiry, refresh token: 30-day expiry
  - Dashboard blocked at nginx level to your home IP + VPN IP
  - HTTPS only (Let's Encrypt cert via Certbot)

Future multi-user (if needed):
  - Replace with OAuth2 (Google/GitHub SSO)
  - Role-based access: viewer (read-only) vs operator (can trade)
```

#### FastAPI auth skeleton
```python
# app/core/security.py
from fastapi.security import OAuth2PasswordBearer
from jose import jwt, JWTError
from passlib.context import CryptContext

SECRET_KEY = os.environ["JWT_SECRET"]  # Never hardcode
ALGORITHM  = "HS256"
pwd_context = CryptContext(schemes=["bcrypt"])

def create_access_token(user_id: int, expires_delta: timedelta = timedelta(hours=8)):
    payload = {"sub": str(user_id), "exp": datetime.utcnow() + expires_delta}
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)

def verify_token(token: str) -> int:
    payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    return int(payload["sub"])
```

**All API routes that read positions or submit orders must be protected.** The scanner and historical data endpoints can optionally be unprotected (read-only, no broker keys exposed).

### 9.3 UI Design Principles

- **Dark theme by default** (reduces eye strain during long sessions)
- **Information density:** Show maximum data in minimum space (Bloomberg-inspired)
- **Color system:** Green = bullish/profit, Red = bearish/loss, Yellow = neutral/warning
- **Real-time updates:** All live data refreshes without page reload (WebSocket)
- **Keyboard shortcuts:** Power-user navigation (e.g., `/` to open search, `B` for brief)
- **Mobile-responsive:** Core views usable on tablet (not primary, but usable)

### 9.4 Deliverables for Phase 6

- [ ] React app scaffold with all 9 module routes
- [ ] JWT authentication (login page, token refresh, protected routes)
- [ ] IP restriction at nginx level (home + VPN IPs only)
- [ ] WebSocket integration for real-time price updates
- [ ] TradingView chart integration
- [ ] Watchlist with configurable columns + alerts
- [ ] Scanner with filter builder + pre-built templates
- [ ] Portfolio view with sector breakdown + benchmark comparison
- [ ] AI Chat interface with live data context injection
- [ ] Automation control panel with circuit breaker status
- [ ] Trade journal with AI post-mortem

---

## 10. Phase 7 — Risk Management System

**Goal:** Continuous portfolio-level risk monitoring and automated protection.

**Estimated Duration:** 1 week

### 10.1 Real-Time Risk Metrics

Calculated and refreshed every 60 seconds during market hours:

| Metric | Description | Alert Threshold |
|--------|-------------|----------------|
| Portfolio VaR (95%) | Expected max loss in 1 day with 95% confidence | > 3% of portfolio |
| Portfolio Beta | Sensitivity to S&P 500 moves | > 1.5 |
| Max Drawdown (live) | Peak-to-trough from current high | > 10% |
| Sector Concentration | Largest sector as % of portfolio | > 40% |
| Correlation Risk | Average pairwise correlation of holdings | > 0.70 |
| Liquidity Risk | % of portfolio in small-cap / illiquid names | > 20% |
| Earnings Exposure | % of portfolio reporting this week | > 30% |

### 10.2 CVaR / Expected Shortfall

VaR answers "what's the most I'll lose 95% of the time?" but says nothing about the *severity* of the worst 5% of days. Expected Shortfall (ES / CVaR) fills this gap and is the standard used by institutional risk desks.

```python
import numpy as np

def portfolio_cvar(returns: np.ndarray, confidence: float = 0.95) -> float:
    """
    Expected Shortfall: average loss in the worst (1-confidence)% of days.
    Returns: CVaR as a positive decimal (e.g., 0.042 = 4.2% expected loss).
    """
    var_threshold = np.percentile(returns, (1 - confidence) * 100)
    tail_returns  = returns[returns <= var_threshold]
    return float(-tail_returns.mean()) if len(tail_returns) > 0 else 0.0
```

Report both VaR and CVaR in the risk dashboard. If CVaR/VaR ratio exceeds 1.5, the loss distribution is fat-tailed — reduce leverage or add hedges.

### 10.3 Portfolio Greeks (Options-Heavy Portfolios)

If you hold options positions, standard equity risk metrics are insufficient. You need portfolio-level Greeks to understand your true exposure.

| Greek | Meaning | Alert Threshold |
|-------|---------|----------------|
| Net Delta ($) | Dollar gain per $1 move in underlying | Depends on portfolio size |
| Net Gamma ($) | Delta change per $1 move | High gamma = accelerating risk |
| Net Theta ($/day) | Daily time decay cost | > -0.5% of portfolio per day |
| Net Vega ($) | Gain/loss per 1% IV change | > 2% of portfolio per 1% VIX move |

```python
def portfolio_greeks(positions: list[Position]) -> dict:
    net_delta = sum(p.delta * p.multiplier * p.quantity for p in positions if p.is_option)
    net_gamma = sum(p.gamma * p.multiplier * p.quantity for p in positions if p.is_option)
    net_theta = sum(p.theta * p.multiplier * p.quantity for p in positions if p.is_option)
    net_vega  = sum(p.vega  * p.multiplier * p.quantity for p in positions if p.is_option)
    return {"delta": net_delta, "gamma": net_gamma, "theta": net_theta, "vega": net_vega}
```

Refresh portfolio Greeks every 5 minutes during market hours. Surface them in the Automation Control Panel and trigger an alert if net vega exposure exceeds the threshold before a major macro event.

### 10.4 Hedging Module

AI-powered hedge recommendations:
- Suggest put options to protect concentrated positions
- SPY/QQQ put spreads for portfolio-wide downside protection
- VIX call options when VIX is historically low (tail risk hedge)
- Calculate hedge cost vs protection value

### 10.5 Stress Testing (On-Demand)

Run portfolio through historical crisis scenarios:
- **2008 Financial Crisis** (S&P -57%)
- **2020 COVID Crash** (S&P -34% in 5 weeks)
- **2022 Rate Hike Cycle** (Nasdaq -33%)
- **2000 Dot-com Bust** (Nasdaq -78%)
- **Custom scenario** (user-defined: e.g., "tech down 25%, rates up 150bps")

### 10.6 Deliverables for Phase 7

- [ ] Real-time VaR calculation (parametric + historical simulation)
- [ ] CVaR / Expected Shortfall calculation alongside VaR
- [ ] Portfolio Greeks (delta, gamma, theta, vega) — refreshed every 5 min
- [ ] Portfolio beta tracker
- [ ] Sector concentration monitor with alerts
- [ ] Stress test engine (5 historical scenarios + custom)
- [ ] AI hedge recommendation engine
- [ ] Risk dashboard widget (embeds in main dashboard)

---

## 11. Phase 8 — Trade Journaling & Performance Analytics

**Goal:** Systematic review of trading performance to identify edges and eliminate weaknesses.

**Estimated Duration:** 1 week

### 11.1 Auto-Journal Features

Every executed trade is automatically logged with:
- Entry date/time, price, quantity, commission
- Exit date/time, price, reason (target, stop, manual)
- P&L ($, %, annualized)
- Strategy that triggered the trade
- Bull/Bear Score at entry
- Market regime at entry (trending/choppy, bull/bear market)
- Sector and market cap tier

### 11.2 Performance Analytics

#### Slice P&L by every dimension:
- By strategy
- By sector/industry
- By market cap tier
- By market regime (bull vs bear market, high vs low VIX)
- By holding period (day trade vs swing vs position)
- By entry trigger (technical vs fundamental vs AI vs sentiment)
- By time of entry (morning vs afternoon)
- By day of week

#### Key Metrics Tracked Over Time:
- Win rate, average win, average loss, profit factor
- Expectancy (expected $ per trade)
- Sharpe, Sortino, Calmar ratios (rolling 3M, 6M, 12M)
- Alpha vs SPY, Beta, Information Ratio
- Strike rate vs analyst consensus (how often did AI thesis play out?)

### 11.3 Wash Sale Rule Automation

The wash sale rule disallows claiming a loss if you repurchase the "substantially identical" security within 30 days before or after the sale. With automated trading, violations are easy to generate accidentally.

#### Detection Logic
```python
def detect_wash_sales(trades: list[Trade]) -> list[WashSaleViolation]:
    violations = []
    loss_trades = [t for t in trades if t.realized_pnl < 0 and t.side == "sell"]
    for loss_trade in loss_trades:
        window_start = loss_trade.exit_date - timedelta(days=30)
        window_end   = loss_trade.exit_date + timedelta(days=30)
        repurchases  = [t for t in trades
                        if t.symbol == loss_trade.symbol
                        and t.side == "buy"
                        and window_start <= t.entry_date <= window_end
                        and t.trade_id != loss_trade.trade_id]
        if repurchases:
            violations.append(WashSaleViolation(
                loss_trade=loss_trade, repurchases=repurchases,
                disallowed_loss=loss_trade.realized_pnl
            ))
    return violations
```

#### Pre-Trade Wash Sale Check
Add this to `RiskGate` to block automated entries that would trigger a wash sale:

```python
def check_wash_sale_risk(order: Order, recent_losses: list[Trade]) -> RiskCheck:
    recent_loss_symbols = {
        t.symbol for t in recent_losses
        if t.realized_pnl < 0
        and (date.today() - t.exit_date).days <= 30
    }
    if order.symbol in recent_loss_symbols:
        return RiskCheck(passed=False,
                         reason=f"Wash sale risk: {order.symbol} sold at a loss within 30 days")
    return RiskCheck(passed=True)
```

#### Year-End Report
Generate a wash sale summary for tax preparation: total disallowed losses, adjusted cost basis for each affected position, and a table formatted for Schedule D / Form 8949.

### 11.4 AI Trade Post-Mortem

For every closed trade, Claude generates a 3-paragraph post-mortem:
1. **What happened:** Objective recap of price action vs thesis
2. **What went right / wrong:** Specific diagnosis
3. **What to do differently:** Actionable improvement for next time

Over time, the system identifies patterns in losses (e.g., "73% of losing trades were entered within 2 days of earnings") and highlights them in a weekly insights report.

### 11.5 Deliverables for Phase 8

- [ ] Auto-journal schema and population from execution engine
- [ ] P&L analytics dashboard (all dimensions)
- [ ] Rolling performance metrics (Sharpe, win rate, expectancy)
- [ ] Wash sale detector (real-time pre-trade check + post-hoc year-end report)
- [ ] AI post-mortem generator (per trade)
- [ ] Weekly performance digest (automated Sunday email)
- [ ] Edge identification report (patterns in wins vs losses)
- [ ] Tax export: Schedule D / Form 8949 CSV with wash sale adjustments

---

## 12. Infrastructure & DevOps

### 12.1 Local Development Environment

```bash
# docker-compose.yml — full stack in one command
services:
  timescaledb:
    image: timescale/timescaledb:latest-pg15
    ports: ["5433:5432"]

  redis:
    image: redis:7-alpine
    ports: ["6380:6379"]

  backend:
    build: ./backend
    ports: ["8000:8000"]
    depends_on: [timescaledb, redis]

  frontend:
    build: ./frontend
    ports: ["3000:3000"]

  celery_worker:
    build: ./backend
    command: celery -A app.worker worker

  celery_beat:
    build: ./backend
    command: celery -A app.worker beat
```

### 12.2 Production Infrastructure

**Platform:** DigitalOcean (cost-efficient, developer-friendly alternative)

| Service | Purpose | DigitalOcean Equivalent | Spec |
|---------|---------|------|------|
| Droplet | Backend API + workers | Standard Droplet | 4 vCPU, 8GB RAM, $48/mo |
| Managed Database | TimescaleDB | Managed Database (PostgreSQL) | 4GB RAM, 100GB SSD, $60/mo |
| Managed Redis | Cache + Celery broker | Managed Redis | 256MB RAM, $12/mo |
| Object Storage | Historical data archive | Spaces | Pay-per-use (~$5–15/mo) |
| Monitoring | Metrics + alerting | DigitalOcean Monitoring + Alerts | Included free |
| Backups | Automated snapshots | Automated Backups | $6/mo (optional but recommended) |

**Estimated monthly cost:** $131–150/month (DigitalOcean)

**Regional Availability:** New York, San Francisco, London, Amsterdam, Singapore, Bangalore, Toronto

**Setup Notes:**
- All services in the same region for lowest latency (e.g., NYc3 for US East)
- Enable automated backups on database and droplet
- Configure firewalls to restrict database access to droplet IP only
- Use reserved IPs for consistent endpoint if droplet needs replacing

### 12.3 Security Requirements

- All API keys stored in DigitalOcean App Platform Secrets or environment variables (never in code)
- All traffic over HTTPS/WSS
- IP whitelist on broker API calls (your DigitalOcean droplet IP only)
- Database firewall rules restrict access to droplet IP only (DigitalOcean Firewall feature)
- 2FA on all broker and cloud accounts (DigitalOcean supports 2FA on account)
- Automated daily database backups via DigitalOcean Backups (30-day retention)
- Audit log of all order submissions (immutable, stored in PostgreSQL)
- SSH key authentication for droplet access (no password login)

### 12.4 Monitoring Stack

**DigitalOcean Native:**
```
Droplet CPU/RAM/Disk → DigitalOcean Monitoring (free, included)
Database Metrics → DigitalOcean Database Monitoring
Alerts → DigitalOcean Monitoring Alerts + Email/SMS
Uptime → UptimeRobot (free tier) for external health checks
```

**Optional Self-Hosted (if more detail needed):**
- Application Metrics → Prometheus (runs on same droplet)
- Logs → Loki + Promtail (lightweight, runs on droplet)
- Visualization → Grafana (runs on droplet, port 3000)
- All 3 can run in Docker containers within existing droplet

**Critical alerts to configure (via DigitalOcean + your application):**
- Data feed down > 5 minutes during market hours (app-level alert to Slack)
- API error rate > 1% (app-level monitoring via logs)
- Database disk usage > 80% (DigitalOcean alert)
- Any broker API error (app logs → Slack notification)
- Daily loss circuit breaker trigger (app-level alert → SMS via Twilio)
- Celery queue backlog > 1000 tasks (app-level monitoring)
- Droplet CPU/memory > 85% (DigitalOcean alert)
- Database connection pool exhausted (app-level alert)

### 12.5 DigitalOcean Deployment Checklist

**Initial Setup (One-Time)**

1. **Create DigitalOcean Account**
   - Sign up at digitalocean.com
   - Enable 2FA on account
   - Add payment method

2. **Create Managed Database (TimescaleDB)**
   - Region: NYC3 (New York)
   - Engine: PostgreSQL 15+ with TimescaleDB extension
   - Size: 4GB RAM, 100GB SSD ($60/mo)
   - Backups: Enable (7-day retention)
   - Trusted Sources: Add droplet once created

3. **Create Managed Redis**
   - Region: NYC3
   - Size: 256MB RAM ($12/mo)
   - Eviction policy: `allkeys-lru` (for cache)

4. **Create Droplet**
   - Image: Ubuntu 22.04 LTS
   - Size: 4GB/4vCPU ($48/mo)
   - Region: NYC3 (same as databases for lowest latency)
   - VPC: Create/use same VPC as databases
   - Backups: Enable ($6/mo)
   - SSH keys: Add your public key
   - Hostname: `trading-platform-prod`

5. **Create Firewall**
   - Allow: SSH (22) from your IP
   - Allow: HTTPS (443) from anywhere
   - Allow: HTTP (80) from anywhere (auto-redirect to 443)
   - Deny: Everything else
   - Apply to droplet

6. **Configure Database Firewall**
   - Allow inbound on port 5433 from droplet IP only
   - Restrict all other traffic

7. **Create Spaces Bucket**
   - Region: NYC3
   - Name: `trading-platform-prod`
   - ACL: Private
   - CORS: Enable for your domain
   - CDN: Optional (extra cost)

8. **Reserve Static IP (Optional but Recommended)**
   - Assign to droplet ($3/mo if used)
   - Prevents IP changes if droplet is replaced
   - Update DNS A record to this IP

**Deployment Process**

1. SSH into droplet
2. Install Docker + Docker Compose
3. Create `.env` with database credentials and API keys
4. Build backend Docker image
5. Run `docker-compose up -d` (with volumes for database)
6. Create SSL certificate (LetsEncrypt via Certbot)
7. Configure nginx as reverse proxy
8. Deploy frontend (React build to Spaces, serve via CDN or droplet)
9. Set up cron jobs for Celery beat tasks
10. Configure log forwarding (optional: to DigitalOcean Logging or external service)

**Ongoing Maintenance**

- Monitor droplet metrics via DigitalOcean dashboard
- Review database backups weekly
- Update system packages monthly (`apt update && apt upgrade`)
- Monitor costs in DigitalOcean billing dashboard
- Review database performance metrics for query optimization opportunities

---

## 13. Testing Strategy

Testing a live trading system is different from testing a web app. The wrong approach costs real money.

### 13.1 Test Layers

```
Unit Tests         → Pure logic: scoring algorithms, position sizing math, risk gate rules
Integration Tests  → Database reads/writes, Celery tasks, broker API in paper mode
System Tests       → Full pipeline end-to-end in paper trading (60+ days)
Regression Tests   → Re-run critical unit tests on every commit (GitHub Actions)
```

### 13.2 Unit Test Priorities

Focus unit tests on code where bugs have direct financial impact:

```python
# tests/test_risk_gate.py
def test_daily_loss_limit_blocks_order():
    portfolio = Portfolio(daily_pnl=-0.035)  # -3.5%, over the -3% limit
    order     = Order(symbol="AAPL", qty=10, side="buy")
    result    = RiskGate().check_daily_loss_limit(portfolio)
    assert result.passed is False

def test_position_sizing_respects_max_cap():
    size = calculate_position_size(
        portfolio_value=100_000, entry_price=500, stop_price=470,
        risk_per_trade_pct=0.10  # 10% risk — should be capped at 10% position
    )
    assert size <= 200  # max 10% of 100K at $500/share = 200 shares

def test_wash_sale_blocks_repurchase():
    recent_losses = [Trade(symbol="TSLA", realized_pnl=-500, exit_date=date.today()-timedelta(days=15))]
    order  = Order(symbol="TSLA", side="buy")
    result = RiskGate().check_wash_sale_risk(order, recent_losses)
    assert result.passed is False
```

### 13.3 Developing Without Live API Calls

Hitting real APIs during development burns quota, adds latency, and makes tests non-deterministic. Use fixture data instead.

```
tests/
└── fixtures/
    ├── polygon_ohlcv_AAPL_1d.json    # Recorded real API responses
    ├── polygon_ws_quotes_sample.json  # Sample WebSocket tick stream
    ├── options_chain_TSLA.json        # Options chain snapshot
    └── edgar_10k_MSFT.xml             # SEC filing sample
```

```python
# Use pytest fixtures to swap live API for recorded data
@pytest.fixture
def mock_polygon(mocker):
    with open("tests/fixtures/polygon_ohlcv_AAPL_1d.json") as f:
        data = json.load(f)
    mocker.patch("ingest.polygon_rest.fetch_ohlcv", return_value=data)
```

Record fixtures once from live APIs during initial development, then freeze them. Never call live broker APIs in unit or integration tests.

### 13.4 CI/CD Test Gates

```yaml
# .github/workflows/ci.yml
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    services:
      postgres:
        image: timescale/timescaledb:latest-pg15
        env: {POSTGRES_PASSWORD: test}
      redis:
        image: redis:7-alpine
    steps:
      - uses: actions/checkout@v4
      - run: pip install -r requirements.txt
      - run: pytest tests/ -x --tb=short  # fail fast
```

**Rule:** No merge to main without all tests passing. Paper trading validates system behavior; CI validates logic correctness.

---

## 14. API Keys & Service Accounts

Set up accounts in this order (some have approval wait times):

| Service | Purpose | Plan | Est. Cost/mo |
|---------|---------|------|-------------|
| Alpaca Markets | Broker + data | Paper (free) / Live (free) | $0 |
| Polygon.io | Real-time market data | Starter | $29 |
| Anthropic Claude | AI analysis engine | API usage | ~$50–150 |
| Interactive Brokers | Options + backup broker | Tiered commission | Varies |
| Tradier | Options data | Developer (free) | $0 |
| NewsAPI | News headlines | Developer ($0 for 100 req/day) | $0–50 |
| Unusual Whales | Options flow | Standard | $50 |
| FRED (St. Louis Fed) | Macro data | Free (API key required) | $0 |
| SEC EDGAR | Filings + fundamentals | Free | $0 |
| Alpha Vantage | Earnings estimates | Free tier | $0 |
| Pushshift / Reddit | Social sentiment | Free | $0 |
| SendGrid | Email alerts | Free tier | $0 |
| Twilio | SMS alerts | Pay-per-use | ~$5 |

**Total estimated data/service cost: ~$150–300/month**

---

## 15. Cost Estimation

### Development Phase (One-Time)

| Item | Hours | Cost (self-build) |
|------|-------|------------------|
| Phase 1: Data Pipeline | 80h | — |
| Phase 2: Analysis Engine | 80h | — |
| Phase 3: AI Layer | 40h | — |
| Phase 4: Backtesting | 80h | — |
| Phase 5: Execution | 80h | — |
| Phase 6: Dashboard UI | 80h | — |
| Phase 7: Risk System | 30h | — |
| Phase 8: Journaling | 30h | — |
| **Total Build** | **~500h** | **~3–4 months solo** |

### Ongoing Monthly Costs (DigitalOcean)

| Item | Cost |
|------|------|
| **DigitalOcean Infrastructure** | |
| — Droplet (4GB/4vCPU) | $48 |
| — Managed Database (TimescaleDB) | $60 |
| — Managed Redis | $12 |
| — Spaces (object storage, ~10GB/mo) | $5–10 |
| — Automated backups | $6 |
| **Subtotal (DigitalOcean)** | **$131–136** |
| **External Services** | |
| Market data (Polygon.io Starter) | $29–79 |
| Options flow (Unusual Whales) | $50 |
| Claude API (analysis + AI chat, with prompt caching) | $20–80 |
| News API | $0–50 |
| Alerts (Twilio SMS) | $5–10 |
| **Total Monthly** | **~$235–425/mo** |

**Savings vs AWS:** ~$40–75/month (25–35% cheaper)

---

## 16. Build Roadmap & Sprint Plan

### Overview Timeline: 16 Weeks

```
Week 1–2   : Phase 1 — Data Pipeline
Week 3–4   : Phase 2 — Analysis Engine
Week 5     : Phase 3 — AI Intelligence Layer (Part 1)
Week 6     : Phase 3 — AI Intelligence Layer (Part 2)
Week 7–8   : Phase 4 — Backtesting Engine
Week 9     : Phase 5 — Execution Engine (Paper Mode)
Week 10    : Phase 5 — Risk Controls + Alerts
Week 11–12 : Phase 6 — Dashboard UI
Week 13    : Phase 7 — Risk Management System
Week 14    : Phase 8 — Trade Journaling
Week 15    : Integration Testing + Bug Fixes
Week 16    : Paper Trading Validation + Go-Live Preparation
```

### Sprint Checklist (Execute in Order)

#### Sprint 1 (Week 1–2): Data Foundation
- [ ] Docker environment running (TimescaleDB, Redis, FastAPI)
- [ ] Polygon.io WebSocket streaming quotes into Redis (with reconnect logic)
- [ ] Historical OHLCV backfill (10 years, daily + 1-year minute data) with split adjustment
- [ ] Universe management: nightly sync + universe_events + ticker_aliases tables
- [ ] SEC EDGAR ingestion (earnings, Form 4)
- [ ] FRED macro data pipeline
- [ ] Data health monitoring dashboard
- [ ] Test fixtures recorded from all live APIs (for offline development)

#### Sprint 2 (Week 3–4): Analysis Engine
- [ ] Full TA module (all indicators, all timeframes)
- [ ] Multi-timeframe (MTF) score aggregation with alignment signal
- [ ] Market regime detector (TRENDING_BULL/BEAR/RANGE_BOUND/HIGH_VOL_RISK)
- [ ] Fundamental scoring (DCF, ratios, earnings quality) with point-in-time data access
- [ ] FinBERT sentiment pipeline live on news
- [ ] Options flow anomaly detection
- [ ] Composite Bull/Bear Score (live, regime-weighted, all symbols in S&P 500)
- [ ] Pre-market scanner (6:30 AM ET auto-run)

#### Sprint 3 (Week 5–6): AI Layer
- [ ] Claude API integration + system prompt (with prompt caching enabled)
- [ ] Tool use / structured output schemas for all AI features (no free-text parsing)
- [ ] Tiered model routing: Haiku for chat/summaries, Sonnet for analysis
- [ ] Daily brief generator (test 5 consecutive days)
- [ ] Trade setup generator (test on 20 symbols)
- [ ] Earnings playbook (test 5 upcoming earnings)
- [ ] AI chat interface (backend API + basic frontend)
- [ ] Portfolio risk analyzer

#### Sprint 4 (Week 7–8): Backtesting
- [ ] VectorBT integration
- [ ] Point-in-time universe reconstruction (survivorship bias prevention)
- [ ] Point-in-time fundamentals access (look-ahead bias prevention)
- [ ] Market-impact slippage model by market cap tier
- [ ] 5 strategy templates coded and testable
- [ ] Walk-forward validation framework
- [ ] Monte Carlo simulation
- [ ] Backtesting results dashboard
- [ ] Strategy approval checklist documented

#### Sprint 5 (Week 9–10): Execution + Risk
- [ ] Alpaca paper trading fully integrated (`alpaca-py` SDK)
- [ ] WebSocket reconnect logic with exponential backoff
- [ ] Partial fill handling + bracket orders
- [ ] All 10 pre-trade risk checks implemented (including wash sale check)
- [ ] Position sizing engine
- [ ] Circuit breakers (daily loss + portfolio drawdown)
- [ ] Full alert system (email + SMS + Slack)
- [ ] Execution workflow end-to-end tested (paper)
- [ ] Unit tests for all risk gate checks (CI-enforced)

#### Sprint 6 (Week 11–12): Dashboard
- [ ] React app with all 9 modules
- [ ] JWT authentication + IP restriction at nginx
- [ ] WebSocket live data
- [ ] TradingView chart integration
- [ ] Scanner with filter builder
- [ ] AI chat embedded with live data context
- [ ] Automation control panel with ON/OFF toggles + portfolio Greeks display

#### Sprint 7 (Week 13–14): Risk + Journal
- [ ] Real-time VaR + CVaR (Expected Shortfall) calculation
- [ ] Portfolio Greeks calculation (delta, gamma, theta, vega)
- [ ] Stress test engine (5 scenarios)
- [ ] AI hedge recommendations
- [ ] Trade journal auto-population
- [ ] P&L analytics all dimensions
- [ ] Wash sale detection (real-time + year-end report)
- [ ] AI post-mortem generator

#### Sprint 8 (Week 15–16): Testing & Validation
- [ ] End-to-end integration testing
- [ ] Paper trading started (all strategies)
- [ ] 30-day paper trading review
- [ ] Performance vs backtest validation
- [ ] Live deployment preparation
- [ ] Security audit (API keys, access controls)

---

## 17. Compliance & Legal Considerations

### Important Disclaimers

- This platform is a **personal research tool** — it does not constitute investment advice
- If managing any external capital, consult a securities attorney regarding registration requirements (RIA, CPO, etc.)
- Retain trade records for a minimum of 7 years (SEC requirement for registered entities)
- Pattern Day Trader (PDT) rule applies: must maintain $25,000 minimum equity for > 3 round-trip trades in 5 trading days in margin accounts

### Data Usage Compliance
- Review terms of service for each data provider regarding derivative works and redistribution
- Do not share or sell any data derived from licensed market feeds
- Options flow and unusual activity data: use for personal analysis only

### Tax Considerations
- Short-term gains (< 1 year): taxed as ordinary income
- Long-term gains (> 1 year): lower capital gains rate
- Wash sale rule: cannot buy the same security within 30 days of a loss sale
- Keep automated records of every trade for Schedule D / Form 8949 reporting
- Consider consulting a CPA specializing in active traders (mark-to-market accounting may be beneficial)

---

## 18. Future Enhancements

After the core platform is stable and profitable, consider these advanced additions:

### Advanced AI Capabilities
- **Fine-tuned model** on your own trade journal data for personalized suggestions
- **Multi-agent system:** Separate AI agents for different strategies that debate each other before recommending
- **Earnings call live analysis:** Real-time NLP during earnings calls as they happen
- **Macro regime classifier:** AI that identifies current market regime (risk-on/risk-off, trending/range) and adjusts strategy weights automatically

### Advanced Analytics
- **Factor model:** Build a custom multi-factor model (value, momentum, quality, low-vol) for portfolio construction
- **Options pricing model:** Custom Black-Scholes + SABR implementation for better options valuation
- **High-frequency signals:** Sub-minute data analysis for swing trade entry timing
- **Alternative data:** Satellite imagery (parking lots, shipping containers), job posting trends, credit card data

### Execution Enhancements
- **Smart order routing:** VWAP/TWAP execution algorithms for larger positions
- **Options automation:** Auto-execute covered calls, cash-secured puts on defined schedule
- **Portfolio rebalancing engine:** Auto-rebalance to target weights monthly
- **Tax-loss harvesting:** Automated end-of-year tax optimization

### Scaling
- **Multi-account management:** Separate accounts for different strategies
- **API for mobile:** Companion iOS/Android app for alerts and monitoring on the go
- **Webhook integration:** Connect to any external alert service (TradingView alerts → your system)

---

## Appendix A: Recommended Learning Resources

### Technical Analysis
- "Technical Analysis of the Financial Markets" — John Murphy
- "Evidence-Based Technical Analysis" — David Aronson (statistical approach)

### Quantitative Finance
- "Algorithmic Trading" — Ernest Chan
- "Advances in Financial Machine Learning" — Marcos López de Prado
- QuantLib (open-source derivatives pricing library)

### Options
- "Option Volatility and Pricing" — Sheldon Natenberg
- "The Volatility Surface" — Jim Gatheral

### Python / Data
- Pandas documentation (master this completely)
- VectorBT documentation (backtesting)
- TA-Lib documentation (technical indicators)

---

## Appendix B: File & Directory Structure

```
trading-platform/
├── backend/
│   ├── app/
│   │   ├── api/           # FastAPI route handlers
│   │   ├── core/          # Config, security, database
│   │   ├── models/        # SQLAlchemy models
│   │   ├── schemas/       # Pydantic schemas
│   │   ├── services/      # Business logic
│   │   └── worker.py      # Celery app
│   ├── analysis/
│   │   ├── technical.py   # TA indicators
│   │   ├── fundamental.py # Fundamental scoring
│   │   ├── sentiment.py   # NLP sentiment
│   │   └── scorer.py      # Composite score
│   ├── ai/
│   │   ├── claude_client.py
│   │   ├── prompts/       # All prompt templates
│   │   └── brief.py       # Daily brief generator
│   ├── backtest/
│   │   ├── engine.py      # VectorBT wrapper
│   │   ├── strategies/    # Strategy definitions
│   │   └── report.py      # Results formatter
│   ├── execution/
│   │   ├── alpaca.py      # Alpaca client
│   │   ├── ibkr.py        # IBKR client
│   │   ├── risk_gate.py   # Pre-trade risk checks
│   │   └── sizing.py      # Position sizing
│   ├── ingest/
│   │   ├── polygon.py     # Market data
│   │   ├── edgar.py       # SEC filings
│   │   ├── fred.py        # Macro data
│   │   └── sentiment.py   # News + social
│   └── tests/
├── frontend/
│   ├── src/
│   │   ├── components/
│   │   ├── pages/
│   │   ├── hooks/
│   │   ├── store/         # Zustand state
│   │   └── utils/
│   └── public/
├── infra/
│   ├── docker-compose.yml
│   ├── docker-compose.prod.yml
│   └── nginx.conf
├── scripts/
│   ├── backfill.py        # Historical data backfill
│   └── seed.py            # Database seeding
└── docs/
    └── WallStreet_Trading_Platform_Plan.md  # This document
```

---

*Document prepared for personal use. All strategies must be paper-traded before live deployment. Past performance of any backtested strategy does not guarantee future results. Trading involves substantial risk of loss.*

*Version 1.1 — June 2026*  
*v1.1 enhancements: model IDs updated, prompt caching added, alpaca-py SDK, Kafka removed, universe management, MTF framework, market regime weighting, survivorship/look-ahead bias prevention, CVaR, portfolio Greeks, JWT auth, wash sale automation, testing strategy.*
