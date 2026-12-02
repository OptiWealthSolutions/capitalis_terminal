"use client";

import { useState, useEffect, useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { get, post } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { formatCurrency, formatNumber } from "@/lib/utils";
import PlotlyChart from "@/components/charts/PlotlyChart";
import { LoadingSpinner, SkeletonChart } from "@/components/ui/LoadingSpinner";
import {
  ShieldAlert, AlertTriangle, TrendingDown, Activity, Flame,
  Layers, RefreshCw, BarChart2, Zap, ArrowDownRight, Compass,
  Sliders, ChevronRight, FileText, CheckCircle2, SlidersHorizontal,
  Info, Skull, Target
} from "lucide-react";
import toast from "react-hot-toast";

// ---------------------------------------------------------------------------
// Precision Percentage Formatters (Guarantees no 100x double multiplication)
// ---------------------------------------------------------------------------
function fmtPct(v: number | null | undefined, decimals = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${v >= 0 ? "+" : ""}${v.toFixed(decimals)}%`;
}

function fmtPctAbs(v: number | null | undefined, decimals = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${v.toFixed(decimals)}%`;
}

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------
interface SavedPortfolio {
  id: string;
  name: string;
  tickers: string[];
  weights: number[];
  capital: number;
}

interface TrackerPortfolio {
  id: string;
  name: string;
  positions: { ticker: string; shares: number; entry_price: number }[];
}

interface StressSummary {
  worst_crisis_name: string;
  worst_crisis_drawdown_pct: number;
  worst_crisis_max_loss_eur: number;
  tail_risk_index: number;
  var_99_10d_eur: number;
  cvar_99_1d_eur: number;
  l_var_99_1d_eur: number;
  diversification_ratio_normal: number;
  diversification_ratio_stressed: number;
  diversification_evaporation_pct: number;
}

interface VarTableRow {
  model: string;
  var_95_1d_pct: number;
  var_95_1d_eur: number;
  var_99_1d_pct: number;
  var_99_1d_eur: number;
  var_99_10d_pct: number;
  var_99_10d_eur: number;
  cvar_99_1d_pct: number;
  cvar_99_1d_eur: number;
}

interface CrisisReplay {
  scenario: {
    id: string;
    name: string;
    period: string;
    trading_days: number;
    mkt_drawdown_pct: number;
    vol_multiplier: number;
    rate_shift_bps: number;
    description: string;
    category: string;
  };
  portfolio_beta: number;
  portfolio_max_drawdown_pct: number;
  benchmark_max_drawdown_pct: number;
  max_loss_eur: number;
  trough_portfolio_value: number;
  recovery_days_estimate: number;
  days: string[];
  portfolio_curve: number[];
  benchmark_curve: number[];
  asset_breakdown: {
    ticker: string;
    weight_pct: number;
    beta: number;
    loss_pct: number;
    loss_eur: number;
    loss_contribution_pct: number;
  }[];
}

interface HeatmapCell {
  equity_shock_pct: number;
  rate_shock_bps: number;
  portfolio_return_pct: number;
  portfolio_pnl_eur: number;
}

interface StressTestResponse {
  status: string;
  tickers: string[];
  weights: number[];
  capital: number;
  summary: StressSummary;
  distributional_kpis: {
    annualized_volatility: number;
    daily_volatility: number;
    skewness: number;
    excess_kurtosis: number;
    tail_risk_index: number;
    diversification_ratio_normal: number;
    diversification_ratio_stressed: number;
    diversification_evaporation_pct: number;
    var_table: VarTableRow[];
    liquidity_adjusted: {
      l_var_99_1d_eur: number;
      l_var_99_10d_eur: number;
      liquidity_premium_pct: number;
      liquidity_haircut_eur: number;
    };
    pct_risk_contrib: number[];
  };
  historical_replays: Record<string, CrisisReplay>;
  macro_sensitivity: {
    equity_shocks: number[];
    rate_shocks: number[];
    heatmap_matrix: HeatmapCell[][];
    custom_shock_result: {
      inputs: Record<string, number>;
      portfolio_beta: number;
      projected_return_pct: number;
      projected_pnl_eur: number;
      stressed_portfolio_value: number;
      asset_impacts: {
        ticker: string;
        weight_pct: number;
        beta: number;
        projected_return_pct: number;
        projected_pnl_eur: number;
      }[];
    };
  };
  reverse_stress: {
    target_loss_pct: number;
    target_loss_eur: number;
    portfolio_beta: number;
    breach_vector: {
      pure_market_drop_pct: number;
      pure_rate_hike_bps: number;
      joint_shock: {
        equity_market_drop_pct: number;
        rate_hike_bps: number;
      };
    };
    single_asset_vulnerability: {
      ticker: string;
      weight_pct: number;
      asset_crash_shock_pct: number;
      portfolio_impact_pct: number;
      portfolio_impact_eur: number;
      loss_share_of_target_pct: number;
    }[];
    primary_failure_asset: string;
  };
}

type TabType = "crises" | "sensitivity" | "distribution" | "reverse";

// ---------------------------------------------------------------------------
// Page Component
// ---------------------------------------------------------------------------
export default function StressTestingPage() {
  const { t } = useI18n();

  // Active Tab
  const [activeTab, setActiveTab] = useState<TabType>("crises");

  // Portfolio Selection
  const [selectedPortfolioId, setSelectedPortfolioId] = useState<string>("");
  const [selectedCrisisKey, setSelectedCrisisKey] = useState<string>("gfc_2008");

  // Custom Macro Shocks
  const [equityShock, setEquityShock] = useState<number>(-20);
  const [rateShock, setRateShock] = useState<number>(150);
  const [vixShock, setVixShock] = useState<number>(60);
  const [oilShock, setOilShock] = useState<number>(0);

  // Reverse Stress Target
  const [reverseTargetPct, setReverseTargetPct] = useState<number>(-25);

  // 1. Fetch available saved & tracker portfolios
  const { data: savedPortfolios = [] } = useQuery<SavedPortfolio[]>({
    queryKey: ["saved_portfolios"],
    queryFn: () => get<SavedPortfolio[]>("/portfolio"),
  });

  const { data: trackerPortfolios = [] } = useQuery<TrackerPortfolio[]>({
    queryKey: ["tracker_portfolios"],
    queryFn: () => get<TrackerPortfolio[]>("/portfolio/tracker"),
  });

  // Combine options
  const portfolioOptions = useMemo(() => {
    const list: { id: string; name: string; type: "saved" | "tracker"; count: number }[] = [];
    savedPortfolios.forEach((p) => {
      list.push({
        id: p.id || p.name,
        name: p.name,
        type: "saved",
        count: p.tickers?.length || 0,
      });
    });
    trackerPortfolios.forEach((p) => {
      list.push({
        id: p.id || p.name,
        name: `${p.name} (Live Tracker)`,
        type: "tracker",
        count: p.positions?.length || 0,
      });
    });
    return list;
  }, [savedPortfolios, trackerPortfolios]);

  // Set initial portfolio if none selected
  useEffect(() => {
    if (!selectedPortfolioId && portfolioOptions.length > 0) {
      setSelectedPortfolioId(portfolioOptions[0].id);
    }
  }, [portfolioOptions, selectedPortfolioId]);

  // 2. Fetch Stress Test Calculation
  const {
    data: stressData,
    isLoading,
    isFetching,
    refetch,
  } = useQuery<StressTestResponse>({
    queryKey: [
      "stress_test",
      selectedPortfolioId,
      equityShock,
      rateShock,
      vixShock,
      oilShock,
      reverseTargetPct,
    ],
    queryFn: async () => {
      const payload = {
        portfolio_id: selectedPortfolioId || undefined,
        capital: 50000.0,
        custom_macro_shock: {
          equity_shock_pct: equityShock,
          rate_shock_bps: rateShock,
          vix_shock_pct: vixShock,
          oil_shock_pct: oilShock,
        },
        reverse_stress_target_pct: reverseTargetPct,
      };
      return await post<StressTestResponse>("/portfolio/stress-test", payload);
    },
    enabled: !!selectedPortfolioId || portfolioOptions.length > 0,
    staleTime: 60 * 1000,
  });

  const activeCrisis = stressData?.historical_replays?.[selectedCrisisKey] || null;

  return (
    <div className="space-y-6 pb-16 min-w-0 max-w-full overflow-x-hidden text-sm">
      {/* ── Page Header & Portfolio Selector ── */}
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4 border-b border-[var(--border)] pb-4">
        <div>
          <div className="flex items-center gap-2">
            <span className="p-1.5 rounded bg-rose-500/10 text-rose-400 border border-rose-500/20">
              <ShieldAlert size={20} />
            </span>
            <h1 className="text-xl font-bold tracking-tight text-[var(--t1)] uppercase">
              Institutional Stress Testing Hub
            </h1>
            <span className="badge badge-rose text-[0.65rem] font-mono tracking-widest px-2 py-0.5">
              BASEL III / FRTB
            </span>
          </div>
          <p className="text-xs text-[var(--t3)] mt-1">
            Extreme tail-risk simulation, multi-factor macro shocks, historical crisis replays, and reverse stress testing.
          </p>
        </div>

        {/* Controls */}
        <div className="flex items-center gap-2 flex-wrap">
          <select
            value={selectedPortfolioId}
            onChange={(e) => setSelectedPortfolioId(e.target.value)}
            className="bg-[var(--bg-card)] border border-[var(--border)] text-[var(--t1)] rounded px-3 py-1.5 text-xs font-mono focus:outline-none focus:border-rose-500"
          >
            {portfolioOptions.length === 0 ? (
              <option value="">No portfolios detected</option>
            ) : (
              portfolioOptions.map((opt) => (
                <option key={opt.id} value={opt.id}>
                  {opt.name} ({opt.count} assets)
                </option>
              ))
            )}
          </select>

          <button
            onClick={() => {
              refetch();
              toast.success("Recalculating stress scenarios...");
            }}
            disabled={isFetching}
            className="flex items-center gap-1.5 bg-[var(--bg-card)] hover:bg-[var(--bg-surface)] border border-[var(--border)] text-[var(--t1)] px-3 py-1.5 rounded text-xs transition"
          >
            <RefreshCw size={13} className={isFetching ? "animate-spin text-rose-400" : ""} />
            <span>Recalculate</span>
          </button>
        </div>
      </div>

      {isLoading && !stressData ? (
        <div className="py-20 flex flex-col items-center justify-center gap-3">
          <LoadingSpinner size="lg" />
          <span className="text-xs font-mono text-[var(--t3)]">
            Executing vectorized factor projections and extreme value simulations...
          </span>
        </div>
      ) : !stressData ? (
        <div className="p-8 text-center rounded border border-[var(--border)] bg-[var(--bg-card)] text-[var(--t3)]">
          No stress test data returned. Ensure a valid portfolio is selected.
        </div>
      ) : (
        <>
          {/* ── Top Institutional KPI Strip ── */}
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
            {/* Worst Crisis Max DD */}
            <div className="card p-3 bg-[var(--bg-card)] border border-[var(--border)] relative overflow-hidden">
              <div className="text-[0.6875rem] font-medium text-[var(--t3)] uppercase tracking-wider">
                Worst Crisis Drop
              </div>
              <div className="text-base font-bold font-mono mt-1 text-rose-400">
                {fmtPct(stressData.summary.worst_crisis_drawdown_pct)}
              </div>
              <div className="text-[0.625rem] text-[var(--t3)] truncate mt-0.5">
                {stressData.summary.worst_crisis_name}
              </div>
            </div>

            {/* Cornish-Fisher 99% 10d VaR */}
            <div className="card p-3 bg-[var(--bg-card)] border border-[var(--border)]">
              <div className="text-[0.6875rem] font-medium text-[var(--t3)] uppercase tracking-wider">
                10-Day VaR (99%)
              </div>
              <div className="text-base font-bold font-mono mt-1 text-rose-400">
                -{formatCurrency(stressData.summary.var_99_10d_eur)}
              </div>
              <div className="text-[0.625rem] text-[var(--t3)] mt-0.5">
                Cornish-Fisher Skewed
              </div>
            </div>

            {/* Expected Shortfall (CVaR 99%) */}
            <div className="card p-3 bg-[var(--bg-card)] border border-[var(--border)]">
              <div className="text-[0.6875rem] font-medium text-[var(--t3)] uppercase tracking-wider">
                1-Day CVaR (99%)
              </div>
              <div className="text-base font-bold font-mono mt-1 text-rose-400">
                -{formatCurrency(stressData.summary.cvar_99_1d_eur)}
              </div>
              <div className="text-[0.625rem] text-[var(--t3)] mt-0.5">
                Expected Tail Shortfall
              </div>
            </div>

            {/* Liquidity-Adjusted VaR */}
            <div className="card p-3 bg-[var(--bg-card)] border border-[var(--border)]">
              <div className="text-[0.6875rem] font-medium text-[var(--t3)] uppercase tracking-wider">
                Liquidity VaR (L-VaR)
              </div>
              <div className="text-base font-bold font-mono mt-1 text-amber-400">
                -{formatCurrency(stressData.summary.l_var_99_1d_eur)}
              </div>
              <div className="text-[0.625rem] text-[var(--t3)] mt-0.5">
                +Spread & Impact Haircut
              </div>
            </div>

            {/* Tail Risk Index */}
            <div className="card p-3 bg-[var(--bg-card)] border border-[var(--border)]">
              <div className="text-[0.6875rem] font-medium text-[var(--t3)] uppercase tracking-wider">
                Tail Risk Index
              </div>
              <div className="text-base font-bold font-mono mt-1 text-[var(--t1)]">
                {stressData.summary.tail_risk_index.toFixed(2)}
                <span className="text-[0.625rem] font-normal text-[var(--t3)] ml-1">/ 5.0</span>
              </div>
              <div className="text-[0.625rem] text-[var(--t3)] mt-0.5">
                Skew: {stressData.distributional_kpis.skewness.toFixed(2)} · Kurt: {stressData.distributional_kpis.excess_kurtosis.toFixed(2)}
              </div>
            </div>

            {/* Diversification Evaporation */}
            <div className="card p-3 bg-[var(--bg-card)] border border-[var(--border)]">
              <div className="text-[0.6875rem] font-medium text-[var(--t3)] uppercase tracking-wider">
                Diversif. Loss
              </div>
              <div className="text-base font-bold font-mono mt-1 text-amber-400">
                -{fmtPctAbs(stressData.summary.diversification_evaporation_pct)}
              </div>
              <div className="text-[0.625rem] text-[var(--t3)] mt-0.5">
                {stressData.summary.diversification_ratio_normal.toFixed(2)}x → {stressData.summary.diversification_ratio_stressed.toFixed(2)}x
              </div>
            </div>
          </div>

          {/* ── Navigation Tabs ── */}
          <div className="flex border-b border-[var(--border)] gap-1">
            <button
              onClick={() => setActiveTab("crises")}
              className={`px-4 py-2 text-xs font-medium border-b-2 transition flex items-center gap-1.5 ${
                activeTab === "crises"
                  ? "border-rose-500 text-rose-400 font-semibold"
                  : "border-transparent text-[var(--t3)] hover:text-[var(--t1)]"
              }`}
            >
              <Flame size={14} />
              <span>Historical Crisis Replays</span>
            </button>
            <button
              onClick={() => setActiveTab("sensitivity")}
              className={`px-4 py-2 text-xs font-medium border-b-2 transition flex items-center gap-1.5 ${
                activeTab === "sensitivity"
                  ? "border-rose-500 text-rose-400 font-semibold"
                  : "border-transparent text-[var(--t3)] hover:text-[var(--t1)]"
              }`}
            >
              <SlidersHorizontal size={14} />
              <span>Macro Factor Shocks & 2D Matrix</span>
            </button>
            <button
              onClick={() => setActiveTab("distribution")}
              className={`px-4 py-2 text-xs font-medium border-b-2 transition flex items-center gap-1.5 ${
                activeTab === "distribution"
                  ? "border-rose-500 text-rose-400 font-semibold"
                  : "border-transparent text-[var(--t3)] hover:text-[var(--t1)]"
              }`}
            >
              <BarChart2 size={14} />
              <span>Distributional Tail Risk & Advanced VaR</span>
            </button>
            <button
              onClick={() => setActiveTab("reverse")}
              className={`px-4 py-2 text-xs font-medium border-b-2 transition flex items-center gap-1.5 ${
                activeTab === "reverse"
                  ? "border-rose-500 text-rose-400 font-semibold"
                  : "border-transparent text-[var(--t3)] hover:text-[var(--t1)]"
              }`}
            >
              <Skull size={14} />
              <span>Reverse Stress Testing</span>
            </button>
          </div>

          {/* ════════════════════════════════════════════════════════════════ */}
          {/* TAB 1: HISTORICAL CRISIS REPLAYS */}
          {/* ════════════════════════════════════════════════════════════════ */}
          {activeTab === "crises" && activeCrisis && (
            <div className="space-y-6">
              {/* Crisis Selection Chips */}
              <div className="flex gap-2 overflow-x-auto pb-1">
                {Object.keys(stressData.historical_replays).map((key) => {
                  const rep = stressData.historical_replays[key];
                  const isSel = key === selectedCrisisKey;
                  return (
                    <button
                      key={key}
                      onClick={() => setSelectedCrisisKey(key)}
                      className={`flex-shrink-0 px-3 py-2 rounded text-left border transition ${
                        isSel
                          ? "bg-rose-500/10 border-rose-500 text-rose-300 shadow-sm"
                          : "bg-[var(--bg-card)] border-[var(--border)] text-[var(--t2)] hover:border-[var(--t3)]"
                      }`}
                    >
                      <div className="text-[0.6875rem] font-bold uppercase truncate max-w-[170px]">
                        {rep.scenario.name.split("(")[0]}
                      </div>
                      <div className="flex items-center gap-2 mt-1">
                        <span className="font-mono text-xs font-bold text-rose-400">
                          {fmtPct(rep.portfolio_max_drawdown_pct)}
                        </span>
                        <span className="text-[0.625rem] text-[var(--t3)]">
                          {rep.scenario.trading_days}d
                        </span>
                      </div>
                    </button>
                  );
                })}
              </div>

              {/* Active Scenario Description Banner */}
              <div className="p-3.5 rounded bg-[var(--bg-card)] border border-[var(--border)] flex flex-col md:flex-row md:items-center justify-between gap-3">
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <span className="badge badge-rose text-[0.65rem] font-mono">
                      {activeCrisis.scenario.category}
                    </span>
                    <span className="font-semibold text-sm text-[var(--t1)]">
                      {activeCrisis.scenario.name}
                    </span>
                    <span className="text-xs text-[var(--t3)] font-mono">
                      ({activeCrisis.scenario.period})
                    </span>
                  </div>
                  <p className="text-xs text-[var(--t2)] max-w-3xl">
                    {activeCrisis.scenario.description}
                  </p>
                </div>
                <div className="flex items-center gap-4 flex-shrink-0 font-mono text-xs">
                  <div>
                    <span className="text-[var(--t3)] block text-[0.625rem]">PORTFOLIO BETA</span>
                    <span className="font-bold text-[var(--t1)]">{activeCrisis.portfolio_beta}</span>
                  </div>
                  <div>
                    <span className="text-[var(--t3)] block text-[0.625rem]">BENCHMARK DROP</span>
                    <span className="font-bold text-rose-400">{fmtPct(activeCrisis.benchmark_max_drawdown_pct)}</span>
                  </div>
                  <div>
                    <span className="text-[var(--t3)] block text-[0.625rem]">EST. RECOVERY</span>
                    <span className="font-bold text-amber-400">{activeCrisis.recovery_days_estimate} days</span>
                  </div>
                </div>
              </div>

              {/* Drawdown Curve vs Benchmark */}
              <div className="card p-4 bg-[var(--bg-card)] border border-[var(--border)] space-y-3">
                <div className="flex items-center justify-between">
                  <div>
                    <h3 className="font-semibold text-xs text-[var(--t1)] uppercase tracking-wider">
                      Drawdown Trajectory During Crisis
                    </h3>
                    <p className="text-[0.6875rem] text-[var(--t3)]">
                      Daily cumulative portfolio equity curve vs Benchmark over {activeCrisis.days.length} trading days.
                    </p>
                  </div>
                  <div className="flex items-center gap-3 font-mono text-xs">
                    <div className="flex items-center gap-1.5">
                      <span className="w-2.5 h-2.5 rounded-full bg-rose-500"></span>
                      <span className="text-[var(--t2)]">Portfolio: {fmtPct(activeCrisis.portfolio_max_drawdown_pct)}</span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <span className="w-2.5 h-2.5 rounded-full bg-slate-500"></span>
                      <span className="text-[var(--t3)]">S&P 500: {fmtPct(activeCrisis.benchmark_max_drawdown_pct)}</span>
                    </div>
                  </div>
                </div>

                <PlotlyChart
                  card={false}
                  height={320}
                  data={[
                    {
                      x: activeCrisis.days,
                      y: activeCrisis.portfolio_curve,
                      type: "scatter",
                      mode: "lines",
                      name: "Stressed Portfolio",
                      line: { color: "#f43f5e", width: 2.2 },
                    },
                    {
                      x: activeCrisis.days,
                      y: activeCrisis.benchmark_curve,
                      type: "scatter",
                      mode: "lines",
                      name: "Crisis Benchmark (S&P 500)",
                      line: { color: "#64748b", width: 1.5, dash: "dot" },
                    },
                  ]}
                  layout={{
                    yaxis: {
                      title: { text: "Portfolio Value (€)" },
                      tickformat: ",.0f",
                    },
                    xaxis: {
                      title: { text: "Trading Days from Crisis Onset" },
                      showgrid: true,
                    },
                  }}
                />
              </div>

              {/* Asset Waterfall Loss Table */}
              <div className="card p-4 bg-[var(--bg-card)] border border-[var(--border)] space-y-3">
                <div className="flex items-center justify-between">
                  <div>
                    <h3 className="font-semibold text-xs text-[var(--t1)] uppercase tracking-wider">
                      Asset-by-Asset Loss Waterfall at Trough
                    </h3>
                    <p className="text-[0.6875rem] text-[var(--t3)]">
                      Decomposition of drawdown by position under {activeCrisis.scenario.name}.
                    </p>
                  </div>
                  <span className="font-mono text-xs font-bold text-rose-400">
                    Total Loss: -{formatCurrency(activeCrisis.max_loss_eur)}
                  </span>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-left font-mono text-xs">
                    <thead>
                      <tr className="border-b border-[var(--border)] text-[var(--t3)] text-[0.6875rem]">
                        <th className="py-2">TICKER</th>
                        <th className="py-2 text-right">WEIGHT</th>
                        <th className="py-2 text-right">BETA</th>
                        <th className="py-2 text-right">TROUGH DROP</th>
                        <th className="py-2 text-right">P&L LOSS (€)</th>
                        <th className="py-2 text-right">CONTRIB. TO TOTAL LOSS</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border)]">
                      {activeCrisis.asset_breakdown.map((row) => (
                        <tr key={row.ticker} className="hover:bg-[var(--bg-surface)] transition">
                          <td className="py-2 font-bold text-[var(--t1)]">{row.ticker}</td>
                          <td className="py-2 text-right text-[var(--t2)]">{row.weight_pct.toFixed(1)}%</td>
                          <td className="py-2 text-right text-[var(--t2)]">{row.beta.toFixed(2)}</td>
                          <td className="py-2 text-right text-rose-400">{fmtPct(row.loss_pct)}</td>
                          <td className="py-2 text-right text-rose-400 font-bold">
                            -{formatCurrency(Math.abs(row.loss_eur))}
                          </td>
                          <td className="py-2 text-right">
                            <div className="flex items-center justify-end gap-2">
                              <span className="text-[var(--t2)]">{row.loss_contribution_pct.toFixed(1)}%</span>
                              <div className="w-16 bg-slate-800 rounded-full h-1.5 overflow-hidden">
                                <div
                                  className="bg-rose-500 h-full rounded-full"
                                  style={{ width: `${Math.min(100, Math.max(0, row.loss_contribution_pct))}%` }}
                                ></div>
                              </div>
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}

          {/* ════════════════════════════════════════════════════════════════ */}
          {/* TAB 2: MACRO FACTOR SHOCKS & 2D MATRIX */}
          {/* ════════════════════════════════════════════════════════════════ */}
          {activeTab === "sensitivity" && (
            <div className="space-y-6">
              {/* Sliders Card */}
              <div className="card p-4 bg-[var(--bg-card)] border border-[var(--border)] space-y-4">
                <div className="flex items-center justify-between">
                  <h3 className="font-semibold text-xs text-[var(--t1)] uppercase tracking-wider">
                    Hypothetical Multi-Factor Macro Sliders
                  </h3>
                  <span className="text-[0.6875rem] text-[var(--t3)] font-mono">
                    Real-time linear factor projection
                  </span>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                  {/* Equity Shock */}
                  <div className="space-y-1.5 bg-[var(--bg-surface)] p-3 rounded border border-[var(--border)]">
                    <div className="flex justify-between text-xs">
                      <span className="text-[var(--t3)]">Equity Market Shock</span>
                      <span className="font-mono font-bold text-rose-400">{equityShock}%</span>
                    </div>
                    <input
                      type="range"
                      min="-50"
                      max="20"
                      step="5"
                      value={equityShock}
                      onChange={(e) => setEquityShock(Number(e.target.value))}
                      className="w-full accent-rose-500"
                    />
                    <div className="flex justify-between text-[0.625rem] text-[var(--t3)] font-mono">
                      <span>-50% (Crash)</span>
                      <span>+20% (Rally)</span>
                    </div>
                  </div>

                  {/* Rate Shock */}
                  <div className="space-y-1.5 bg-[var(--bg-surface)] p-3 rounded border border-[var(--border)]">
                    <div className="flex justify-between text-xs">
                      <span className="text-[var(--t3)]">Yield Shift (Rates)</span>
                      <span className="font-mono font-bold text-amber-400">+{rateShock} bps</span>
                    </div>
                    <input
                      type="range"
                      min="-200"
                      max="400"
                      step="25"
                      value={rateShock}
                      onChange={(e) => setRateShock(Number(e.target.value))}
                      className="w-full accent-amber-500"
                    />
                    <div className="flex justify-between text-[0.625rem] text-[var(--t3)] font-mono">
                      <span>-200 bps</span>
                      <span>+400 bps</span>
                    </div>
                  </div>

                  {/* VIX Spike */}
                  <div className="space-y-1.5 bg-[var(--bg-surface)] p-3 rounded border border-[var(--border)]">
                    <div className="flex justify-between text-xs">
                      <span className="text-[var(--t3)]">VIX Volatility Spike</span>
                      <span className="font-mono font-bold text-rose-400">+{vixShock}%</span>
                    </div>
                    <input
                      type="range"
                      min="0"
                      max="200"
                      step="10"
                      value={vixShock}
                      onChange={(e) => setVixShock(Number(e.target.value))}
                      className="w-full accent-rose-500"
                    />
                    <div className="flex justify-between text-[0.625rem] text-[var(--t3)] font-mono">
                      <span>Calm (0%)</span>
                      <span>Panic (+200%)</span>
                    </div>
                  </div>

                  {/* Oil Shock */}
                  <div className="space-y-1.5 bg-[var(--bg-surface)] p-3 rounded border border-[var(--border)]">
                    <div className="flex justify-between text-xs">
                      <span className="text-[var(--t3)]">Oil / Energy Shock</span>
                      <span className="font-mono font-bold text-[var(--t1)]">
                        {oilShock >= 0 ? `+${oilShock}` : oilShock}%
                      </span>
                    </div>
                    <input
                      type="range"
                      min="-50"
                      max="100"
                      step="10"
                      value={oilShock}
                      onChange={(e) => setOilShock(Number(e.target.value))}
                      className="w-full accent-indigo-500"
                    />
                    <div className="flex justify-between text-[0.625rem] text-[var(--t3)] font-mono">
                      <span>-50% (Rout)</span>
                      <span>+100% (Supply shock)</span>
                    </div>
                  </div>
                </div>

                {/* Live Custom Shock Output Card */}
                {stressData.macro_sensitivity.custom_shock_result && (
                  <div className="p-3 bg-[var(--bg-surface)] border border-[var(--border)] rounded flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                    <div className="flex items-center gap-2">
                      <span className="badge badge-rose font-mono text-[0.65rem]">PROJECTED RESULT</span>
                      <span className="text-xs text-[var(--t2)]">
                        Under selected macro shocks, estimated portfolio P&L:
                      </span>
                    </div>
                    <div className="flex items-center gap-4 font-mono">
                      <div>
                        <span className="text-[0.625rem] text-[var(--t3)] block">RETURN</span>
                        <span
                          className={`text-sm font-bold ${
                            stressData.macro_sensitivity.custom_shock_result.projected_return_pct >= 0
                              ? "text-emerald-400"
                              : "text-rose-400"
                          }`}
                        >
                          {fmtPct(
                            stressData.macro_sensitivity.custom_shock_result.projected_return_pct
                          )}
                        </span>
                      </div>
                      <div>
                        <span className="text-[0.625rem] text-[var(--t3)] block">P&L (€)</span>
                        <span
                          className={`text-sm font-bold ${
                            stressData.macro_sensitivity.custom_shock_result.projected_pnl_eur >= 0
                              ? "text-emerald-400"
                              : "text-rose-400"
                          }`}
                        >
                          {formatCurrency(
                            stressData.macro_sensitivity.custom_shock_result.projected_pnl_eur
                          )}
                        </span>
                      </div>
                      <div>
                        <span className="text-[0.625rem] text-[var(--t3)] block">STRESSED VALUE</span>
                        <span className="text-sm font-bold text-[var(--t1)]">
                          {formatCurrency(
                            stressData.macro_sensitivity.custom_shock_result.stressed_portfolio_value
                          )}
                        </span>
                      </div>
                    </div>
                  </div>
                )}
              </div>

              {/* 2D Sensitivity Matrix Heatmap */}
              <div className="card p-4 bg-[var(--bg-card)] border border-[var(--border)] space-y-3">
                <div>
                  <h3 className="font-semibold text-xs text-[var(--t1)] uppercase tracking-wider">
                    2D Sensitivity Matrix (Equity Shock vs Yield Shift)
                  </h3>
                  <p className="text-[0.6875rem] text-[var(--t3)]">
                    Projected portfolio P&L (%) across simultaneous equity index and bond yield movements.
                  </p>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-center font-mono text-xs border-collapse">
                    <thead>
                      <tr>
                        <th className="p-2 text-left text-[0.6875rem] text-[var(--t3)] font-medium border border-[var(--border)] bg-[var(--bg-surface)]">
                          RATE SHOCK \ EQUITY SHOCK
                        </th>
                        {stressData.macro_sensitivity.equity_shocks.map((s) => (
                          <th
                            key={s}
                            className="p-2 text-[0.6875rem] font-bold border border-[var(--border)] bg-[var(--bg-surface)] text-[var(--t1)]"
                          >
                            {s >= 0 ? `+${s}` : s}%
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {stressData.macro_sensitivity.heatmap_matrix.map((row, rIdx) => {
                        const rateBps = stressData.macro_sensitivity.rate_shocks[rIdx];
                        return (
                          <tr key={rateBps}>
                            <td className="p-2 text-left font-bold text-[var(--t2)] border border-[var(--border)] bg-[var(--bg-surface)] whitespace-nowrap">
                              {rateBps >= 0 ? `+${rateBps}` : rateBps} bps
                            </td>
                            {row.map((cell, cIdx) => {
                              const ret = cell.portfolio_return_pct;
                              // Heatmap color interpolation
                              let bg = "#111622";
                              let textColor = "#f8fafc";
                              if (ret <= -25) {
                                bg = "rgba(220, 38, 38, 0.45)"; // deep crimson
                              } else if (ret <= -10) {
                                bg = "rgba(239, 68, 68, 0.25)"; // red
                              } else if (ret < 0) {
                                bg = "rgba(239, 68, 68, 0.12)"; // muted red
                              } else if (ret === 0) {
                                bg = "rgba(100, 116, 139, 0.1)"; // neutral
                              } else if (ret <= 10) {
                                bg = "rgba(16, 185, 129, 0.18)"; // green
                              } else {
                                bg = "rgba(16, 185, 129, 0.35)"; // strong emerald
                              }

                              return (
                                <td
                                  key={cIdx}
                                  style={{ backgroundColor: bg }}
                                  className="p-2 border border-[var(--border)] font-bold transition hover:scale-105"
                                  title={`P&L: ${formatCurrency(cell.portfolio_pnl_eur)}`}
                                >
                                  <div style={{ color: textColor }}>{fmtPct(ret)}</div>
                                  <div className="text-[0.6rem] opacity-75 font-normal">
                                    {formatCurrency(cell.portfolio_pnl_eur)}
                                  </div>
                                </td>
                              );
                            })}
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}

          {/* ════════════════════════════════════════════════════════════════ */}
          {/* TAB 3: DISTRIBUTIONAL TAIL RISK & ADVANCED VAR */}
          {/* ════════════════════════════════════════════════════════════════ */}
          {activeTab === "distribution" && (
            <div className="space-y-6">
              {/* Model Comparison Table */}
              <div className="card p-4 bg-[var(--bg-card)] border border-[var(--border)] space-y-3">
                <div className="flex items-center justify-between">
                  <div>
                    <h3 className="font-semibold text-xs text-[var(--t1)] uppercase tracking-wider">
                      Distributional Tail Risk Models Comparison
                    </h3>
                    <p className="text-[0.6875rem] text-[var(--t3)]">
                      Comparing Gaussian, Historical, Cornish-Fisher (higher moments), and Extreme Value Theory (EVT/GPD).
                    </p>
                  </div>
                  <span className="badge badge-rose text-[0.65rem] font-mono">
                    BASEL III INTERNAL MODELS
                  </span>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-left font-mono text-xs">
                    <thead>
                      <tr className="border-b border-[var(--border)] text-[var(--t3)] text-[0.6875rem]">
                        <th className="py-2.5">MODEL FRAMEWORK</th>
                        <th className="py-2.5 text-right">VaR 95% (1d)</th>
                        <th className="py-2.5 text-right">VaR 99% (1d)</th>
                        <th className="py-2.5 text-right">10-DAY BASEL VaR (99%)</th>
                        <th className="py-2.5 text-right">EXPECTED SHORTFALL (CVaR 99%)</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border)]">
                      {stressData.distributional_kpis.var_table.map((row) => (
                        <tr key={row.model} className="hover:bg-[var(--bg-surface)] transition">
                          <td className="py-2.5 font-bold text-[var(--t1)]">{row.model}</td>
                          <td className="py-2.5 text-right text-[var(--t2)]">
                            {fmtPctAbs(row.var_95_1d_pct)}
                            <span className="block text-[0.625rem] text-[var(--t3)] font-normal">
                              -{formatCurrency(row.var_95_1d_eur)}
                            </span>
                          </td>
                          <td className="py-2.5 text-right text-rose-400 font-semibold">
                            {fmtPctAbs(row.var_99_1d_pct)}
                            <span className="block text-[0.625rem] text-rose-400/70 font-normal">
                              -{formatCurrency(row.var_99_1d_eur)}
                            </span>
                          </td>
                          <td className="py-2.5 text-right text-rose-400 font-bold">
                            {fmtPctAbs(row.var_99_10d_pct)}
                            <span className="block text-[0.625rem] text-rose-400/80 font-normal">
                              -{formatCurrency(row.var_99_10d_eur)}
                            </span>
                          </td>
                          <td className="py-2.5 text-right text-rose-400 font-bold">
                            {fmtPctAbs(row.cvar_99_1d_pct)}
                            <span className="block text-[0.625rem] text-rose-400/80 font-normal">
                              -{formatCurrency(row.cvar_99_1d_eur)}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Liquidity Risk Haircut & Component VaR */}
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                {/* Liquidity Risk Card */}
                <div className="card p-4 bg-[var(--bg-card)] border border-[var(--border)] space-y-3">
                  <div className="flex items-center justify-between">
                    <h3 className="font-semibold text-xs text-[var(--t1)] uppercase tracking-wider">
                      Liquidity-Adjusted VaR (L-VaR)
                    </h3>
                    <span className="badge badge-amber font-mono text-[0.65rem]">
                      BANGIA ET AL. FRAMEWORK
                    </span>
                  </div>
                  <p className="text-xs text-[var(--t3)]">
                    Standard VaR assumes instant costless liquidation. L-VaR penalizes bid-ask spreads and market impact during rapid liquidation.
                  </p>

                  <div className="grid grid-cols-2 gap-3 pt-2">
                    <div className="p-3 bg-[var(--bg-surface)] rounded border border-[var(--border)]">
                      <span className="text-[0.625rem] text-[var(--t3)] block">1-DAY L-VaR (99%)</span>
                      <span className="font-mono text-base font-bold text-amber-400">
                        -{formatCurrency(stressData.distributional_kpis.liquidity_adjusted.l_var_99_1d_eur)}
                      </span>
                    </div>
                    <div className="p-3 bg-[var(--bg-surface)] rounded border border-[var(--border)]">
                      <span className="text-[0.625rem] text-[var(--t3)] block">LIQUIDITY HAIRCUT</span>
                      <span className="font-mono text-base font-bold text-[var(--t1)]">
                        +{formatCurrency(stressData.distributional_kpis.liquidity_adjusted.liquidity_haircut_eur)}
                      </span>
                    </div>
                  </div>
                </div>

                {/* Risk Contribution per Asset */}
                <div className="card p-4 bg-[var(--bg-card)] border border-[var(--border)] space-y-3">
                  <h3 className="font-semibold text-xs text-[var(--t1)] uppercase tracking-wider">
                    Component VaR (% Risk Contribution)
                  </h3>
                  <p className="text-xs text-[var(--t3)]">
                    Marginal risk contribution to total portfolio variance ($w_i \times (\Sigma w)_i / \sigma_p^2$).
                  </p>

                  <div className="space-y-2 pt-2">
                    {stressData.tickers.map((t, idx) => {
                      const contrib = stressData.distributional_kpis.pct_risk_contrib[idx] || 0;
                      const weight = (stressData.weights[idx] || 0) * 100;
                      return (
                        <div key={t} className="flex items-center justify-between text-xs font-mono">
                          <div className="flex items-center gap-2">
                            <span className="font-bold text-[var(--t1)] w-14">{t}</span>
                            <span className="text-[var(--t3)] text-[0.6875rem]">({weight.toFixed(1)}% w)</span>
                          </div>
                          <div className="flex items-center gap-3">
                            <div className="w-28 bg-slate-800 rounded-full h-2 overflow-hidden">
                              <div
                                className="bg-rose-500 h-full rounded-full"
                                style={{ width: `${Math.min(100, Math.max(0, contrib))}%` }}
                              ></div>
                            </div>
                            <span className="w-12 text-right text-rose-400 font-bold">{contrib.toFixed(1)}%</span>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* ════════════════════════════════════════════════════════════════ */}
          {/* TAB 4: REVERSE STRESS TESTING */}
          {/* ════════════════════════════════════════════════════════════════ */}
          {activeTab === "reverse" && (
            <div className="space-y-6">
              {/* Target Loss Selector */}
              <div className="card p-4 bg-[var(--bg-card)] border border-[var(--border)] space-y-4">
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                  <div>
                    <h3 className="font-semibold text-xs text-[var(--t1)] uppercase tracking-wider flex items-center gap-1.5">
                      <Target size={14} className="text-rose-400" />
                      <span>Target Loss Threshold Breached</span>
                    </h3>
                    <p className="text-[0.6875rem] text-[var(--t3)]">
                      Identifies what exact macro shocks or single-asset defaults would cause this loss.
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    {[-15, -20, -25, -30, -40, -50].map((val) => (
                      <button
                        key={val}
                        onClick={() => setReverseTargetPct(val)}
                        className={`px-2.5 py-1 text-xs font-mono rounded transition ${
                          reverseTargetPct === val
                            ? "bg-rose-500 text-white font-bold"
                            : "bg-[var(--bg-surface)] text-[var(--t3)] hover:text-[var(--t1)]"
                        }`}
                      >
                        {val}%
                      </button>
                    ))}
                  </div>
                </div>

                {/* Breach Vector Cards */}
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-1">
                  <div className="p-3 bg-[var(--bg-surface)] rounded border border-[var(--border)]">
                    <span className="text-[0.625rem] text-[var(--t3)] block uppercase">
                      Pure Equity Market Crash
                    </span>
                    <span className="font-mono text-base font-bold text-rose-400">
                      {fmtPct(stressData.reverse_stress.breach_vector.pure_market_drop_pct)}
                    </span>
                    <span className="text-[0.625rem] text-[var(--t3)] block mt-1">
                      Required broad market drop alone
                    </span>
                  </div>

                  <div className="p-3 bg-[var(--bg-surface)] rounded border border-[var(--border)]">
                    <span className="text-[0.625rem] text-[var(--t3)] block uppercase">
                      Pure Yield Shock Alone
                    </span>
                    <span className="font-mono text-base font-bold text-amber-400">
                      +{stressData.reverse_stress.breach_vector.pure_rate_hike_bps} bps
                    </span>
                    <span className="text-[0.625rem] text-[var(--t3)] block mt-1">
                      Required interest rate spike alone
                    </span>
                  </div>

                  <div className="p-3 bg-[var(--bg-surface)] rounded border border-[var(--border)]">
                    <span className="text-[0.625rem] text-[var(--t3)] block uppercase">
                      Joint Minimum-Norm Shock
                    </span>
                    <span className="font-mono text-base font-bold text-[var(--t1)]">
                      {fmtPct(stressData.reverse_stress.breach_vector.joint_shock.equity_market_drop_pct)} & +{stressData.reverse_stress.breach_vector.joint_shock.rate_hike_bps} bps
                    </span>
                    <span className="text-[0.625rem] text-[var(--t3)] block mt-1">
                      Minimum Euclidean norm vector
                    </span>
                  </div>
                </div>
              </div>

              {/* Single-Asset Failure Vulnerability Table */}
              <div className="card p-4 bg-[var(--bg-card)] border border-[var(--border)] space-y-3">
                <div className="flex items-center justify-between">
                  <div>
                    <h3 className="font-semibold text-xs text-[var(--t1)] uppercase tracking-wider">
                      Single-Asset Catastrophic Failure Ranking (-50% Shock)
                    </h3>
                    <p className="text-[0.6875rem] text-[var(--t3)]">
                      Simulates a catastrophic -50% shock on each single holding to pinpoint concentration vulnerabilities.
                    </p>
                  </div>
                  <span className="badge badge-rose text-[0.65rem] font-mono">
                    PRIMARY RISK: {stressData.reverse_stress.primary_failure_asset}
                  </span>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-left font-mono text-xs">
                    <thead>
                      <tr className="border-b border-[var(--border)] text-[var(--t3)] text-[0.6875rem]">
                        <th className="py-2">TICKER</th>
                        <th className="py-2 text-right">WEIGHT</th>
                        <th className="py-2 text-right">SHOCK</th>
                        <th className="py-2 text-right">PORTFOLIO IMPACT (%)</th>
                        <th className="py-2 text-right">PORTFOLIO LOSS (€)</th>
                        <th className="py-2 text-right">% OF TARGET BREACH</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border)]">
                      {stressData.reverse_stress.single_asset_vulnerability.map((row) => (
                        <tr key={row.ticker} className="hover:bg-[var(--bg-surface)] transition">
                          <td className="py-2 font-bold text-[var(--t1)]">{row.ticker}</td>
                          <td className="py-2 text-right text-[var(--t2)]">{row.weight_pct.toFixed(1)}%</td>
                          <td className="py-2 text-right text-rose-400 font-semibold">{row.asset_crash_shock_pct}%</td>
                          <td className="py-2 text-right text-rose-400 font-bold">{fmtPct(row.portfolio_impact_pct)}</td>
                          <td className="py-2 text-right text-rose-400 font-bold">
                            -{formatCurrency(Math.abs(row.portfolio_impact_eur))}
                          </td>
                          <td className="py-2 text-right">
                            <span className="text-[var(--t2)]">{row.loss_share_of_target_pct.toFixed(1)}%</span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
