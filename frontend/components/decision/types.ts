// Contracts mirrored from backend/routers/decision.py and src/pf_engine/decision/*.

export interface Mandate {
  target_vol: number;
  envelope: "PEA" | "PEA_PME" | "CTO" | "AV";
  base_currency: "EUR" | "USD" | "GBP" | "CHF";
  cash_balance: number;
  monthly_contribution: number;
  fee_per_order: number;
  fee_bps: number;
  max_fee_drag: number;
  eps_convergence: number;
  max_weight: number;
  max_sector_weight: number;
  drift_abs: number;
  drift_rel: number;
  vol_band: number;
  max_tranches: number;
  tranche_vol_ref: number;
  time_stop_days: number;
  ladder_atr: number;
  allow_sells: boolean;
  allow_fractional: boolean;
  conviction_kappa: number;
  qual_veto: boolean;
  qual_max_age_days: number;
  rho_duplicate: number;
  max_drawdown_tolerance: number | null;
  candidates: string[];
  use_scorer_universe: boolean;
  scorer_top_k: number;
  pea_whitelist: string[];
  currency_overrides: Record<string, string>;
  weighting: "max_diversification" | "hrp" | "fixed";
  max_var: number;
  var_confidence: number;
  var_include_drift: boolean;
  max_beta: number;
  min_diversification_ratio: number;
  cash_yield: number;
  equity_premium: number;
  benchmark: string;
  require_ibkr: boolean;
  stop_exits: boolean;
  cash_min: number;
  cash_max: number;
  target_weights: Record<string, number>;
  exit_review_drawdown: number;
  exit_loss_budget: number;
  exit_stop_min: number;
  exit_stop_max: number;
}

export interface PortfolioRef {
  ref: string;
  id: string;
  name: string;
  kind: "tracker" | "saved";
  n_positions: number;
  has_mandate: boolean;
  mandate: Mandate | null;
  last_committed_at: string | null;
}

export interface MandateResponse {
  portfolio_id: string;
  mandate: Mandate;
  exists: boolean;
  last_risky_target?: number | null;
  last_committed_at?: string | null;
}

export interface Tranche {
  index: number;
  shares: number;
  order_type: "MARKET" | "LIMIT";
  limit_price_local: number | null;
  est_price_base: number;
  est_amount_base: number;
  valid_until: string;
  trigger: string;
}

export interface TranchePlanMeta {
  n_tranches: number;
  n_by_vol: number;
  n_by_cost: number;
  asset_vol: number;
  atr_local: number;
  anchor_price_local: number;
  started_at: string;
  time_stop_date: string;
  time_stop_reached: boolean;
  is_new_plan: boolean;
}

export interface OrderRationale {
  reasons: string[];
  quant_score: number | null;
  quant_rank: number | null;
  qual_composite: number | null;
  qual_as_of: string | null;
  thesis: string | null;
  kill_criteria: string[];
  veto_reasons: string[];
  w_current: number | null;
  w_target: number | null;
  drift_band: number | null;
  risk_contribution_after: number | null;
  asset_vol: number | null;
}

export interface Order {
  ticker: string;
  side: "BUY" | "SELL";
  currency: string;
  price_local: number | null;
  price_base: number | null;
  held: number;
  final_shares: number;
  shares: number;
  est_amount_base: number;
  tranches: Tranche[];
  tranche_plan: TranchePlanMeta | null;
  rationale: OrderRationale;
}

export interface TargetRow {
  ticker: string;
  sector: string | null;
  weight_in_risky: number | null;
  w_target: number | null;
  w_current: number | null;
  target_value: number;
  final_shares: number;
  price_base: number | null;
  asset_vol: number | null;
  qual_composite: number | null;
}

export interface StatmanPoint {
  n: number;
  sigma_theory: number;
  sigma_p10: number | null;
  sigma_p50: number | null;
  sigma_p90: number | null;
}

export interface Statman {
  universe_size: number;
  sigma_bar: number;
  rho_bar: number;
  sigma_inf: number;
  eps: number;
  n_star_risk: number;
  n_max_cost: number | null;
  min_ticket: number | null;
  n_star: number;
  binding: "risk" | "cost" | "universe";
  target_vol: number | null;
  floor_above_target: boolean;
  curve: StatmanPoint[];
  warnings: string[];
}

export interface VolTarget {
  target_vol: number;
  sigma_forecast: number;
  sigma_longrun: number;
  risky_raw: number;
  risky_target: number;
  risky_reference: number | null;
  cash_target: number;
  expected_portfolio_vol: number;
  hysteresis_hold: boolean;
  status: "on_target" | "under_target" | "capped";
  notes: string[];
}

