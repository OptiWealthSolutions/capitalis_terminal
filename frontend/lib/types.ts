/**
 * TypeScript types mirroring the FastAPI response schemas.
 * Keep in sync with backend/schemas/*.py.
 */

// ---------------------------------------------------------------------------
// Common
// ---------------------------------------------------------------------------
export interface ApiError {
  status: "error";
  detail: string;
}

// ---------------------------------------------------------------------------
// Macro
// ---------------------------------------------------------------------------
export interface MacroRegionData {
  Rate: string;
  GDP: string;
  Unemp: string;
}

export interface MacroIndicators {
  US: MacroRegionData;
  EU: MacroRegionData;
  JP: MacroRegionData;
  CN: MacroRegionData;
  GB: MacroRegionData;
  CA: MacroRegionData;
}

export interface MarketData {
  dates: string[];
  data: Record<string, number[]>;
}

export interface RegimeData {
  dates: string[];
  sp500: number[];
  regimes: number[];
  prob_bull: number[];
  prob_bear: number[];
  current_regime: number;
  current_regime_label: string;
  current_prob_bull: number;
}

export interface GarchData {
  ticker: string;
  realized_vol_30d: number;
  conditional_vol_current: number;
  forecast_t1: number;
  dates: string[];
  conditional_vol_series: number[];
  abs_returns_dates: string[];
  abs_returns_series: number[];
}

export interface CotEntry {
  ASSET?: string;
  "MARKET ASSET"?: string;
  SENTIMENT: string;
  NET_POSITION: number;
}

export interface NewsArticle {
  title: string;
  source: string;
  url: string;
  banner_image?: string;
  summary: string;
  overall_sentiment_label: string;
  overall_sentiment_score: number;
  time_published: string;
}

// ---------------------------------------------------------------------------
// Portfolio
// ---------------------------------------------------------------------------
export interface OptimizationRequest {
  tickers: string[];
  method: "Markowitz" | "HRP" | "Max_Sharpe" | "Min_Vol" | "Risk_Parity";
  capital: number;
  min_weight?: number;
  max_weight?: number;
  risk_aversion?: number;
}

export interface OptimizationResult {
  method: string;
  tickers: string[];
  weights: Record<string, number>;
  allocation_eur: Record<string, number>;
  metrics: {
    expected_annual_return: number;
    annual_volatility: number;
    sharpe_ratio: number;
    sortino_ratio: number;
    calmar_ratio: number;
    max_drawdown: number;
    beta: number;
  };
  diversification?: {
    sectors: Record<string, number>;
    countries: Record<string, number>;
  };
}

export interface MonteCarloRequest {
  tickers: string[];
  weights: number[];
  capital: number;
  n_simulations?: number;
  horizon_days?: number;
}

export interface PerformanceResult {
  dates: string[];
  portfolio_values: number[];
  benchmark_values: number[];
  n_days: number;
  metrics: {
    total_return: number;
    current_value: number;
    max_drawdown: number;
    ann_return?: number;
    ann_volatility?: number;
    beta?: number;
    sharpe_ratio?: number;
    sortino_ratio?: number;
    calmar_ratio?: number;
  };
}

export interface TrackerPerfResult {
  dates: string[];
  portfolio_values: number[];
  cost_basis: number[];
  n_days: number;
  metrics: {
    current_value: number;
    cost_basis: number;
    unrealized_pnl: number;
    total_return: number;
    max_drawdown: number;
  };
  positions: {
    ticker: string;
    shares: number;
    entry_price: number;
    entry_date: string;
    current_price: number | null;
    current_value: number | null;
    cost_basis: number;
    unrealized_pnl: number | null;
    return_pct: number | null;
  }[];
}

export interface MonteCarloResult {
  horizon_days: number;
  n_simulations: number;
  initial_capital: number;
  days: number[];
  percentiles: {
    p5: number[];
    p25: number[];
    p50: number[];
    p75: number[];
    p95: number[];
  };
  risk_metrics: {
    var_95: number;
    cvar_95: number;
    expected_final_value: number;
    worst_case_p5: number;
  };
}

export interface SeasonalityMonthMetric {
  month: number;
  month_name: string;
  mean_return: number;
  volatility: number;
  positive_months_pct: number;
}

export interface AssetSeasonality {
  ticker: string;
  annual_volatility: number;
  annual_mean_return: number;
  monthly_metrics: SeasonalityMonthMetric[];
  current_month_vol: number;
  vol_ratio: number;
  seasonal_score: number;
}

export interface SeasonalityWeightComparison {
  ticker: string;
  base_weight: number;
  seasonal_weight: number;
  delta_pct: number;
  vol_status: string;
}

export interface SeasonalityResult {
  current_month: number;
  current_month_name: string;
  assets_seasonality: Record<string, AssetSeasonality>;
  adjusted_weights: Record<string, number>;
  weight_comparisons: SeasonalityWeightComparison[];
  seasonal_bias_summary: string;
}

export interface RebalanceSimMetrics {
  total_return_pct: number;
  annualized_return_pct: number;
  annualized_volatility_pct: number;
  sharpe_ratio: number;
  max_drawdown_pct: number;
  final_value: number;
}

