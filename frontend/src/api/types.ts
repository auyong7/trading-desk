export interface CandleRow {
  time: string; open: number; high: number; low: number; close: number;
  volume: number | null; vwap: number | null; ingested_at: string;
}
export interface OhlcvResponse {
  symbol: string; timeframe: string; count: number; candles: CandleRow[];
  backfilling?: boolean;
}
export interface ScreenerResponse {
  regime: string; count: number; min_score: number; max_score: number;
  results: Array<{
    symbol: string; score: number; rsi_14?: number | null; macd_hist?: number | null;
    computed_at?: string | null;
  }>;
}
export interface MacroResponse {
  series: string; count: number;
  observations: Array<{ date: string; value: number | null }>;
}
export interface FundamentalsResponse {
  symbol: string; count: number; backfilling?: boolean;
  records: Array<Record<string, number | string | null>>;
}
export interface SymbolMetaResponse {
  symbol: string; name: string | null; sector: string | null;
  sic_code: string | null; exchange: string | null; updated_at: string | null;
  backfilling?: boolean;
}
export interface SymbolMetaBatchResponse { names: Record<string, string> }
export interface ChangeBatchResponse {
  changes: Record<string, { close: number; change_pct: number }>;
}
export interface SentimentResponse {
  symbol: string; count: number; backfilling?: boolean;
  points: Array<{
    time: string; source: string; score: number | null; volume: number | null;
    raw_text: string | null; source_url: string | null;
  }>;
}
export interface SocialBuzzRow {
  rank: number; symbol: string; mentions: number; upvotes: number; score: number;
}
export interface SocialBuzzResponse { rows: SocialBuzzRow[]; fetched_at: string }
// AI artifacts are generated at most once per ET day; generated_today says
// whether the returned row is today's (Generate is then disabled).
export interface DailyBrief {
  brief: string | null; prompt_version?: string; generated_at?: string; generated_today?: boolean;
}
export interface SectorRotationResponse {
  report: string | null; prompt_version?: string; generated_at?: string; generated_today?: boolean;
}
export interface EarningsPlaybookResponse {
  symbol: string; playbook: string | null; prompt_version?: string; generated_at?: string; generated_today?: boolean;
}
export interface WatchAlert {
  id: number;
  symbol: string;
  kind: string;
  threshold: number;
  active: boolean;
  triggered_at: string | null;
  triggered_value: number | null;
}
export interface TradeSetupResponse {
  symbol: string; generated_at?: string; generated_today?: boolean;
  setup: null | {
    thesis: string; direction?: string; entry_low: number; entry_high: number;
    target_primary: number; target_stretch?: number; stop_loss: number;
    risk_reward: number; confidence: string; key_risks: string[];
    position_size_pct?: number; options_strategy?: string;
  };
}
export interface ChatResponse { reply: string; prompt_version: string }
export interface ChatHistoryResponse {
  count: number;
  messages: Array<{ role: "user" | "assistant"; content: string; created_at: string }>;
}

export interface StrategyMeta {
  name: string; category: string; description: string;
  params: Record<string, number>;
}
export interface CurvePoint { date: string; value: number }
export interface BacktestRun {
  strategy: string;
  params: Record<string, number>;
  symbols_tested: string[];
  metrics: Record<string, number | null>;
  approval: { approved: boolean; checks: Array<{ check: string; passed: boolean; value: number | null }> };
  equity_curve: CurvePoint[];
  drawdown_curve: CurvePoint[];
  trades: Array<Record<string, string | number>>;
  monte_carlo?: {
    n_runs: number; prob_profit_pct: number | null;
    final_equity: Record<string, number>; max_drawdown_pct: Record<string, number>;
  };
}

export interface Account {
  equity: number | null; last_equity: number | null; cash: number | null;
  buying_power: number | null; paper: boolean;
}
export interface Position {
  symbol: string; qty: number | null; avg_entry_price: number | null;
  current_price: number | null; market_value: number | null;
  unrealized_pl: number | null; unrealized_plpc: number | null;
}
export interface OrderRow {
  broker_order_id: string; symbol: string; side: string; qty: number;
  filled_qty: number; order_type: string; order_class: string | null;
  limit_price: number | null; stop_loss_price: number | null;
  take_profit_price: number | null; status: string; strategy: string | null;
  source: "manual" | "automation"; paper: boolean; filled_avg_price: number | null;
  submitted_at: string; updated_at: string;
}
export interface RiskSnapshot {
  halted: string | null;
  limits: Record<string, number>;
  account: Account | null;
  daily_pnl_pct: number | null;
  drawdown_from_peak_pct: number | null;
}
export interface AutoExecuteStatus {
  enabled: boolean;
  ai_configured: boolean;
  paper_mode: boolean;
}
export interface NoobModeStatus {
  enabled: boolean;
  amount_usd: number | null;
  risk_tier: "low" | "medium" | "high" | null;
  horizon: "day" | "week" | "month" | null;
  paused_until: string | null;
  ai_configured: boolean;
  paper_mode: boolean;
  has_open_positions: boolean;
  // present only when a config row exists
  id?: number;
  user_id?: number;
  created_at?: string;
  updated_at?: string;
}
export interface NoobModeConfig {
  id: number;
  user_id: number;
  enabled: boolean;
  amount_usd: number;
  risk_tier: "low" | "medium" | "high";
  horizon: "day" | "week" | "month";
  paused_until: string | null;
  created_at: string;
  updated_at: string;
}
export interface NoobModePnl {
  realized_pnl: number;
  unrealized_pnl: number;
  total_pnl: number;
}
