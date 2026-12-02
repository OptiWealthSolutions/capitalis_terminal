"use client";

import { useEffect, useState, useMemo } from "react";
import {
  Activity, TrendingDown, ShieldAlert,
  Gauge, Target, Clock, RefreshCw, Compass,
} from "lucide-react";
import PlotlyChart from "@/components/charts/PlotlyChart";
import { post, errMsg } from "@/lib/api";
import { useTheme } from "@/lib/theme";
import { SkeletonChart } from "@/components/ui/LoadingSpinner";
import type { Data } from "plotly.js";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------
export interface OUParams {
  trend_annual_pct: number;
  theta?: number;
  half_life_days?: number;
  volatility_annual_pct: number;
  phi?: number;
  is_mean_reverting?: boolean;
  current_spread_pct?: number;
  mu_annual_pct?: number;
  sigma_annual_pct?: number;
  ito_drift_pct?: number;
  jump_intensity_lambda?: number;
  jump_mean_pct?: number;
  jump_volatility_pct?: number;
  v0_annual_pct?: number;
  v_bar_annual_pct?: number;
  kappa_speed?: number;
  vol_of_vol_xi?: number;
  correlation_rho?: number;
  garch_alpha?: number;
  garch_beta?: number;
  kurtosis_residuals?: number;
  mu_bull_pct?: number;
  sigma_bull_pct?: number;
  mu_bear_pct?: number;
  sigma_bear_pct?: number;
  prob_bull_regime?: number;
  prob_bear_regime?: number;
}

export interface OUKpis {
  initial_capital: number;
  expected_final_value: number;
  median_final_value: number;
  expected_return_pct: number;
  median_return_pct: number;
  var_95_eur: number;
  var_95_pct: number;
  cvar_95_eur: number;
  cvar_95_pct: number;
  prob_profit_pct: number;
  prob_loss_5_pct: number;
  prob_loss_10_pct: number;
  worst_sim_dd_pct: number;
  median_sim_dd_pct: number;
  worst_case_p05: number;
  conservative_p25: number;
  optimistic_p75: number;
  best_case_p95: number;
  equilibrium_final: number;
}

export interface OUTrajectory {
  days: number[];
  p05: number[];
  p25: number[];
  p50: number[];
  p75: number[];
  p95: number[];
  trend: number[];
  sample_paths: number[][];
}

export interface OUBin {
  bin_start: number;
  bin_end: number;
  bin_center: number;
  count: number;
  pct: number;
}

export type SimulationModelId = "gbm" | "merton_jump" | "heston" | "fhs" | "regime_switching" | "ou";

export interface OUResult {
  model: string;
  model_type?: SimulationModelId;
  horizon_days: number;
  n_simulations: number;
  ou_params: OUParams;
  kpis: OUKpis;
  trajectory: OUTrajectory;
  distribution: OUBin[];
}

interface PositionItem {
  ticker: string;
  shares: number;
  entry_price: number;
}