export interface RebalanceEvent {
  date: string;
  portfolio_value: number;
  turnover_pct: number;
  rebalanced_amount: number;
  fee_incurred: number;
}

export interface DriftMonitorItem {
  ticker: string;
  current_price: number;
  target_weight_pct: number;
  current_weight_pct: number;
  drift_pct: number;
  action: "Acheter" | "Vendre" | "Aligné";
  amount_eur: number;
  shares_adjustment: number;
}

export interface RebalanceSimResult {
  dates: string[];
  buy_and_hold_values: number[];
  rebalanced_values: number[];
  buy_and_hold_metrics: RebalanceSimMetrics;
  rebalanced_metrics: RebalanceSimMetrics;
  rebalance_events: RebalanceEvent[];
  drift_monitor: DriftMonitorItem[];
  total_drift_pct: number;
  next_rebalance_date: string;
  days_until_next_rebalance: number;
  rebalancing_benefit_pct: number;
  volatility_reduction_pct: number;
}

export interface IdealEntryPriceItem {
  ticker: string;
  current_price: number;
  ideal_buy_price: number;
  gap_to_target_pct: number;
  suggested_limit_order: number;
  sma_50: number;
  sma_200: number;
  bollinger_lower: number;
  bollinger_upper: number;
  rsi_14: number;
  high_52w: number;
  low_52w: number;
  status: "OPPORTUNITE_ACHAT" | "ATTENTE_REPLI" | "SURACHAT";
  status_label: string;
  status_color: string;
  rationale: string;
}

// ---------------------------------------------------------------------------
// Screener
// ---------------------------------------------------------------------------
export interface ScreenerCriterion {
  op: ">=" | "<=" | ">" | "<" | "==";
  val: number;
}

export interface ScreenerRunRequest {
  criteria: Record<string, ScreenerCriterion>;
}

export interface ScreenerResult {
  count: number;
  assets: Record<string, unknown>[];
}

export interface Preset {
  criteria: Record<string, ScreenerCriterion>;
}

// ---------------------------------------------------------------------------
// Equity
// ---------------------------------------------------------------------------
export interface PriceHistory {
  ticker: string;
  period: string;
  interval: string;
  dates: string[];
  open: number[];
  high: number[];
  low: number[];
  close: number[];
  volume: number[];
  sma_50: (number | null)[];
  sma_200: (number | null)[];
}

export interface EquityFundamentals {
  ticker: string;
  longName?: string;
  sector?: string;
  industry?: string;
  currentPrice?: number;
  previousClose?: number;
  marketCap?: number;
  forwardPE?: number;
  trailingPE?: number;
  priceToBook?: number;
  returnOnEquity?: number;
  dividendYield?: number;
  earningsGrowth?: number;
  beta?: number;
  [key: string]: unknown;
}

export interface ReturnsStats {
  ticker: string;
  ann_return: number;
  ann_volatility: number;
  sharpe_ratio: number;
  max_drawdown: number;
  cagr: number;
}

export interface FinancialPeriod {
  dates: string[];
  revenue: (number | null)[];
  net_income: (number | null)[];
  gross_profit: (number | null)[];
  operating_income: (number | null)[];
  ebitda: (number | null)[];
  free_cash_flow: (number | null)[];
  eps_diluted: (number | null)[];
  gross_margin: (number | null)[];
  operating_margin: (number | null)[];
  net_margin: (number | null)[];
}

export interface EquityFinancials {
  annual: FinancialPeriod;
  quarterly: FinancialPeriod;
}

// ---------------------------------------------------------------------------
// Scorer
// ---------------------------------------------------------------------------
export interface ScorerResult {
  count: number;
  assets: Record<string, unknown>[];
}

// ---------------------------------------------------------------------------
// Forex
// ---------------------------------------------------------------------------
export interface ForexWatchlistEntry {
  pair: string;
  price: number;
  change_abs: number;
  change_pct: number;
}

export interface ForexIndices {
  dates: string[];
  series: Record<string, (number | null)[]>;
}

export interface YieldZone {
  maturities: string[];
  rates: (number | null)[];
  history_10y: { dates: string[]; values: (number | null)[] };
}

export interface ForexYieldCurves {
  US: YieldZone;
  EU: YieldZone;
  JP: YieldZone;
}

export interface ForexCorrelations {
  labels: string[];
  matrix: number[][];
}

export interface RetailSentimentEntry {
  symbol: string;
  long_pct: number | null;
  short_pct: number | null;
  long_volume: number | null;
  short_volume: number | null;
}

export interface RetailSentiment {
  configured: boolean;
  data: RetailSentimentEntry[];
  error?: string;
}

// ---------------------------------------------------------------------------
// Settings
// ---------------------------------------------------------------------------
export interface UserPreferences {
  accent_color: string;
  default_capital: number;
  currency: string;
  chart_template: string;
  decimals: number;
  ui_density: string;
  risk_free_rate: number;
  default_benchmark: string;
  default_method: string;
  mc_simulations: number;
  data_horizon: string;
  display_name: string;
}