export interface ActionPlan {
  portfolio_id: string;
  portfolio_name: string;
  as_of: string;
  base_currency: string;
  committed: boolean;
  journal_id?: string;
  summary: {
    total_value: number;
    cash_before: number;
    cash_after: number;
    cash_target: number;
    invested_before: number;
    risky_current: number;
    n_orders: number;
    n_buy: number;
    n_sell: number;
    est_fees: number;
    solver: string;
    solver_status: string;
    min_order: number;
  };
  risk: {
    target_vol: number;
    vol_target: VolTarget;
    portfolio_vol_before: number | null;
    portfolio_vol_after: number | null;
    risky_sleeve_vol_longrun: number | null;
    diversification_ratio: number | null;
    effective_number_of_bets: number | null;
    n_lines_target: number;
    var?: {
      limit: number; confidence: number; include_drift: boolean; parametric_after: number | null;
      cvar_after: number | null; bootstrap_after: number | null; risky_cap: number | null;
      binding: boolean; within_limit: boolean;
    };
    beta?: {
      benchmark: string; max_sleeve_beta: number; sleeve_beta: number | null;
      portfolio_beta_after: number | null; floor: number | null; relaxed: string | null;
    };
    diversification?: { ratio: number | null; target_min: number; status: "good" | "below_target" };
    alpha?: {
      expected_return_after: number | null; expected_return_factor_model: number | null;
      ex_ante_style_premium: number | null; in_sample_jensen_alpha: number | null;
      in_sample_jensen_t: number | null;
    };
  };
  statman: Statman | null;
  orders: Order[];
  targets: TargetRow[];
  selection: {
    selected: string[];
    kept_holdings: string[];
    skipped: { ticker: string; reason: string }[];
    excluded: { ticker: string; reason: string }[];
    frozen: string[];
    unbuyable: string[];
  };
  research_queue: string[];
  warnings: string[];
  data_sources?: { primary: string; counts: Record<string, number>; by_ticker: Record<string, string> };
}

export interface HouseholdView {
  total_value: number;
  cash: number;
  invested: number;
  portfolios: {
    portfolio_id: string;
    name: string;
    envelope: string | null;
    value: number;
    cash: number;
    share_of_household: number;
    vol_forecast: number | null;
    target_vol: number | null;
    vol_gap: number | null;
    n_lines: number;
  }[];
  lines: { ticker: string; value: number; weight: number; risk_contribution: number; portfolios: string[] }[];
  overlaps: { ticker: string; portfolios: string[]; value: number; weight: number }[];
  risk: {
    vol_forecast: number;
    vol_longrun: number;
    diversification_ratio: number;
    effective_number_of_bets: number;
    top_risk_contributors: { ticker: string; risk_contribution: number }[];
  } | null;
  sectors: { sector: string; weight: number }[];
  currencies: { currency: string; weight: number }[];
  unpriced: string[];
}

export interface QueueItem {
  ticker: string;
  reason: "holding" | "planned_order" | "plan_selection" | "candidate";
  status: "missing" | "rejected" | "stale";
  last_as_of: string | null;
}

export interface QualAssessment {
  accepted: boolean;
  composite: number | null;
  coverage: number;
  veto: boolean;
  veto_reasons: string[];
  distinct_sources: number;
  stale_evidence: number;
  issues: string[];
}

export interface ReportRow {
  id: string;
  ticker: string;
  as_of: string;
  provider: string | null;
  model: string | null;
  composite: number | null;
  accepted: boolean;
  veto: boolean;
  assessment: QualAssessment;
  created_at: string;
}

export interface Evidence {
  claim: string;
  source_url: string;
  source_title: string | null;
  published: string | null;
}

export interface Pillar {
  status: "assessed" | "unknown";
  score: number | null;
  confidence: number;
  summary: string;
  evidence: Evidence[];
}

export interface QualReportPayload {
  ticker: string;
  company_name: string | null;
  as_of: string;
  pillars: Record<"moat" | "management" | "business_quality" | "competitive_position" | "governance_risk", Pillar>;
  red_flags: { severity: "low" | "medium" | "high"; category: string; evidence: Evidence }[];
  catalysts: string[];
  thesis: string;
  kill_criteria: string[];
  provider: string | null;
  model: string | null;
}

export interface ReportDetail extends ReportRow {
  report: QualReportPayload;
}

export interface AgentKey {
  id: string;
  name: string;
  prefix: string;
  scopes: string[];
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  key?: string;
}