interface OrnsteinUhlenbeckSectionProps {
  portfolioId: string;
  portfolioName: string;
  positions: PositionItem[];
  totalInvested?: number;
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
function fmtEur(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return new Intl.NumberFormat("fr-FR", {
    style: "currency",
    currency: "EUR",
    maximumFractionDigits: 0,
  }).format(v);
}

function fmtPct(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${v >= 0 ? "+" : ""}${v.toFixed(digits)}%`;
}

const HORIZONS = [
  { label: "3 Mois (63j)", days: 63 },
  { label: "6 Mois (126j)", days: 126 },
  { label: "1 An (252j)", days: 252 },
  { label: "2 Ans (504j)", days: 504 },
];

export const SIMULATION_MODELS: {
  id: SimulationModelId;
  label: string;
  title: string;
  badge: string;
  badgeColor: string;
  badgeTextColor: string;
  badgeBorder: string;
  desc: string;
}[] = [
  {
    id: "gbm",
    label: "GBM",
    title: "Geometric Brownian Motion",
    badge: "Standard Actions",
    badgeColor: "rgba(16, 185, 129, 0.12)",
    badgeTextColor: "#34D399",
    badgeBorder: "rgba(16, 185, 129, 0.25)",
    desc: "Diffusion géométrique non stationnaire avec correction d'Itô. Modèle de référence pour les actions sans retour à la moyenne.",
  },
  {
    id: "merton_jump",
    label: "Merton Jump",
    title: "Merton Jump-Diffusion",
    badge: "Sauts & Queues Épaisses",
    badgeColor: "rgba(239, 68, 68, 0.12)",
    badgeTextColor: "#F87171",
    badgeBorder: "rgba(239, 68, 68, 0.25)",
    desc: "Diffusion continue combinée à des sauts de Poisson asymétriques pour intégrer les krachs soudains et le risque extrême.",
  },
  {
    id: "heston",
    label: "Heston SV",
    title: "Heston Stochastic Volatility",
    badge: "Vol Dynamique & Levier",
    badgeColor: "rgba(168, 85, 247, 0.12)",
    badgeTextColor: "#C084FC",
    badgeBorder: "rgba(168, 85, 247, 0.25)",
    desc: "Volatilité stochastique à retour vers la moyenne avec effet de levier (corrélation négative prix-volatilité).",
  },
  {
    id: "fhs",
    label: "FHS (GARCH)",
    title: "Filtered Historical Simulation",
    badge: "Bâle III / Résidus Réels",
    badgeColor: "rgba(245, 158, 11, 0.12)",
    badgeTextColor: "#FBBF24",
    badgeBorder: "rgba(245, 158, 11, 0.25)",
    desc: "Filtrage GARCH(1,1) des résidus empiriques réels sans hypothèse gaussienne. Standard réglementaire FRTB.",
  },
  {
    id: "regime_switching",
    label: "Markov HMM",
    title: "Markov Regime-Switching",
    badge: "Régimes Bull vs Bear",
    badgeColor: "rgba(236, 72, 153, 0.12)",
    badgeTextColor: "#F472B6",
    badgeBorder: "rgba(236, 72, 153, 0.25)",
    desc: "Chaîne de Markov à 2 régimes : Bull calme à faible vol vs Bear de crise à volatilité élevée.",
  },
  {
    id: "ou",
    label: "O-U (Spread)",
    title: "Ornstein-Uhlenbeck",
    badge: "Retour à la moyenne",
    badgeColor: "rgba(59, 130, 246, 0.12)",
    badgeTextColor: "#60A5FA",
    badgeBorder: "rgba(59, 130, 246, 0.25)",
    desc: "Processus stationnaire mean-reverting. Adapté aux spreads (pairs trading, FX, matières premières), pas aux actions pures.",
  },
];

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------
export default function OrnsteinUhlenbeckSection({
  portfolioId,
  portfolioName,
  positions,
  totalInvested,
}: OrnsteinUhlenbeckSectionProps) {
  const { theme } = useTheme();
  const isDark = theme === "dark";

  const [horizon, setHorizon] = useState<number>(252);
  const [modelType, setModelType] = useState<SimulationModelId>("gbm");
  const [data, setData] = useState<OUResult | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const posKey = useMemo(
    () => positions.map((p) => `${p.ticker}:${p.shares}:${p.entry_price}`).join("|"),
    [positions]
  );

  const fetchSimulation = async () => {
    if (!positions || positions.length === 0) {
      setData(null);
      setError(null);
      return;
    }

    setLoading(true);
    setError(null);

    try {
      const res = await post<OUResult>("/portfolio/ornstein-uhlenbeck", {
        portfolio_id: portfolioId,
        positions: positions.map((p) => ({
          ticker: p.ticker,
          shares: p.shares,
          entry_price: p.entry_price,
        })),
        capital: totalInvested && totalInvested > 0 ? totalInvested : undefined,
        horizon_days: horizon,
        n_simulations: 1000,
        model_type: modelType,
      });
      setData(res);
    } catch (err: any) {
      console.error("[Simulation] Error:", err);
      setError(errMsg(err?.response?.data?.detail) || "Échec de la simulation stochastique.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchSimulation();
  }, [portfolioId, posKey, horizon, modelType]);

  if (!positions || positions.length === 0) {
    return null;
  }

  const { ou_params, kpis, trajectory, distribution } = data ?? {};

  // ── Plotly: Diffusion Cone Traces ──
  const coneTraces: Partial<Data>[] = useMemo(() => {
    if (!trajectory || !ou_params) return [];

    const traces: any[] = [];

    // 1. 90% Confidence Interval (P05 -> P95)
    traces.push({
      type: "scatter",
      mode: "lines",
      x: trajectory.days,
      y: trajectory.p95,
      line: { width: 0 },
      hoverinfo: "skip",
      showlegend: false,
      name: "P95 (Haut 90%)",
    });

    traces.push({
      type: "scatter",
      mode: "lines",
      x: trajectory.days,
      y: trajectory.p05,
      fill: "tonexty",
      fillcolor: isDark ? "rgba(249, 115, 22, 0.08)" : "rgba(249, 115, 22, 0.10)",
      line: { width: 0 },
      hoverinfo: "skip",
      name: "Cône 90% (P05 - P95)",
      showlegend: true,
    });

    // 2. 50% Confidence Interval (P25 -> P75)
    traces.push({
      type: "scatter",
      mode: "lines",
      x: trajectory.days,
      y: trajectory.p75,
      line: { width: 0 },
      hoverinfo: "skip",
      showlegend: false,
      name: "P75 (Haut 50%)",
    });

    traces.push({
      type: "scatter",
      mode: "lines",
      x: trajectory.days,
      y: trajectory.p25,
      fill: "tonexty",
      fillcolor: isDark ? "rgba(249, 115, 22, 0.18)" : "rgba(249, 115, 22, 0.22)",
      line: { width: 0 },
      hoverinfo: "skip",
      name: "Cône 50% (P25 - P75)",
      showlegend: true,
    });

    // 3. Sample Brownian Paths
    if (trajectory.sample_paths) {
      trajectory.sample_paths.forEach((path, idx) => {
        traces.push({
          type: "scatter",
          mode: "lines",
          x: trajectory.days,
          y: path,
          line: {
            color: isDark ? "rgba(255, 255, 255, 0.16)" : "rgba(0, 0, 0, 0.14)",
            width: 1,
          },
          name: idx === 0 ? "Trajectoires Stochastiques (Échantillons)" : undefined,
          showlegend: idx === 0,
          hovertemplate: "Trajectoire: %{y:,.0f} €<extra></extra>",
        });
      });
    }

    // 4. Fundamental Drift Line (g)
    traces.push({
      type: "scatter",
      mode: "lines",
      x: trajectory.days,
      y: trajectory.trend,
      line: {
        color: isDark ? "rgba(255, 255, 255, 0.65)" : "rgba(0, 0, 0, 0.65)",
        width: 1.8,
        dash: "dash",
      },
      name: `Tendance CAGR (+${ou_params.trend_annual_pct}%)`,
      hovertemplate: "Tendance fondamentale: %{y:,.0f} €<extra></extra>",
    });

    // 5. Median Path (P50)
    traces.push({
      type: "scatter",
      mode: "lines",
      x: trajectory.days,
      y: trajectory.p50,
      line: {
        color: "#F97316",
        width: 2.8,
      },
      name: "Médiane O-U (P50)",
      hovertemplate: "Médiane O-U: %{y:,.0f} € (Jour %{x})<extra></extra>",
    });

    return traces as Partial<Data>[];
  }, [trajectory, ou_params, isDark]);

  // ── Plotly: Terminal Histogram Traces ──
  const histTraces: Partial<Data>[] = useMemo(() => {
    if (!distribution || !kpis) return [];

    const trace: any = {
      type: "bar",
      x: distribution.map((b) => b.bin_center),
      y: distribution.map((b) => b.pct),
      marker: {
        color: distribution.map((b) =>
          b.bin_center >= kpis.initial_capital
            ? "rgba(34, 197, 94, 0.8)"
            : "rgba(239, 68, 68, 0.8)"
        ),
        line: {
          color: distribution.map((b) =>
            b.bin_center >= kpis.initial_capital ? "#22c55e" : "#ef4444"
          ),
          width: 1,
        },
      },
      name: "Fréquence (%)",
      hovertemplate: "Valeur: %{x:,.0f} €<br>Probabilité: %{y:.1f}%<extra></extra>",
    };

    return [trace] as Partial<Data>[];
  }, [distribution, kpis]);

  return (
    <section
      style={{
        marginTop: 28,
        background: "var(--bg-card)",
        border: "1px solid var(--card-border)",
        borderRadius: "var(--r-xl)",
        padding: "24px",
      }}
    >
      {/* ── Section Header ── */}
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-start",
          flexWrap: "wrap",
          gap: 16,
          marginBottom: 20,
          borderBottom: "1px solid var(--card-border)",
          paddingBottom: 16,
        }}
      >
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 4 }}>
            <span
              style={{
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                width: 22,
                height: 22,
                borderRadius: "var(--r-sm)",
                background: "var(--orange-dim)",
                color: "var(--orange)",
              }}
            >
              <Activity size={14} />
            </span>
            <h2
              style={{
                fontFamily: "DM Sans, sans-serif",
                fontSize: "1.15rem",
                fontWeight: 700,
                color: "var(--t1)",
                letterSpacing: "-0.01em",
              }}
            >
              Simulation Stochastique & Cône de Diffusion (Monte Carlo)
            </h2>
            {(() => {
              const activeModel = SIMULATION_MODELS.find((m) => m.id === modelType);
              return (
                <span
                  style={{
                    fontSize: "0.65rem",
                    fontWeight: 600,
                    padding: "2px 8px",
                    borderRadius: "var(--r-sm)",
                    background: activeModel?.badgeColor ?? "rgba(59, 130, 246, 0.12)",
                    color: activeModel?.badgeTextColor ?? "#60A5FA",
                    border: `1px solid ${activeModel?.badgeBorder ?? "rgba(59, 130, 246, 0.25)"}`,
                  }}
                >
                  {activeModel?.badge ?? "SDE Diffusion"}
                </span>
              );
            })()}
          </div>
          <p style={{ fontSize: "0.8rem", color: "var(--t3)", maxWidth: 840, lineHeight: 1.4 }}>
            {SIMULATION_MODELS.find((m) => m.id === modelType)?.desc ?? "Simulation stochastique multi-trajectoires pour " + portfolioName + "."} (1 000 chemins simulés).
          </p>
        </div>

        {/* ── Controls (Model Selector, Horizon & Refresh) ── */}
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 10 }}>
          {/* Model Selector */}
          <div
            style={{
              display: "inline-flex",
              background: "var(--bg-inner)",
              border: "1px solid var(--card-border)",
              borderRadius: "var(--r-md)",
              padding: 2,
            }}
          >
            {SIMULATION_MODELS.map((m) => (
              <button
                key={m.id}
                onClick={() => setModelType(m.id)}
                style={{
                  padding: "5px 10px",
                  fontSize: "0.72rem",
                  fontWeight: modelType === m.id ? 700 : 500,
                  borderRadius: "var(--r-sm)",
                  background: modelType === m.id ? "var(--orange)" : "transparent",
                  color: modelType === m.id ? "#fff" : "var(--t3)",
                  border: "none",
                  cursor: "pointer",
                  transition: "all 0.15s ease",
                }}
                title={m.desc}
              >
                {m.label}
              </button>
            ))}
          </div>

          {/* Horizon Selector */}
          <div
            style={{
              display: "inline-flex",
              background: "var(--bg-inner)",
              border: "1px solid var(--card-border)",
              borderRadius: "var(--r-md)",
              padding: 2,
            }}
          >
            {HORIZONS.map((h) => (
              <button
                key={h.days}
                onClick={() => setHorizon(h.days)}
                style={{
                  padding: "5px 10px",
                  fontSize: "0.72rem",
                  fontWeight: horizon === h.days ? 700 : 500,
                  borderRadius: "var(--r-sm)",
                  background: horizon === h.days ? "var(--card-border)" : "transparent",
                  color: horizon === h.days ? "var(--t1)" : "var(--t3)",
                  border: "none",
                  cursor: "pointer",
                  transition: "all 0.15s ease",
                }}
              >
                {h.label}
              </button>
            ))}
          </div>

          <button
            onClick={fetchSimulation}
            disabled={loading}
            className="btn-secondary"
            style={{ padding: "6px 12px", fontSize: "0.75rem" }}
            title="Recalculer les trajectoires stochastiques"
          >
            <RefreshCw size={12} className={loading ? "animate-spin" : ""} />
            {loading ? "Calcul..." : "Simuler"}
          </button>
        </div>
      </div>

      {error && (
        <div
          style={{
            padding: "12px 16px",
            background: "rgba(239, 68, 68, 0.1)",
            border: "1px solid rgba(239, 68, 68, 0.3)",
            borderRadius: "var(--r-md)",
            color: "var(--red)",
            fontSize: "0.8rem",
            marginBottom: 20,
          }}
        >
          {error}
        </div>
      )}

      {loading && !data && (
        <div style={{ padding: "30px 0" }}>
          <SkeletonChart height={360} />
        </div>
      )}

      {data && ou_params && kpis && trajectory && (
        <>
          {/* ── Model Parameters Badges ── */}
          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              alignItems: "center",
              gap: 8,
              marginBottom: 16,
            }}
          >
            <span
              style={{
                fontSize: "0.68rem",
                color: "var(--t3)",
                fontWeight: 600,
                textTransform: "uppercase",
                letterSpacing: "0.05em",
              }}
            >
              Paramètres ({SIMULATION_MODELS.find((m) => m.id === modelType)?.title}) :
            </span>

            {modelType === "ou" ? (
              <>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Vitesse &theta; : <strong style={{ color: "var(--t1)" }}>{ou_params.theta ?? "—"}</strong> / an
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Demi-Vie &tau;½ : <strong style={{ color: "var(--t1)" }}>{ou_params.half_life_days ?? "—"} j</strong>
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Volatilité &sigma; :{" "}
                  <strong style={{ color: "var(--t1)" }}>{ou_params.volatility_annual_pct}%</strong>
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Tendance g :{" "}
                  <strong style={{ color: "var(--green)" }}>+{ou_params.trend_annual_pct}%</strong> / an
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Écart actuel s(0) :{" "}
                  <strong
                    style={{
                      color: (ou_params.current_spread_pct ?? 0) >= 0 ? "var(--green)" : "var(--red)",
                    }}
                  >
                    {fmtPct(ou_params.current_spread_pct)}
                  </strong>
                </div>
              </>
            ) : modelType === "merton_jump" ? (
              <>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Drift &mu; : <strong style={{ color: "var(--green)" }}>+{ou_params.mu_annual_pct ?? ou_params.trend_annual_pct}%</strong> / an
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Volatilité Diffusion &sigma; :{" "}
                  <strong style={{ color: "var(--t1)" }}>{ou_params.volatility_annual_pct}%</strong>
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Fréquence Sauts &lambda; : <strong style={{ color: "var(--orange)" }}>{ou_params.jump_intensity_lambda ?? 3.0}</strong> sauts / an
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Impact Moyen Saut &mu;<sub>J</sub> : <strong style={{ color: "var(--red)" }}>{ou_params.jump_mean_pct ?? -3.5}%</strong>
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Dispersion Sauts &sigma;<sub>J</sub> : <strong style={{ color: "var(--t1)" }}>{ou_params.jump_volatility_pct ?? 6.0}%</strong>
                </div>
              </>
            ) : modelType === "heston" ? (
              <>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Drift &mu; : <strong style={{ color: "var(--green)" }}>+{ou_params.mu_annual_pct ?? ou_params.trend_annual_pct}%</strong> / an
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Vol Initiale &sigma;<sub>0</sub> : <strong style={{ color: "var(--t1)" }}>{ou_params.v0_annual_pct ?? ou_params.volatility_annual_pct}%</strong>
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Vol Cible &radic;<span style={{ textDecoration: "overline" }}>v</span> : <strong style={{ color: "var(--t1)" }}>{ou_params.v_bar_annual_pct ?? ou_params.volatility_annual_pct}%</strong>
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Rappel Vol &kappa; : <strong style={{ color: "var(--blue)" }}>{ou_params.kappa_speed ?? 3.0}</strong> / an
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Vol of Vol &xi; : <strong style={{ color: "var(--orange)" }}>{ou_params.vol_of_vol_xi ?? 0.30}</strong>
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Corrélation Levier &rho; : <strong style={{ color: "var(--red)" }}>{ou_params.correlation_rho ?? -0.65}</strong>
                </div>
              </>
            ) : modelType === "fhs" ? (
              <>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Drift &mu; : <strong style={{ color: "var(--green)" }}>+{ou_params.mu_annual_pct ?? ou_params.trend_annual_pct}%</strong> / an
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Volatilité &sigma; : <strong style={{ color: "var(--t1)" }}>{ou_params.volatility_annual_pct}%</strong>
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  GARCH &alpha; (Choc) : <strong style={{ color: "var(--blue)" }}>{ou_params.garch_alpha ?? 0.08}</strong>
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  GARCH &beta; (Persist.) : <strong style={{ color: "var(--purple)" }}>{ou_params.garch_beta ?? 0.88}</strong>
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Kurtosis Résidus : <strong style={{ color: (ou_params.kurtosis_residuals ?? 3) > 3.5 ? "var(--orange)" : "var(--t1)" }}>{ou_params.kurtosis_residuals ?? 3.0}</strong>
                </div>
              </>
            ) : modelType === "regime_switching" ? (
              <>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Bull &mu;<sub>0</sub> : <strong style={{ color: "var(--green)" }}>+{ou_params.mu_bull_pct ?? 14.0}%</strong> (Vol: {ou_params.sigma_bull_pct ?? 12.0}%)
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Bear &mu;<sub>1</sub> : <strong style={{ color: "var(--red)" }}>{ou_params.mu_bear_pct ?? -16.0}%</strong> (Vol: {ou_params.sigma_bear_pct ?? 30.0}%)
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Temps en Bull : <strong style={{ color: "var(--green)" }}>{ou_params.prob_bull_regime ?? 75}%</strong>
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Temps en Bear : <strong style={{ color: "var(--red)" }}>{ou_params.prob_bear_regime ?? 25}%</strong>
                </div>
              </>
            ) : (
              <>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Drift Attendu &mu; : <strong style={{ color: "var(--green)" }}>+{ou_params.mu_annual_pct ?? ou_params.trend_annual_pct}%</strong> / an
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Dérive d&apos;Itô (&mu; - &frac12;&sigma;&sup2;) : <strong style={{ color: "var(--t1)" }}>+{ou_params.ito_drift_pct ?? ou_params.trend_annual_pct}%</strong> / an
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Volatilité &sigma; :{" "}
                  <strong style={{ color: "var(--t1)" }}>{ou_params.volatility_annual_pct}%</strong> / an
                </div>
                <div
                  style={{
                    padding: "3px 8px",
                    borderRadius: "var(--r-sm)",
                    background: "var(--bg-inner)",
                    border: "1px solid var(--card-border)",
                    fontSize: "0.7rem",
                    color: "var(--t2)",
                  }}
                >
                  Processus : <strong style={{ color: "var(--blue)" }}>Diffusion Non Stationnaire (Actions)</strong>
                </div>
              </>
            )}
          </div>

          {/* ── 6 KPI Tiles ── */}
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))",
              gap: 12,
              marginBottom: 20,
            }}
          >
            {/* Tile 1: Vitesse de retour */}
            <div
              style={{
                background: "var(--bg-inner)",
                border: "1px solid var(--card-border)",
                borderRadius: "var(--r-lg)",
                padding: "14px 16px",
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  color: "var(--t3)",
                  fontSize: "0.62rem",
                  fontWeight: 600,
                  letterSpacing: "0.06em",
                  textTransform: "uppercase",
                  marginBottom: 8,
                }}
              >
                <span>Demi-Vie &tau;½</span>
                <Clock size={13} style={{ color: "var(--orange)" }} />
              </div>
              <div
                style={{
                  fontFamily: "DM Sans, sans-serif",
                  fontSize: "1.3rem",
                  fontWeight: 700,
                  color: "var(--t1)",
                }}
              >
                {ou_params.half_life_days} jours
              </div>
              <div style={{ fontSize: "0.7rem", color: "var(--t3)", marginTop: 4 }}>
                &theta; = {ou_params.theta} (vitesse de réversion)
              </div>
            </div>

            {/* Tile 2: Rendement attendu */}
            <div
              style={{
                background: "var(--bg-inner)",
                border: "1px solid var(--card-border)",
                borderRadius: "var(--r-lg)",
                padding: "14px 16px",
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  color: "var(--t3)",
                  fontSize: "0.62rem",
                  fontWeight: 600,
                  letterSpacing: "0.06em",
                  textTransform: "uppercase",
                  marginBottom: 8,
                }}
              >
                <span>Rendement Espéré P50</span>
                <Target size={13} style={{ color: "var(--green)" }} />
              </div>
              <div
                style={{
                  fontFamily: "DM Sans, sans-serif",
                  fontSize: "1.3rem",
                  fontWeight: 700,
                  color: kpis.median_return_pct >= 0 ? "var(--green)" : "var(--red)",
                }}
              >
                {fmtPct(kpis.median_return_pct)}
              </div>
              <div style={{ fontSize: "0.7rem", color: "var(--t3)", marginTop: 4 }}>
                Valeur médiane : {fmtEur(kpis.median_final_value)}
              </div>
            </div>

            {/* Tile 3: Probabilité de Profit */}
            <div
              style={{
                background: "var(--bg-inner)",
                border: "1px solid var(--card-border)",
                borderRadius: "var(--r-lg)",
                padding: "14px 16px",
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  color: "var(--t3)",
                  fontSize: "0.62rem",
                  fontWeight: 600,
                  letterSpacing: "0.06em",
                  textTransform: "uppercase",
                  marginBottom: 8,
                }}
              >
                <span>Probabilité de Gain</span>
                <Gauge size={13} style={{ color: "var(--green)" }} />
              </div>
              <div
                style={{
                  fontFamily: "DM Sans, sans-serif",
                  fontSize: "1.3rem",
                  fontWeight: 700,
                  color: kpis.prob_profit_pct >= 70 ? "var(--green)" : "var(--t1)",
                }}
              >
                {kpis.prob_profit_pct.toFixed(1)}%
              </div>
              <div style={{ fontSize: "0.7rem", color: "var(--t3)", marginTop: 4 }}>
                P(Perte &gt; 5%) : {kpis.prob_loss_5_pct.toFixed(1)}%
              </div>
            </div>

            {/* Tile 4: VaR 95% */}
            <div
              style={{
                background: "var(--bg-inner)",
                border: "1px solid var(--card-border)",
                borderRadius: "var(--r-lg)",
                padding: "14px 16px",
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  color: "var(--t3)",
                  fontSize: "0.62rem",
                  fontWeight: 600,
                  letterSpacing: "0.06em",
                  textTransform: "uppercase",
                  marginBottom: 8,
                }}
              >
                <span>VaR 95% ({horizon}j)</span>
                <ShieldAlert size={13} style={{ color: "var(--orange)" }} />
              </div>
              <div
                style={{
                  fontFamily: "DM Sans, sans-serif",
                  fontSize: "1.3rem",
                  fontWeight: 700,
                  color: kpis.var_95_pct > 0 ? "var(--red)" : "var(--t1)",
                }}
              >
                {kpis.var_95_pct > 0 ? `-${kpis.var_95_pct.toFixed(2)}%` : "0.00%"}
              </div>
              <div style={{ fontSize: "0.7rem", color: "var(--t3)", marginTop: 4 }}>
                {kpis.var_95_eur > 0 ? `Perte max: ${fmtEur(kpis.var_95_eur)}` : "Seuil neutre"}
              </div>
            </div>

            {/* Tile 5: CVaR 95% */}
            <div
              style={{
                background: "var(--bg-inner)",
                border: "1px solid var(--card-border)",
                borderRadius: "var(--r-lg)",
                padding: "14px 16px",
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  color: "var(--t3)",
                  fontSize: "0.62rem",
                  fontWeight: 600,
                  letterSpacing: "0.06em",
                  textTransform: "uppercase",
                  marginBottom: 8,
                }}
              >
                <span>CVaR 95% (Queue)</span>
                <ShieldAlert size={13} style={{ color: "var(--red)" }} />
              </div>
              <div
                style={{
                  fontFamily: "DM Sans, sans-serif",
                  fontSize: "1.3rem",
                  fontWeight: 700,
                  color: kpis.cvar_95_pct > 0 ? "var(--red)" : "var(--t1)",
                }}
              >
                {kpis.cvar_95_pct > 0 ? `-${kpis.cvar_95_pct.toFixed(2)}%` : "0.00%"}
              </div>
              <div style={{ fontSize: "0.7rem", color: "var(--t3)", marginTop: 4 }}>
                {kpis.cvar_95_eur > 0 ? `Expected Loss: ${fmtEur(kpis.cvar_95_eur)}` : "Aucune perte queue"}
              </div>
            </div>

            {/* Tile 6: Max Drawdown */}
            <div
              style={{
                background: "var(--bg-inner)",
                border: "1px solid var(--card-border)",
                borderRadius: "var(--r-lg)",
                padding: "14px 16px",
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  color: "var(--t3)",
                  fontSize: "0.62rem",
                  fontWeight: 600,
                  letterSpacing: "0.06em",
                  textTransform: "uppercase",
                  marginBottom: 8,
                }}
              >
                <span>Drawdown Simulé</span>
                <TrendingDown size={13} style={{ color: "var(--red)" }} />
              </div>
              <div
                style={{
                  fontFamily: "DM Sans, sans-serif",
                  fontSize: "1.3rem",
                  fontWeight: 700,
                  color: "var(--t1)",
                }}
              >
                -{kpis.median_sim_dd_pct.toFixed(2)}%
              </div>
              <div style={{ fontSize: "0.7rem", color: "var(--t3)", marginTop: 4 }}>
                Pire scénario: -{kpis.worst_sim_dd_pct.toFixed(2)}%
              </div>
            </div>
          </div>

          {/* ── Charts Section ── */}
          <div style={{ display: "grid", gridTemplateColumns: "1fr", gap: 20, marginBottom: 20 }}>
            {/* Chart 1: Main O-U Diffusion Cone */}
            <div
              style={{
                background: "var(--bg-inner)",
                border: "1px solid var(--card-border)",
                borderRadius: "var(--r-xl)",
                padding: "18px 20px",
              }}
            >
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  marginBottom: 12,
                }}
              >
                <div>
                  <h3
                    style={{
                      fontFamily: "DM Sans, sans-serif",
                      fontSize: "0.95rem",
                      fontWeight: 700,
                      color: "var(--t1)",
                    }}
                  >
                    Cône de Diffusion Stochastique & Intervalle de Confiance (90% & 50%)
                  </h3>
                  <p style={{ fontSize: "0.72rem", color: "var(--t3)", marginTop: 2 }}>
                    Trajectoire médiane, attracteur fondamental et dispersion stochastique sur {horizon} jours de trading.
                  </p>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: "0.68rem", color: "var(--t3)" }}>
                  <span style={{ display: "inline-block", width: 10, height: 10, borderRadius: 2, background: "var(--orange)" }}></span>
                  Médiane P50
                  <span style={{ display: "inline-block", width: 10, height: 2, background: "rgba(255,255,255,0.6)", marginLeft: 6 }}></span>
                  Tendance fondamentale
                </div>
              </div>

              <PlotlyChart
                card={false}
                data={coneTraces}
                height={380}
                layout={{
                  showlegend: true,
                  legend: {
                    orientation: "h",
                    yanchor: "bottom",
                    y: 1.02,
                    xanchor: "right",
                    x: 1,
                  },
                  margin: { l: 60, r: 24, t: 30, b: 40 },
                  xaxis: {
                    title: { text: "Jours de trading futurs (t)", font: { size: 10 } },
                    gridcolor: isDark ? "rgba(255,255,255,0.05)" : "rgba(0,0,0,0.05)",
                  },
                  yaxis: {
                    title: { text: "Valorisation estimée (€)", font: { size: 10 } },
                    gridcolor: isDark ? "rgba(255,255,255,0.05)" : "rgba(0,0,0,0.05)",
                    ticksuffix: " €",
                  },
                }}
              />
            </div>

            {/* Chart 2: Terminal Distribution Histogram */}
            <div
              style={{
                background: "var(--bg-inner)",
                border: "1px solid var(--card-border)",
                borderRadius: "var(--r-xl)",
                padding: "18px 20px",
              }}
            >
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  marginBottom: 12,
                }}
              >
                <div>
                  <h3
                    style={{
                      fontFamily: "DM Sans, sans-serif",
                      fontSize: "0.95rem",
                      fontWeight: 700,
                      color: "var(--t1)",
                    }}
                  >
                    Distribution de Densité Terminale à Horizon ({horizon} jours)
                  </h3>
                  <p style={{ fontSize: "0.72rem", color: "var(--t3)", marginTop: 2 }}>
                    Probabilité empirique des valeurs finales du portefeuille (Vert: Gain &ge; {fmtEur(kpis.initial_capital)} | Rouge: Perte)
                  </p>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: 12, fontSize: "0.72rem" }}>
                  <span style={{ color: "var(--green)", fontWeight: 600 }}>
                    Gain: {kpis.prob_profit_pct.toFixed(1)}%
                  </span>
                  <span style={{ color: "var(--red)", fontWeight: 600 }}>
                    Perte: {(100 - kpis.prob_profit_pct).toFixed(1)}%
                  </span>
                </div>
              </div>

              <PlotlyChart
                card={false}
                data={histTraces}
                height={260}
                layout={{
                  showlegend: false,
                  margin: { l: 50, r: 24, t: 20, b: 40 },
                  xaxis: {
                    title: { text: "Valeur finale du portefeuille (€)", font: { size: 10 } },
                    gridcolor: isDark ? "rgba(255,255,255,0.05)" : "rgba(0,0,0,0.05)",
                    ticksuffix: " €",
                  },
                  yaxis: {
                    title: { text: "Probabilité (%)", font: { size: 10 } },
                    gridcolor: isDark ? "rgba(255,255,255,0.05)" : "rgba(0,0,0,0.05)",
                    ticksuffix: "%",
                  },
                  shapes: [
                    {
                      type: "line",
                      x0: kpis.initial_capital,
                      x1: kpis.initial_capital,
                      y0: 0,
                      y1: 1,
                      yref: "paper",
                      line: {
                        color: "#EAB308",
                        width: 1.5,
                        dash: "dash",
                      },
                    },
                  ],
                  annotations: [
                    {
                      x: kpis.initial_capital,
                      y: 1,
                      yref: "paper",
                      text: `Capital initial: ${fmtEur(kpis.initial_capital)}`,
                      showarrow: false,
                      font: { size: 9, color: "#EAB308" },
                      xanchor: "left",
                      xshift: 6,
                    },
                  ],
                }}
              />
            </div>
          </div>

          {/* ── Methodological Note (Institutional Quant) ── */}
          <div
            style={{
              background: "rgba(255, 255, 255, 0.02)",
              border: "1px solid var(--card-border)",
              borderRadius: "var(--r-lg)",
              padding: "12px 16px",
              display: "flex",
              alignItems: "flex-start",
              gap: 12,
            }}
          >
            <Compass size={16} style={{ color: "var(--orange)", marginTop: 2, flexShrink: 0 }} />
            <div style={{ fontSize: "0.72rem", color: "var(--t3)", lineHeight: 1.45 }}>
              <strong style={{ color: "var(--t1)" }}>Formulation Mathématique d&apos;Ornstein-Uhlenbeck (O-U) : </strong>
              Contrairement au Mouvement Brownien Géométrique standard (Black-Scholes), le processus O-U modélise les écarts
              du portefeuille comme un processus de diffusion régressif vers la moyenne :
              <code style={{ background: "var(--bg-inner)", padding: "1px 4px", borderRadius: 3, margin: "0 4px", color: "var(--orange)" }}>
                ds(t) = -&theta; s(t) dt + &sigma; dW(t)
              </code>
              où la valorisation suit <code style={{ background: "var(--bg-inner)", padding: "1px 4px", borderRadius: 3, margin: "0 4px", color: "var(--orange)" }}>
                ln(V_t) = ln(V_0) + g&middot;t + s(t)
              </code>.
              Cette approche capture la dynamique fondamentale institutionnelle : les valorisations d&apos;actifs solides
              subissent des chocs stochastiques à court terme mais convergent vers leur trajectoire de bénéfices et de dividende
              fondamentale avec une demi-vie observée de <strong>{ou_params.half_life_days} jours</strong>.
            </div>
          </div>
        </>
      )}
    </section>
  );
}
