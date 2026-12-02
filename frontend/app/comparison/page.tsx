"use client";

import React, { useState, useEffect, useMemo } from "react";
import { post } from "@/lib/api";
import PlotlyChart from "@/components/charts/PlotlyChart";
import {
  Scale,
  TrendingUp,
  SlidersHorizontal,
  Download,
  RefreshCw,
  Award,
  CheckSquare,
  Square,
  ArrowUpDown,
  ArrowUp,
  ArrowDown,
  Info,
  Sparkles,
  Columns3,
  ChevronDown,
  Check,
  Shield,
  Target,
  Flame,
  Zap,
  X,
  Filter,
} from "lucide-react";
import toast from "react-hot-toast";

interface PortfolioMetrics {
  cagr_pct: number;
  volatility_pct: number;
  sharpe_ratio: number;
  sortino_ratio: number;
  max_drawdown_pct: number;
  calmar_ratio: number;
  beta: number;
  var_95_pct: number;
  var_95_eur: number;
  cvar_95_pct: number;
  cvar_95_eur: number;
}

interface PortfolioSimulations {
  mc_expected_value: number;
  mc_p5: number;
  mc_p50: number;
  mc_p95: number;
  ou_half_life_days: number;
  ou_theta: number;
  ou_drift_g: number;
}

interface EquityPoint {
  date: string;
  value: number;
}

interface ComparedPortfolio {
  id: string;
  name: string;
  method: string;
  asset_count: number;
  capital: number;
  cash_reserve_eur: number;
  invested_capital_eur: number;
  metrics: PortfolioMetrics;
  simulations: PortfolioSimulations;
  equity_curve: EquityPoint[];
}

interface AvailablePortfolio {
  id: string;
  name: string;
}

interface ComparisonResponse {
  portfolios: ComparedPortfolio[];
  available_portfolios: AvailablePortfolio[];
  n_trading_days: number;
  benchmark: string;
}

type SortField =
  | "name"
  | "asset_count"
  | "cagr"
  | "volatility"
  | "sharpe"
  | "sortino"
  | "max_dd"
  | "calmar"
  | "beta"
  | "var_95"
  | "mc_p50"
  | "mc_p5"
  | "ou_half_life";

interface ColumnDef {
  key: SortField;
  label: string;
  category: "core" | "risk" | "sim";
  categoryLabel: string;
  align: "left" | "center" | "right";
  desc?: string;
}

const COMPARISON_COLUMNS: ColumnDef[] = [
  { key: "asset_count", label: "Lignes", category: "core", categoryLabel: "Indicateurs Clés", align: "center", desc: "Nombre de titres actifs" },
  { key: "cagr", label: "CAGR (%)", category: "core", categoryLabel: "Indicateurs Clés", align: "right", desc: "Taux de croissance composé annualisé" },
  { key: "volatility", label: "Volatilité (%)", category: "core", categoryLabel: "Indicateurs Clés", align: "right", desc: "Volatilité historique annualisée (252j)" },
  { key: "sharpe", label: "Sharpe (Rf=3.5%)", category: "core", categoryLabel: "Indicateurs Clés", align: "right", desc: "Performance excédentaire par unité de volatilité" },
  { key: "sortino", label: "Sortino", category: "core", categoryLabel: "Indicateurs Clés", align: "right", desc: "Ratio pénalisant uniquement la volatilité baissière" },
  { key: "max_dd", label: "Max DD (%)", category: "risk", categoryLabel: "Risque & Queues", align: "right", desc: "Perte maximale historique sommet-à-creux" },
  { key: "calmar", label: "Calmar", category: "risk", categoryLabel: "Risque & Queues", align: "right", desc: "Ratio de résilience CAGR / |Max Drawdown|" },
  { key: "beta", label: "Bêta (SPY)", category: "risk", categoryLabel: "Risque & Queues", align: "right", desc: "Sensibilité systématique au S&P 500" },
  { key: "var_95", label: "VaR 95% (1A)", category: "risk", categoryLabel: "Risque & Queues", align: "right", desc: "Value-at-Risk paramétrique à 95% d'horizon 1 an" },
  { key: "mc_p50", label: "MC Médiane 1A", category: "sim", categoryLabel: "Simulations", align: "right", desc: "Médiane stochastique Monte Carlo (500 simulations)" },
  { key: "mc_p5", label: "MC Pire Cas (P5)", category: "sim", categoryLabel: "Simulations", align: "right", desc: "Pire cas 5e percentile Monte Carlo" },
  { key: "ou_half_life", label: "O-U Half-Life", category: "sim", categoryLabel: "Simulations", align: "right", desc: "Demi-vie de retour à la moyenne Ornstein-Uhlenbeck (j)" },
];

const ALL_COLUMN_KEYS: SortField[] = COMPARISON_COLUMNS.map((c) => c.key);

// Institutional Capitalis Palette: Cobalt, Emerald, Sky, Purple, Amber, Teal, Pink
const INSTITUTIONAL_PALETTE = [
  "#004AC6", // Cobalt Primary
  "#16A34A", // Emerald
  "#0284C7", // Sky
  "#8B5CF6", // Purple
  "#D97706", // Amber
  "#0D9488", // Teal
  "#DC2626", // Crimson
  "#EC4899", // Rose
];

function fmtEur(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return new Intl.NumberFormat("fr-FR", { style: "currency", currency: "EUR", maximumFractionDigits: 0 }).format(v);
}

function fmtPct(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${v >= 0 ? "+" : ""}${v.toFixed(digits)}%`;
}

const IDEAL_TIER_CODES = [
  "PF_TIER_1_ULTRA_DEFENSIVE",
  "PF_TIER_2_CONSERVATIVE_CORE",
  "PF_TIER_3_BALANCED_OPTIMAL",
  "PF_TIER_4_ASYMMETRIC_SORTINO",
  "PF_TIER_5_AGGRESSIVE_COMPOUNDER",
];

const RISK_TIER_SHORTCUTS = [
  { id: "all", label: "Tous", desc: "Tous les portefeuilles existants" },
  { id: "ideal_5", label: "Top 5 Paliers Idéaux", desc: "Sélectionner les 5 champions calibrés par palier de risque" },
  { id: "PF_TIER_1_ULTRA_DEFENSIVE", label: "T1 : Ultra-Défensif", desc: "Vol 11.7% · CAGR 12.4% · DD -21.1%" },
  { id: "PF_TIER_2_CONSERVATIVE_CORE", label: "T2 : Conservateur", desc: "Vol 12.1% · CAGR 13.2% · Sharpe 0.79" },
  { id: "PF_TIER_3_BALANCED_OPTIMAL", label: "T3 : Modéré Équilibré", desc: "Vol 12.7% · CAGR 14.6% · Corridor 10-15%" },
  { id: "PF_TIER_4_ASYMMETRIC_SORTINO", label: "T4 : Dynamique", desc: "Vol 15.4% · CAGR 20.7% · Sortino 1.05" },
  { id: "PF_TIER_5_AGGRESSIVE_COMPOUNDER", label: "T5 : Agressif", desc: "Vol 15.9% · CAGR 21.1% · Sharpe 1.11" },
];

export default function ComparisonPage() {
  const [loading, setLoading] = useState<boolean>(true);
  const [data, setData] = useState<ComparisonResponse | null>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [activeTab, setActiveTab] = useState<"curves" | "scatter" | "mc">("curves");

  // Risk tier filter & Opportunity modal state
  const [activeTierFilter, setActiveTierFilter] = useState<string>("all");
  const [showOpportunityModal, setShowOpportunityModal] = useState<boolean>(false);
  const [gridLoading, setGridLoading] = useState<boolean>(false);
  const [applyingTiers, setApplyingTiers] = useState<boolean>(false);
  const [gridData, setGridData] = useState<any | null>(null);
  const [gridPresetFilter, setGridPresetFilter] = useState<string>("all");
  const [gridAlgoFilter, setGridAlgoFilter] = useState<string>("all");
  const [gridCompliantOnly, setGridCompliantOnly] = useState<boolean>(false);

  // Sorting state
  const [sortField, setSortField] = useState<SortField>("sharpe");
  const [sortAsc, setSortAsc] = useState<boolean>(false);

  // Column visibility state with localStorage persistence
  const [visibleColumns, setVisibleColumns] = useState<SortField[]>(() => {
    if (typeof window !== "undefined") {
      try {
        const saved = localStorage.getItem("capitalis_comparison_columns_v2");
        if (saved) {
          const parsed = JSON.parse(saved);
          if (Array.isArray(parsed) && parsed.length > 0) return parsed;
        }
      } catch {}
    }
    return ALL_COLUMN_KEYS;
  });

  const [showColumnPicker, setShowColumnPicker] = useState<boolean>(false);
  const columnPickerRef = React.useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (columnPickerRef.current && !columnPickerRef.current.contains(e.target as Node)) {
        setShowColumnPicker(false);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  const handleToggleColumn = (colKey: SortField) => {
    let next: SortField[];
    if (visibleColumns.includes(colKey)) {
      if (visibleColumns.length <= 1) {
        toast("Au moins une colonne doit rester affichée.", { icon: "⚠️" });
        return;
      }
      next = visibleColumns.filter((k) => k !== colKey);
    } else {
      next = [...visibleColumns, colKey];
    }
    setVisibleColumns(next);
    try {
      localStorage.setItem("capitalis_comparison_columns_v2", JSON.stringify(next));
    } catch {}
  };

  const handleApplyPreset = (keys: SortField[]) => {
    setVisibleColumns(keys);
    try {
      localStorage.setItem("capitalis_comparison_columns_v2", JSON.stringify(keys));
    } catch {}
  };

  const isColVisible = (key: SortField): boolean => visibleColumns.includes(key);

  // Initial fetch
  const fetchComparison = async (filterIds?: string[]) => {
    setLoading(true);
    try {
      const res = await post<ComparisonResponse>("/portfolio/comparison", {
        portfolio_ids: filterIds && filterIds.length > 0 ? filterIds : null,
        benchmark: "SPY",
        horizon_days: 252,
        n_simulations: 500,
      });
      setData(res);

      if (selectedIds.length === 0 && res.portfolios?.length > 0) {
        setSelectedIds(res.portfolios.map((p) => p.name));
      }
    } catch (err: any) {
      toast.error(err?.message || "Erreur lors de la comparaison des portefeuilles.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchComparison();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleTogglePortfolio = (name: string) => {
    let next: string[];
    if (selectedIds.includes(name)) {
      if (selectedIds.length <= 1) {
        toast("Au moins un portefeuille doit rester sélectionné.", { icon: "⚠️" });
        return;
      }
      next = selectedIds.filter((id) => id !== name);
    } else {
      next = [...selectedIds, name];
    }
    setSelectedIds(next);
    fetchComparison(next);
  };

  const handleSelectAll = () => {
    if (!data?.available_portfolios) return;
    const allNames = data.available_portfolios.map((p) => p.name);
    setSelectedIds(allNames);
    fetchComparison(allNames);
  };

  const handleDeselectAll = () => {
    if (!data?.available_portfolios || data.available_portfolios.length === 0) return;
    const one = [data.available_portfolios[0].name];
    setSelectedIds(one);
    fetchComparison(one);
  };

  const handleSelectTierShortcut = (tierId: string) => {
    setActiveTierFilter(tierId);
    if (!data?.available_portfolios) return;

    if (tierId === "all") {
      const allNames = data.available_portfolios.map((p) => p.name);
      setSelectedIds(allNames);
      fetchComparison(allNames);
    } else if (tierId === "ideal_5") {
      const idealAvailable = data.available_portfolios
        .map((p) => p.name)
        .filter((n) => IDEAL_TIER_CODES.includes(n));
      if (idealAvailable.length > 0) {
        setSelectedIds(idealAvailable);
        fetchComparison(idealAvailable);
      } else {
        toast("Les 5 portefeuilles calibrés ne sont pas encore générés. Cliquez sur 'Moteur d'Optimisation'.", { icon: "ℹ️" });
      }
    } else {
      const match = data.available_portfolios.find((p) => p.name === tierId);
      if (match) {
        setSelectedIds([match.name]);
        fetchComparison([match.name]);
      } else {
        toast(`Le portefeuille ${tierId} n'est pas encore enregistré. Ouvrez le Moteur d'Optimisation pour l'appliquer.`, { icon: "ℹ️" });
      }
    }
  };

  const fetchOpportunityGrid = async (force = false) => {
    setGridLoading(true);
    try {
      const res = await post<any>("/portfolio/opportunity-grid", {
        capital: 100000,
        force_refresh: force,
      });
      setGridData(res);
    } catch (err: any) {
      toast.error(err?.message || "Erreur lors de l'exécution de la grille d'optimisation.");
    } finally {
      setGridLoading(false);
    }
  };

  const handleOpenOpportunityModal = () => {
    setShowOpportunityModal(true);
    if (!gridData) {
      fetchOpportunityGrid();
    }
  };

  const handleApplyIdealPortfolios = async (selectedCodes?: string[]) => {
    setApplyingTiers(true);
    try {
      const res = await post<any>("/portfolio/apply-ideal-portfolios", {
        capital: 100000,
        selected_tier_codes: selectedCodes || null,
      });
      toast.success(`${res.applied_count} portefeuilles idéaux synchronisés avec succès.`);
      await fetchComparison();
      if (res.portfolios && res.portfolios.length > 0) {
        setSelectedIds(res.portfolios);
        setActiveTierFilter("ideal_5");
      }
      setShowOpportunityModal(false);
    } catch (err: any) {
      toast.error(err?.message || "Erreur lors de l'application des portefeuilles idéaux.");
    } finally {
      setApplyingTiers(false);
    }
  };

  // Filter and sort portfolios
  const displayedPortfolios = useMemo(() => {
    if (!data?.portfolios) return [];
    const list = [...data.portfolios];

    list.sort((a, b) => {
      let vA = 0;
      let vB = 0;
      switch (sortField) {
        case "name":
          return sortAsc ? a.name.localeCompare(b.name) : b.name.localeCompare(a.name);
        case "asset_count":
          vA = a.asset_count;
          vB = b.asset_count;
          break;
        case "cagr":
          vA = a.metrics.cagr_pct;
          vB = b.metrics.cagr_pct;
          break;
        case "volatility":
          vA = a.metrics.volatility_pct;
          vB = b.metrics.volatility_pct;
          break;
        case "sharpe":
          vA = a.metrics.sharpe_ratio;
          vB = b.metrics.sharpe_ratio;
          break;
        case "sortino":
          vA = a.metrics.sortino_ratio;
          vB = b.metrics.sortino_ratio;
          break;
        case "max_dd":
          vA = a.metrics.max_drawdown_pct;
          vB = b.metrics.max_drawdown_pct;
          break;
        case "calmar":
          vA = a.metrics.calmar_ratio;
          vB = b.metrics.calmar_ratio;
          break;
        case "beta":
          vA = a.metrics.beta;
          vB = b.metrics.beta;
          break;
        case "var_95":
          vA = a.metrics.var_95_pct;
          vB = b.metrics.var_95_pct;
          break;
        case "mc_p50":
          vA = a.simulations.mc_p50;
          vB = b.simulations.mc_p50;
          break;
        case "mc_p5":
          vA = a.simulations.mc_p5;
          vB = b.simulations.mc_p5;
          break;
        case "ou_half_life":
          vA = a.simulations.ou_half_life_days;
          vB = b.simulations.ou_half_life_days;
          break;
      }
      return sortAsc ? vA - vB : vB - vA;
    });

    return list;
  }, [data?.portfolios, sortField, sortAsc]);

  // Find best in class for highlighting
  const bestMap = useMemo(() => {
    if (!displayedPortfolios || displayedPortfolios.length === 0) return {};
    let maxSharpe = -Infinity,
      bestSharpeId = "";
    let minVol = Infinity,
      bestVolId = "";
    let maxCagr = -Infinity,
      bestCagrId = "";
    let bestSortino = -Infinity,
      bestSortinoId = "";
    let bestMdd = -Infinity,
      bestMddId = "";

    displayedPortfolios.forEach((p) => {
      if (p.metrics.sharpe_ratio > maxSharpe) {
        maxSharpe = p.metrics.sharpe_ratio;
        bestSharpeId = p.id;
      }
      if (p.metrics.volatility_pct < minVol) {
        minVol = p.metrics.volatility_pct;
        bestVolId = p.id;
      }
      if (p.metrics.cagr_pct > maxCagr) {
        maxCagr = p.metrics.cagr_pct;
        bestCagrId = p.id;
      }
      if (p.metrics.sortino_ratio > bestSortino) {
        bestSortino = p.metrics.sortino_ratio;
        bestSortinoId = p.id;
      }
      if (p.metrics.max_drawdown_pct > bestMdd) {
        bestMdd = p.metrics.max_drawdown_pct;
        bestMddId = p.id;
      }
    });

    return {
      sharpe: bestSharpeId,
      vol: bestVolId,
      cagr: bestCagrId,
      sortino: bestSortinoId,
      mdd: bestMddId,
    };
  }, [displayedPortfolios]);

  // Sorting helper
  const handleSort = (field: SortField) => {
    if (sortField === field) {
      setSortAsc(!sortAsc);
    } else {
      setSortField(field);
      setSortAsc(false);
    }
  };

  const renderSortIcon = (field: SortField) => {
    if (sortField !== field) {
      return <ArrowUpDown size={12} style={{ marginLeft: 4, opacity: 0.4, verticalAlign: "middle" }} />;
    }
    return sortAsc ? (
      <ArrowUp size={12} style={{ marginLeft: 4, color: "var(--primary)", verticalAlign: "middle" }} />
    ) : (
      <ArrowDown size={12} style={{ marginLeft: 4, color: "var(--primary)", verticalAlign: "middle" }} />
    );
  };

  // Export CSV
  const handleExportCSV = () => {
    if (!displayedPortfolios.length) return;
    const headers = [
      "Portfolio",
      "Method",
      "Assets",
      "Capital_EUR",
      "CAGR_pct",
      "Volatility_pct",
      "Sharpe_Ratio",
      "Sortino_Ratio",
      "Max_Drawdown_pct",
      "Calmar_Ratio",
      "Beta_SPY",
      "VaR_95_pct",
      "VaR_95_EUR",
      "CVaR_95_pct",
      "CVaR_95_EUR",
      "MC_Expected_1Y_EUR",
      "MC_P5_WorstCase_EUR",
      "OU_HalfLife_Days",
    ];

    const rows = displayedPortfolios.map((p) => [
      `"${p.name}"`,
      `"${p.method}"`,
      p.asset_count,
      p.capital,
      p.metrics.cagr_pct,
      p.metrics.volatility_pct,
      p.metrics.sharpe_ratio,
      p.metrics.sortino_ratio,
      p.metrics.max_drawdown_pct,
      p.metrics.calmar_ratio,
      p.metrics.beta,
      p.metrics.var_95_pct,
      p.metrics.var_95_eur,
      p.metrics.cvar_95_pct,
      p.metrics.cvar_95_eur,
      p.simulations.mc_expected_value,
      p.simulations.mc_p5,
      p.simulations.ou_half_life_days,
    ]);

    const csvContent = "data:text/csv;charset=utf-8," + [headers.join(","), ...rows.map((e) => e.join(","))].join("\n");
    const encodedUri = encodeURI(csvContent);
    const link = document.createElement("a");
    link.setAttribute("href", encodedUri);
    link.setAttribute("download", `capitalis_comparison_${new Date().toISOString().slice(0, 10)}.csv`);
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    toast.success("Tableau comparatif exporté en CSV");
  };

  // ── Plotly Charts Configurations ──────────────────────────────────────────

  // 1. Multi-line Equity Curves (Normalized base 100)
  const curvesData = useMemo(() => {
    if (!displayedPortfolios.length) return [];
    return displayedPortfolios.map((p, idx) => ({
      x: p.equity_curve.map((pt) => pt.date),
      y: p.equity_curve.map((pt) => pt.value),
      type: "scatter" as const,
      mode: "lines" as const,
      name: p.name,
      line: {
        color: INSTITUTIONAL_PALETTE[idx % INSTITUTIONAL_PALETTE.length],
        width: 2.2,
      },
      hovertemplate: `<b>${p.name}</b><br>Date: %{x}<br>Valeur: %{y:.2f}<extra></extra>`,
    }));
  }, [displayedPortfolios]);

  // 2. Risk-Return Scatter Plot
  const scatterData = useMemo(() => {
    if (!displayedPortfolios.length) return [];

    return [
      {
        x: displayedPortfolios.map((p) => p.metrics.volatility_pct),
        y: displayedPortfolios.map((p) => p.metrics.cagr_pct),
        text: displayedPortfolios.map((p) => p.name),
        customdata: displayedPortfolios.map((p) => [
          p.metrics.sharpe_ratio,
          p.metrics.max_drawdown_pct,
          p.method,
          p.asset_count,
        ]),
        mode: "text+markers" as const,
        type: "scatter" as const,
        textposition: "top right" as const,
        textfont: {
          family: "DM Sans, sans-serif",
          size: 11,
          color: "var(--t1)",
        },
        marker: {
          size: displayedPortfolios.map((p) => Math.max(14, Math.min(30, p.metrics.sharpe_ratio * 16))),
          color: displayedPortfolios.map((_, idx) => INSTITUTIONAL_PALETTE[idx % INSTITUTIONAL_PALETTE.length]),
          opacity: 0.85,
          line: { color: "var(--bg-card)", width: 2 },
        },
        hovertemplate:
          "<b>%{text}</b><br>Volatilité: %{x:.2f}%<br>CAGR: %{y:.2f}%<br>Sharpe: %{customdata[0]:.3f}<br>Max DD: %{customdata[1]:.2f}%<extra></extra>",
      },
    ];
  }, [displayedPortfolios]);

  // 3. Monte Carlo Outcome Comparison (Expected vs P5 worst-case vs P95)
  const mcBarData = useMemo(() => {
    if (!displayedPortfolios.length) return [];
    const names = displayedPortfolios.map((p) => p.name);

    return [
      {
        name: "Pire Cas P5 (Stress 95%)",
        x: names,
        y: displayedPortfolios.map((p) => p.simulations.mc_p5),
        type: "bar" as const,
        marker: { color: "rgba(220, 38, 38, 0.75)" },
        hovertemplate: "<b>%{x}</b><br>Pire Cas P5: %{y:,.0f} €<extra></extra>",
      },
      {
        name: "Médiane Attendue P50",
        x: names,
        y: displayedPortfolios.map((p) => p.simulations.mc_p50),
        type: "bar" as const,
        marker: { color: "rgba(0, 74, 198, 0.85)" },
        hovertemplate: "<b>%{x}</b><br>Médiane Attendue P50: %{y:,.0f} €<extra></extra>",
      },
      {
        name: "Meilleur Cas P95",
        x: names,
        y: displayedPortfolios.map((p) => p.simulations.mc_p95),
        type: "bar" as const,
        marker: { color: "rgba(22, 163, 74, 0.75)" },
        hovertemplate: "<b>%{x}</b><br>Meilleur Cas P95: %{y:,.0f} €<extra></extra>",
      },
    ];
  }, [displayedPortfolios]);

  return (
    <div className="fade-in" style={{ padding: "28px 32px", maxWidth: 1600, margin: "0 auto", minHeight: "100vh" }}>
      {/* ── HEADER ── */}
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-end",
          flexWrap: "wrap",
          gap: 16,
          marginBottom: 24,
        }}
      >
        <div>
          <p
            style={{
              fontSize: "0.7rem",
              fontWeight: 500,
              letterSpacing: "0.06em",
              color: "var(--t3)",
              marginBottom: 4,
              textTransform: "uppercase",
            }}
          >
            Capital
          </p>
          <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <span
              style={{
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                width: 28,
                height: 28,
                borderRadius: "var(--r-md)",
                background: "var(--primary-soft)",
                color: "var(--primary)",
              }}
            >
              <Scale size={16} />
            </span>
            <h1
              style={{
                fontSize: "1.75rem",
                fontWeight: 700,
                color: "var(--t1)",
                letterSpacing: "-0.015em",
                lineHeight: 1.15,
              }}
            >
              Comparaison des Portefeuilles
            </h1>
            <span
              style={{
                fontSize: "0.65rem",
                fontWeight: 700,
                padding: "2px 8px",
                borderRadius: "var(--r-sm)",
                background: "var(--primary-soft)",
                color: "var(--primary)",
                border: "1px solid var(--primary-border)",
                textTransform: "uppercase",
                letterSpacing: "0.05em",
              }}
            >
              Institutional Benchmark
            </span>
          </div>
          <p style={{ fontSize: "0.82rem", color: "var(--t3)", marginTop: 4 }}>
            Matrice comparative des indicateurs clés, ratios de risque, distributions Monte Carlo et dynamiques O-U
          </p>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <button
            className="btn-secondary"
            onClick={handleOpenOpportunityModal}
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: 6,
              background: "var(--primary-soft)",
              color: "var(--primary)",
              borderColor: "var(--primary-border)",
              fontWeight: 600,
            }}
          >
            <Sparkles size={13} />
            <span>Moteur d'Optimisation</span>
          </button>
          <button
            className="btn-secondary"
            onClick={() => fetchComparison(selectedIds)}
            disabled={loading}
          >
            <RefreshCw size={13} className={loading ? "animate-spin" : ""} />
            <span>Actualiser</span>
          </button>
          <button className="btn-primary" onClick={handleExportCSV}>
            <Download size={13} />
            <span>Exporter CSV</span>
          </button>
        </div>
      </div>

      {/* ── RISK TIER QUICK FILTER BAR ── */}
      <div
        style={{
          background: "var(--bg-card)",
          border: "1px solid var(--card-border)",
          borderRadius: "var(--r-xl)",
          padding: "12px 18px",
          marginBottom: 16,
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          flexWrap: "wrap",
          gap: 12,
          boxShadow: "var(--card-shadow)",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <Target size={14} style={{ color: "var(--primary)" }} />
          <span
            style={{
              fontSize: "0.75rem",
              fontWeight: 700,
              color: "var(--t1)",
              letterSpacing: "0.04em",
              textTransform: "uppercase",
            }}
          >
            Paliers de Risque Institutionnels
          </span>
        </div>

        <div style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 6 }}>
          {RISK_TIER_SHORTCUTS.map((tier) => {
            const isActive = activeTierFilter === tier.id;
            return (
              <button
                key={tier.id}
                onClick={() => handleSelectTierShortcut(tier.id)}
                title={tier.desc}
                style={{
                  padding: "5px 12px",
                  borderRadius: "var(--r-md)",
                  fontSize: "0.72rem",
                  fontWeight: 600,
                  cursor: "pointer",
                  transition: "all 0.15s ease",
                  border: isActive ? "1px solid var(--primary)" : "1px solid var(--border)",
                  background: isActive ? "var(--primary)" : "var(--bg-inner)",
                  color: isActive ? "#FFFFFF" : "var(--t2)",
                }}
              >
                {tier.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* ── PORTFOLIO SELECTOR PILLS ── */}
      <div
        style={{
          background: "var(--bg-card)",
          border: "1px solid var(--card-border)",
          borderRadius: "var(--r-xl)",
          padding: "16px 20px",
          marginBottom: 20,
          boxShadow: "var(--card-shadow)",
        }}
      >
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 12,
            borderBottom: "1px solid var(--border)",
            paddingBottom: 12,
            marginBottom: 12,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <SlidersHorizontal size={14} style={{ color: "var(--primary)" }} />
            <span
              style={{
                fontSize: "0.75rem",
                fontWeight: 600,
                color: "var(--t1)",
                letterSpacing: "0.05em",
                textTransform: "uppercase",
              }}
            >
              Portefeuilles à Comparer
            </span>
            <span
              style={{
                fontSize: "0.7rem",
                fontWeight: 600,
                padding: "2px 8px",
                borderRadius: "var(--r-sm)",
                background: "var(--bg-inner)",
                color: "var(--t2)",
                fontVariantNumeric: "tabular-nums",
              }}
            >
              {selectedIds.length} / {data?.available_portfolios?.length || 0} sélectionnés
            </span>
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: 12, fontSize: "0.75rem" }}>
            <button
              onClick={handleSelectAll}
              style={{
                background: "none",
                border: "none",
                color: "var(--primary)",
                cursor: "pointer",
                display: "flex",
                alignItems: "center",
                gap: 5,
                fontWeight: 500,
              }}
            >
              <CheckSquare size={13} />
              <span>Tout cocher</span>
            </button>
            <span style={{ color: "var(--border)" }}>|</span>
            <button
              onClick={handleDeselectAll}
              style={{
                background: "none",
                border: "none",
                color: "var(--t3)",
                cursor: "pointer",
                display: "flex",
                alignItems: "center",
                gap: 5,
                fontWeight: 500,
              }}
            >
              <Square size={13} />
              <span>Désélectionner tout</span>
            </button>
          </div>
        </div>

        {/* Badges List */}
        <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
          {data?.available_portfolios?.map((p, idx) => {
            const isSelected = selectedIds.includes(p.name);
            const color = INSTITUTIONAL_PALETTE[idx % INSTITUTIONAL_PALETTE.length];
            return (
              <button
                key={p.id}
                onClick={() => handleTogglePortfolio(p.name)}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 8,
                  padding: "6px 12px",
                  borderRadius: "var(--r-md)",
                  fontSize: "0.75rem",
                  fontWeight: 600,
                  cursor: "pointer",
                  transition: "all 0.15s ease",
                  background: isSelected ? "var(--primary-soft)" : "var(--bg-inner)",
                  border: isSelected ? "1px solid var(--primary-border)" : "1px solid var(--border)",
                  color: isSelected ? "var(--t1)" : "var(--t3)",
                }}
              >
                <span
                  style={{
                    width: 8,
                    height: 8,
                    borderRadius: "50%",
                    backgroundColor: isSelected ? color : "var(--outline)",
                    boxShadow: isSelected ? `0 0 6px ${color}88` : "none",
                  }}
                />
                <span>{p.name}</span>
              </button>
            );
          })}
        </div>
      </div>

      {/* ── COMPARATIVE SCORECARD MATRIX (TABLE) ── */}
      <div
        style={{
          background: "var(--bg-card)",
          border: "1px solid var(--card-border)",
          borderRadius: "var(--r-xl)",
          overflow: "hidden",
          marginBottom: 24,
          boxShadow: "var(--card-shadow)",
        }}
      >
        <div
          style={{
            padding: "16px 20px",
            borderBottom: "1px solid var(--card-border)",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 12,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <h2
              style={{
                fontSize: "0.82rem",
                fontWeight: 700,
                color: "var(--t1)",
                letterSpacing: "0.04em",
                textTransform: "uppercase",
              }}
            >
              Matrice Comparative des Indicateurs Clés
            </h2>
            <span style={{ fontSize: "0.72rem", color: "var(--t3)" }}>
              (Cliquez sur un en-tête de colonne pour trier)
            </span>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 14, fontSize: "0.72rem", color: "var(--t3)" }}>
            <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <span
                style={{
                  width: 8,
                  height: 8,
                  borderRadius: "50%",
                  backgroundColor: "var(--green)",
                }}
              />
              Champion par KPI
            </span>
            <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <span
                style={{
                  width: 8,
                  height: 8,
                  borderRadius: "50%",
                  backgroundColor: "var(--primary)",
                }}
              />
              Couloir Cible [10%, 15%]
            </span>

            {/* Column Selector Popover */}
            <div style={{ position: "relative" }} ref={columnPickerRef}>
              <button
                onClick={() => setShowColumnPicker(!showColumnPicker)}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 6,
                  padding: "5px 12px",
                  borderRadius: "var(--r-md)",
                  fontSize: "0.72rem",
                  fontWeight: 600,
                  background: showColumnPicker ? "var(--primary-soft)" : "var(--bg-inner)",
                  border: showColumnPicker ? "1px solid var(--primary-border)" : "1px solid var(--border)",
                  color: showColumnPicker ? "var(--primary)" : "var(--t1)",
                  cursor: "pointer",
                  transition: "all 0.15s ease",
                }}
              >
                <SlidersHorizontal size={12} />
                <span>Colonnes ({visibleColumns.length}/{COMPARISON_COLUMNS.length})</span>
                <ChevronDown
                  size={12}
                  style={{
                    transform: showColumnPicker ? "rotate(180deg)" : "rotate(0deg)",
                    transition: "transform 0.15s",
                  }}
                />
              </button>

              {showColumnPicker && (
                <div
                  style={{
                    position: "absolute",
                    top: "calc(100% + 8px)",
                    right: 0,
                    zIndex: 100,
                    width: 320,
                    background: "var(--bg-card)",
                    border: "1px solid var(--card-border)",
                    borderRadius: "var(--r-xl)",
                    boxShadow: "0 12px 32px rgba(0,0,0,0.35)",
                    padding: "16px",
                    display: "flex",
                    flexDirection: "column",
                    gap: 12,
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", borderBottom: "1px solid var(--border)", paddingBottom: 10 }}>
                    <span style={{ fontWeight: 700, fontSize: "0.78rem", color: "var(--t1)", textTransform: "uppercase", letterSpacing: "0.04em" }}>
                      Colonnes de Métriques
                    </span>
                    <span style={{ fontSize: "0.7rem", color: "var(--t3)", fontVariantNumeric: "tabular-nums" }}>
                      {visibleColumns.length} / {COMPARISON_COLUMNS.length}
                    </span>
                  </div>

                  {/* Quick Presets */}
                  <div>
                    <div style={{ fontSize: "0.68rem", fontWeight: 600, color: "var(--t3)", textTransform: "uppercase", marginBottom: 6, letterSpacing: "0.05em" }}>
                      Filtres Rapides
                    </div>
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                      <button
                        onClick={() => handleApplyPreset(ALL_COLUMN_KEYS)}
                        style={{
                          padding: "3px 8px",
                          borderRadius: "var(--r-xs)",
                          fontSize: "0.68rem",
                          fontWeight: 500,
                          cursor: "pointer",
                          background: visibleColumns.length === ALL_COLUMN_KEYS.length ? "var(--primary-soft)" : "var(--bg-inner)",
                          color: visibleColumns.length === ALL_COLUMN_KEYS.length ? "var(--primary)" : "var(--t2)",
                          border: visibleColumns.length === ALL_COLUMN_KEYS.length ? "1px solid var(--primary-border)" : "1px solid var(--border)",
                        }}
                      >
                        Toutes
                      </button>
                      <button
                        onClick={() => handleApplyPreset(["asset_count", "cagr", "volatility", "sharpe", "max_dd"])}
                        style={{
                          padding: "3px 8px",
                          borderRadius: "var(--r-xs)",
                          fontSize: "0.68rem",
                          fontWeight: 500,
                          cursor: "pointer",
                          background: "var(--bg-inner)",
                          color: "var(--t2)",
                          border: "1px solid var(--border)",
                        }}
                      >
                        Essentielles
                      </button>
                      <button
                        onClick={() => handleApplyPreset(["volatility", "sharpe", "sortino", "max_dd", "calmar", "beta", "var_95"])}
                        style={{
                          padding: "3px 8px",
                          borderRadius: "var(--r-xs)",
                          fontSize: "0.68rem",
                          fontWeight: 500,
                          cursor: "pointer",
                          background: "var(--bg-inner)",
                          color: "var(--t2)",
                          border: "1px solid var(--border)",
                        }}
                      >
                        Risque
                      </button>
                      <button
                        onClick={() => handleApplyPreset(["cagr", "sharpe", "mc_p50", "mc_p5", "ou_half_life"])}
                        style={{
                          padding: "3px 8px",
                          borderRadius: "var(--r-xs)",
                          fontSize: "0.68rem",
                          fontWeight: 500,
                          cursor: "pointer",
                          background: "var(--bg-inner)",
                          color: "var(--t2)",
                          border: "1px solid var(--border)",
                        }}
                      >
                        Simulations
                      </button>
                    </div>
                  </div>

                  {/* Columns List */}
                  <div style={{ maxHeight: 280, overflowY: "auto", display: "flex", flexDirection: "column", gap: 4 }}>
                    {COMPARISON_COLUMNS.map((col) => {
                      const checked = isColVisible(col.key);
                      return (
                        <div
                          key={col.key}
                          onClick={() => handleToggleColumn(col.key)}
                          style={{
                            display: "flex",
                            alignItems: "center",
                            justifyContent: "space-between",
                            padding: "6px 8px",
                            borderRadius: "var(--r-sm)",
                            cursor: "pointer",
                            background: checked ? "rgba(0,74,198,0.06)" : "transparent",
                            transition: "background 0.12s ease",
                          }}
                        >
                          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                            <span
                              style={{
                                width: 14,
                                height: 14,
                                borderRadius: 3,
                                border: checked ? "1px solid var(--primary)" : "1px solid var(--border)",
                                background: checked ? "var(--primary)" : "transparent",
                                display: "inline-flex",
                                alignItems: "center",
                                justifyContent: "center",
                                color: "#FFFFFF",
                              }}
                            >
                              {checked && <Check size={10} strokeWidth={3} />}
                            </span>
                            <span style={{ fontSize: "0.75rem", fontWeight: checked ? 600 : 400, color: checked ? "var(--t1)" : "var(--t3)" }}>
                              {col.label}
                            </span>
                          </div>
                          <span style={{ fontSize: "0.65rem", color: "var(--t3)" }}>
                            {col.categoryLabel}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>

        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", borderCollapse: "collapse", textAlign: "left" }}>
            <thead>
              <tr
                style={{
                  background: "var(--bg-surface)",
                  borderBottom: "1px solid var(--card-border)",
                  color: "var(--t3)",
                  fontSize: "0.7rem",
                  fontWeight: 600,
                  textTransform: "uppercase",
                  letterSpacing: "0.05em",
                }}
              >
                <th
                  onClick={() => handleSort("name")}
                  style={{ padding: "12px 16px", cursor: "pointer", whiteSpace: "nowrap" }}
                >
                  <span>Portefeuille</span>
                  {renderSortIcon("name")}
                </th>
                {isColVisible("asset_count") && (
                  <th
                    onClick={() => handleSort("asset_count")}
                    style={{ padding: "12px 16px", textAlign: "center", cursor: "pointer", whiteSpace: "nowrap" }}
                  >
                    <span>Lignes</span>
                    {renderSortIcon("asset_count")}
                  </th>
                )}
                {isColVisible("cagr") && (
                  <th
                    onClick={() => handleSort("cagr")}
                    style={{ padding: "12px 16px", textAlign: "right", cursor: "pointer", whiteSpace: "nowrap" }}
                  >
                    <span>CAGR (%)</span>
                    {renderSortIcon("cagr")}
                  </th>
                )}
                {isColVisible("volatility") && (
                  <th
                    onClick={() => handleSort("volatility")}
                    style={{ padding: "12px 16px", textAlign: "right", cursor: "pointer", whiteSpace: "nowrap" }}
                  >
                    <span>Volatilité (%)</span>
                    {renderSortIcon("volatility")}
                  </th>
                )}
                {isColVisible("sharpe") && (
                  <th
                    onClick={() => handleSort("sharpe")}
                    style={{ padding: "12px 16px", textAlign: "right", cursor: "pointer", whiteSpace: "nowrap" }}
                  >
                    <span>Sharpe (Rf=3.5%)</span>
                    {renderSortIcon("sharpe")}
                  </th>
                )}
                {isColVisible("sortino") && (
                  <th
                    onClick={() => handleSort("sortino")}
                    style={{ padding: "12px 16px", textAlign: "right", cursor: "pointer", whiteSpace: "nowrap" }}
                  >
                    <span>Sortino</span>
                    {renderSortIcon("sortino")}
                  </th>
                )}
                {isColVisible("max_dd") && (
                  <th
                    onClick={() => handleSort("max_dd")}
                    style={{ padding: "12px 16px", textAlign: "right", cursor: "pointer", whiteSpace: "nowrap" }}
                  >
                    <span>Max DD (%)</span>
                    {renderSortIcon("max_dd")}
                  </th>
                )}
                {isColVisible("calmar") && (
                  <th
                    onClick={() => handleSort("calmar")}
                    style={{ padding: "12px 16px", textAlign: "right", cursor: "pointer", whiteSpace: "nowrap" }}
                  >
                    <span>Calmar</span>
                    {renderSortIcon("calmar")}
                  </th>
                )}
                {isColVisible("beta") && (
                  <th
                    onClick={() => handleSort("beta")}
                    style={{ padding: "12px 16px", textAlign: "right", cursor: "pointer", whiteSpace: "nowrap" }}
                  >
                    <span>Bêta (SPY)</span>
                    {renderSortIcon("beta")}
                  </th>
                )}
                {isColVisible("var_95") && (
                  <th
                    onClick={() => handleSort("var_95")}
                    style={{ padding: "12px 16px", textAlign: "right", cursor: "pointer", whiteSpace: "nowrap" }}
                  >
                    <span>VaR 95% (1A)</span>
                    {renderSortIcon("var_95")}
                  </th>
                )}
                {isColVisible("mc_p50") && (
                  <th
                    onClick={() => handleSort("mc_p50")}
                    style={{ padding: "12px 16px", textAlign: "right", cursor: "pointer", whiteSpace: "nowrap" }}
                  >
                    <span>MC Médiane 1A</span>
                    {renderSortIcon("mc_p50")}
                  </th>
                )}
                {isColVisible("mc_p5") && (
                  <th
                    onClick={() => handleSort("mc_p5")}
                    style={{ padding: "12px 16px", textAlign: "right", cursor: "pointer", whiteSpace: "nowrap" }}
                  >
                    <span>MC Pire Cas (P5)</span>
                    {renderSortIcon("mc_p5")}
                  </th>
                )}
                {isColVisible("ou_half_life") && (
                  <th
                    onClick={() => handleSort("ou_half_life")}
                    style={{ padding: "12px 16px", textAlign: "right", cursor: "pointer", whiteSpace: "nowrap" }}
                  >
                    <span>O-U Half-Life</span>
                    {renderSortIcon("ou_half_life")}
                  </th>
                )}
              </tr>
            </thead>
            <tbody>
              {displayedPortfolios.map((p, idx) => {
                const color = INSTITUTIONAL_PALETTE[idx % INSTITUTIONAL_PALETTE.length];
                const isBestSharpe = bestMap.sharpe === p.id;
                const isBestVol = bestMap.vol === p.id;
                const isBestCagr = bestMap.cagr === p.id;
                const inTargetCagr = p.metrics.cagr_pct >= 10.0 && p.metrics.cagr_pct <= 15.0;

                return (
                  <tr
                    key={p.id}
                    style={{
                      borderBottom: "1px solid var(--card-border)",
                      transition: "background 0.15s ease",
                      fontSize: "0.8rem",
                    }}
                    onMouseEnter={(e) => (e.currentTarget.style.background = "var(--bg-hover)")}
                    onMouseLeave={(e) => (e.currentTarget.style.background = "transparent")}
                  >
                    <td style={{ padding: "14px 16px", whiteSpace: "nowrap" }}>
                      <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                        <span
                          style={{
                            width: 8,
                            height: 8,
                            borderRadius: "50%",
                            backgroundColor: color,
                            flexShrink: 0,
                          }}
                        />
                        <div>
                          <div style={{ fontWeight: 600, color: "var(--t1)", display: "flex", alignItems: "center", gap: 6 }}>
                            <span>{p.name}</span>
                            {isBestSharpe && (
                              <span
                                style={{
                                  fontSize: "0.65rem",
                                  fontWeight: 700,
                                  padding: "1px 6px",
                                  borderRadius: "var(--r-xs)",
                                  background: "var(--primary-soft)",
                                  color: "var(--primary)",
                                  border: "1px solid var(--primary-border)",
                                  display: "inline-flex",
                                  alignItems: "center",
                                  gap: 3,
                                }}
                              >
                                <Award size={10} />
                                Sharpe #1
                              </span>
                            )}
                          </div>
                          <div style={{ fontSize: "0.72rem", color: "var(--t3)", fontVariantNumeric: "tabular-nums", marginTop: 2 }}>
                            {p.method} • {fmtEur(p.capital)}
                          </div>
                        </div>
                      </div>
                    </td>

                    {isColVisible("asset_count") && (
                      <td style={{ padding: "14px 16px", textAlign: "center", color: "var(--t2)", fontVariantNumeric: "tabular-nums" }}>
                        {p.asset_count}
                      </td>
                    )}

                    {isColVisible("cagr") && (
                      <td style={{ padding: "14px 16px", textAlign: "right", fontVariantNumeric: "tabular-nums" }}>
                        <span
                          style={{
                            padding: "2px 6px",
                            borderRadius: "var(--r-xs)",
                            fontWeight: 600,
                            background: inTargetCagr ? "var(--green-dim)" : "transparent",
                            color: inTargetCagr ? "var(--green)" : isBestCagr ? "var(--t1)" : "var(--t1)",
                            border: inTargetCagr ? "1px solid rgba(22,163,74,0.25)" : "none",
                          }}
                        >
                          {p.metrics.cagr_pct.toFixed(2)}%
                        </span>
                      </td>
                    )}

                    {isColVisible("volatility") && (
                      <td style={{ padding: "14px 16px", textAlign: "right", fontVariantNumeric: "tabular-nums" }}>
                        <span
                          style={{
                            padding: "2px 6px",
                            borderRadius: "var(--r-xs)",
                            fontWeight: isBestVol ? 700 : 500,
                            background: isBestVol ? "var(--primary-soft)" : "transparent",
                            color: isBestVol ? "var(--primary)" : "var(--t1)",
                            border: isBestVol ? "1px solid var(--primary-border)" : "none",
                          }}
                        >
                          {p.metrics.volatility_pct.toFixed(2)}%
                        </span>
                      </td>
                    )}

                    {isColVisible("sharpe") && (
                      <td style={{ padding: "14px 16px", textAlign: "right", fontVariantNumeric: "tabular-nums", fontWeight: 700, color: isBestSharpe ? "var(--primary)" : "var(--t1)" }}>
                        {p.metrics.sharpe_ratio.toFixed(3)}
                      </td>
                    )}

                    {isColVisible("sortino") && (
                      <td style={{ padding: "14px 16px", textAlign: "right", fontVariantNumeric: "tabular-nums", color: "var(--t2)" }}>
                        {p.metrics.sortino_ratio.toFixed(3)}
                      </td>
                    )}

                    {isColVisible("max_dd") && (
                      <td style={{ padding: "14px 16px", textAlign: "right", fontVariantNumeric: "tabular-nums", color: "var(--red)" }}>
                        {p.metrics.max_drawdown_pct.toFixed(2)}%
                      </td>
                    )}

                    {isColVisible("calmar") && (
                      <td style={{ padding: "14px 16px", textAlign: "right", fontVariantNumeric: "tabular-nums", color: "var(--t2)" }}>
                        {p.metrics.calmar_ratio.toFixed(3)}
                      </td>
                    )}

                    {isColVisible("beta") && (
                      <td style={{ padding: "14px 16px", textAlign: "right", fontVariantNumeric: "tabular-nums", color: p.metrics.beta < 0.4 ? "var(--green)" : "var(--t2)" }}>
                        {p.metrics.beta.toFixed(3)}
                      </td>
                    )}

                    {isColVisible("var_95") && (
                      <td style={{ padding: "14px 16px", textAlign: "right", fontVariantNumeric: "tabular-nums" }}>
                        <div style={{ color: "var(--t1)" }}>{p.metrics.var_95_pct.toFixed(2)}%</div>
                        <div style={{ fontSize: "0.68rem", color: "var(--t3)" }}>({fmtEur(p.metrics.var_95_eur)})</div>
                      </td>
                    )}

                    {isColVisible("mc_p50") && (
                      <td style={{ padding: "14px 16px", textAlign: "right", fontVariantNumeric: "tabular-nums", fontWeight: 600, color: "var(--green)" }}>
                        {fmtEur(p.simulations.mc_p50)}
                      </td>
                    )}

                    {isColVisible("mc_p5") && (
                      <td style={{ padding: "14px 16px", textAlign: "right", fontVariantNumeric: "tabular-nums", fontWeight: 600, color: p.simulations.mc_p5 >= p.capital ? "var(--green)" : "var(--yellow)" }}>
                        {fmtEur(p.simulations.mc_p5)}
                      </td>
                    )}

                    {isColVisible("ou_half_life") && (
                      <td style={{ padding: "14px 16px", textAlign: "right", fontVariantNumeric: "tabular-nums", color: "var(--t3)" }}>
                        {p.simulations.ou_half_life_days} j
                      </td>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* ── VISUAL SIMULATION & PERFORMANCE CHARTS ── */}
      <div
        style={{
          background: "var(--bg-card)",
          border: "1px solid var(--card-border)",
          borderRadius: "var(--r-xl)",
          padding: "20px 24px",
          marginBottom: 24,
          boxShadow: "var(--card-shadow)",
        }}
      >
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 12,
            borderBottom: "1px solid var(--card-border)",
            paddingBottom: 14,
            marginBottom: 16,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <TrendingUp size={16} style={{ color: "var(--primary)" }} />
            <h3
              style={{
                fontSize: "0.82rem",
                fontWeight: 700,
                color: "var(--t1)",
                letterSpacing: "0.04em",
                textTransform: "uppercase",
              }}
            >
              Analyses Visuelles & Simulations Comparées
            </h3>
          </div>

          <div
            style={{
              display: "inline-flex",
              background: "var(--bg-inner)",
              border: "1px solid var(--card-border)",
              borderRadius: "var(--r-md)",
              padding: 3,
            }}
          >
            <button
              onClick={() => setActiveTab("curves")}
              style={{
                padding: "6px 14px",
                fontSize: "0.75rem",
                fontWeight: 600,
                borderRadius: "var(--r-sm)",
                background: activeTab === "curves" ? "var(--bg-card)" : "transparent",
                color: activeTab === "curves" ? "var(--t1)" : "var(--t3)",
                boxShadow: activeTab === "curves" ? "var(--card-shadow)" : "none",
                border: activeTab === "curves" ? "1px solid var(--card-border)" : "1px solid transparent",
                cursor: "pointer",
                transition: "all 0.15s",
              }}
            >
              Courbes de Croissance (Base 100)
            </button>
            <button
              onClick={() => setActiveTab("scatter")}
              style={{
                padding: "6px 14px",
                fontSize: "0.75rem",
                fontWeight: 600,
                borderRadius: "var(--r-sm)",
                background: activeTab === "scatter" ? "var(--bg-card)" : "transparent",
                color: activeTab === "scatter" ? "var(--t1)" : "var(--t3)",
                boxShadow: activeTab === "scatter" ? "var(--card-shadow)" : "none",
                border: activeTab === "scatter" ? "1px solid var(--card-border)" : "1px solid transparent",
                cursor: "pointer",
                transition: "all 0.15s",
              }}
            >
              Frontière Risque / Rendement
            </button>
            <button
              onClick={() => setActiveTab("mc")}
              style={{
                padding: "6px 14px",
                fontSize: "0.75rem",
                fontWeight: 600,
                borderRadius: "var(--r-sm)",
                background: activeTab === "mc" ? "var(--bg-card)" : "transparent",
                color: activeTab === "mc" ? "var(--t1)" : "var(--t3)",
                boxShadow: activeTab === "mc" ? "var(--card-shadow)" : "none",
                border: activeTab === "mc" ? "1px solid var(--card-border)" : "1px solid transparent",
                cursor: "pointer",
                transition: "all 0.15s",
              }}
            >
              Distributions Monte Carlo (1 An)
            </button>
          </div>
        </div>

        {/* Tab 1: Curves */}
        {activeTab === "curves" && (
          <div>
            <div style={{ marginBottom: 8, fontSize: "0.75rem", color: "var(--t3)", display: "flex", alignItems: "center", gap: 6 }}>
              <Info size={13} />
              <span>
                Trajectoire cumulative normalisée en base 100 sur l'ensemble de l'historique commun journalier.
              </span>
            </div>
            <PlotlyChart
              data={curvesData}
              layout={{
                height: 400,
                xaxis: { title: { text: "Date", font: { size: 11 } } },
                yaxis: { title: { text: "Indice Normalisé (Base 100)", font: { size: 11 } } },
                legend: { orientation: "h", y: 1.12, x: 0 },
              }}
              card={false}
            />
          </div>
        )}

        {/* Tab 2: Scatter Risk/Return */}
        {activeTab === "scatter" && (
          <div>
            <div style={{ marginBottom: 8, fontSize: "0.75rem", color: "var(--t3)", display: "flex", alignItems: "center", gap: 6 }}>
              <Info size={13} />
              <span>
                Volatilité (%) vs CAGR (%). La taille de la bulle correspond au Ratio de Sharpe. Le couloir délimite votre cible [10%, 15%].
              </span>
            </div>
            <PlotlyChart
              data={scatterData}
              layout={{
                height: 400,
                xaxis: {
                  title: { text: "Volatilité Annualisée (%)", font: { size: 11 } },
                  range: [8, 20],
                },
                yaxis: {
                  title: { text: "Rendement Annualisé CAGR (%)", font: { size: 11 } },
                  range: [8, 22],
                },
                shapes: [
                  {
                    type: "rect",
                    xref: "paper",
                    yref: "y",
                    x0: 0,
                    x1: 1,
                    y0: 10.0,
                    y1: 15.0,
                    fillcolor: "rgba(0, 74, 198, 0.06)",
                    line: { color: "var(--primary)", width: 1, dash: "dash" },
                  },
                ],
                annotations: [
                  {
                    xref: "paper",
                    yref: "y",
                    x: 0.98,
                    y: 14.5,
                    text: "Couloir Cible [10% - 15%]",
                    showarrow: false,
                    font: { size: 10, color: "var(--primary)" },
                  },
                ],
              }}
              card={false}
            />
          </div>
        )}

        {/* Tab 3: Monte Carlo Distributions */}
        {activeTab === "mc" && (
          <div>
            <div style={{ marginBottom: 8, fontSize: "0.75rem", color: "var(--t3)", display: "flex", alignItems: "center", gap: 6 }}>
              <Info size={13} />
              <span>
                Comparaison des espérances à 1 an (500 simulations de Monte Carlo) : Pire scénario au 5ème percentile vs Médiane P50 vs Scénario favorable P95.
              </span>
            </div>
            <PlotlyChart
              data={mcBarData}
              layout={{
                height: 400,
                barmode: "group",
                xaxis: { tickangle: -15, tickfont: { size: 10 } },
                yaxis: { title: { text: "Valeur Finale Portefeuille (€)", font: { size: 11 } } },
                legend: { orientation: "h", y: 1.12, x: 0 },
              }}
              card={false}
            />
          </div>
        )}
      </div>

      {/* ── EXECUTIVE SYNTHESIS & RECOMMENDATION CARDS ── */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(340px, 1fr))", gap: 16 }}>
        {/* Recommendation 1 */}
        <div
          style={{
            background: "var(--bg-card)",
            border: "1px solid var(--primary-border)",
            borderRadius: "var(--r-xl)",
            padding: "20px",
            boxShadow: "var(--card-shadow)",
            position: "relative",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 14 }}>
            <span
              style={{
                width: 28,
                height: 28,
                borderRadius: "var(--r-md)",
                background: "var(--primary-soft)",
                color: "var(--primary)",
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
              }}
            >
              <Sparkles size={15} />
            </span>
            <div>
              <h4 style={{ fontSize: "0.78rem", fontWeight: 700, color: "var(--t1)", letterSpacing: "0.03em", textTransform: "uppercase" }}>
                Meilleur Choix : Mandat Cible (10-15% & Risque Min)
              </h4>
              <p style={{ fontSize: "0.7rem", color: "var(--t3)" }}>Calibrage mathématique ciblé</p>
            </div>
          </div>

          <div
            style={{
              background: "var(--bg-inner)",
              border: "1px solid var(--border)",
              borderRadius: "var(--r-md)",
              padding: "12px 14px",
              marginBottom: 12,
              fontSize: "0.78rem",
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }}>
              <span style={{ color: "var(--t3)" }}>Portefeuille Gagnant :</span>
              <span style={{ fontWeight: 700, color: "var(--t1)", fontVariantNumeric: "tabular-nums" }}>PF_4_TARGET_13_MIN_RISK</span>
            </div>
            <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }}>
              <span style={{ color: "var(--t3)" }}>CAGR Annuel :</span>
              <span style={{ fontWeight: 700, color: "var(--primary)", fontVariantNumeric: "tabular-nums" }}>13.00% (centre du couloir)</span>
            </div>
            <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }}>
              <span style={{ color: "var(--t3)" }}>Volatilité Annualisée :</span>
              <span style={{ fontWeight: 700, color: "var(--green)", fontVariantNumeric: "tabular-nums" }}>10.61% (la plus basse de tous)</span>
            </div>
            <div style={{ display: "flex", justifyContent: "space-between" }}>
              <span style={{ color: "var(--t3)" }}>Max Drawdown :</span>
              <span style={{ fontWeight: 600, color: "var(--t2)", fontVariantNumeric: "tabular-nums" }}>-10.01% (Bêta 0.324 vs S&P 500)</span>
            </div>
          </div>

          <p style={{ fontSize: "0.72rem", color: "var(--t3)", lineHeight: 1.5 }}>
            Conçu par programmation quadratique Markowitz, ce portefeuille contraint le rendement exactement à 13.0% tout en minimisant la variance du portefeuille sous des bornes de 3% à 12% par titre sur 18 lignes.
          </p>
        </div>

        {/* Recommendation 2 */}
        <div
          style={{
            background: "var(--bg-card)",
            border: "1px solid var(--card-border)",
            borderRadius: "var(--r-xl)",
            padding: "20px",
            boxShadow: "var(--card-shadow)",
            position: "relative",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 14 }}>
            <span
              style={{
                width: 28,
                height: 28,
                borderRadius: "var(--r-md)",
                background: "var(--primary-soft)",
                color: "var(--primary)",
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
              }}
            >
              <Award size={15} />
            </span>
            <div>
              <h4 style={{ fontSize: "0.78rem", fontWeight: 700, color: "var(--t1)", letterSpacing: "0.03em", textTransform: "uppercase" }}>
                Meilleur Choix : Performance Ajustée du Risque Globale
              </h4>
              <p style={{ fontSize: "0.7rem", color: "var(--t3)" }}>Efficience globale et immunité macro</p>
            </div>
          </div>

          <div
            style={{
              background: "var(--bg-inner)",
              border: "1px solid var(--border)",
              borderRadius: "var(--r-md)",
              padding: "12px 14px",
              marginBottom: 12,
              fontSize: "0.78rem",
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }}>
              <span style={{ color: "var(--t3)" }}>Portefeuille Gagnant :</span>
              <span style={{ fontWeight: 700, color: "var(--t1)", fontVariantNumeric: "tabular-nums" }}>PF_3_DEFENSIVE_LOW_VOL</span>
            </div>
            <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }}>
              <span style={{ color: "var(--t3)" }}>Ratio de Sharpe :</span>
              <span style={{ fontWeight: 700, color: "var(--primary)", fontVariantNumeric: "tabular-nums" }}>1.355 (Sortino: 1.77)</span>
            </div>
            <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }}>
              <span style={{ color: "var(--t3)" }}>Volatilité Annualisée :</span>
              <span style={{ fontWeight: 700, color: "var(--green)", fontVariantNumeric: "tabular-nums" }}>10.79%</span>
            </div>
            <div style={{ display: "flex", justifyContent: "space-between" }}>
              <span style={{ color: "var(--t3)" }}>Bêta vs Marché :</span>
              <span style={{ fontWeight: 600, color: "var(--green)", fontVariantNumeric: "tabular-nums" }}>0.267 (Protection maximale)</span>
            </div>
          </div>

          <p style={{ fontSize: "0.72rem", color: "var(--t3)", lineHeight: 1.5 }}>
            Optimisé par Global Minimum Variance sur 14 mégacaps défensives (santé, biens de consommation courante, infrastructures boursières), il affiche le profil de perte le plus asymétrique en cas de repli de marché.
          </p>
        </div>
      </div>

      {/* ── OPPORTUNITY ENGINE MODAL ── */}
      {showOpportunityModal && (
        <div
          style={{
            position: "fixed",
            inset: 0,
            backgroundColor: "rgba(0, 0, 0, 0.75)",
            backdropFilter: "blur(4px)",
            zIndex: 9999,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: 24,
          }}
          onClick={() => setShowOpportunityModal(false)}
        >
          <div
            style={{
              background: "var(--bg-card)",
              border: "1px solid var(--card-border)",
              borderRadius: "var(--r-2xl, 16px)",
              width: "100%",
              maxWidth: 1350,
              maxHeight: "90vh",
              display: "flex",
              flexDirection: "column",
              boxShadow: "0 25px 50px -12px rgba(0, 0, 0, 0.65)",
              overflow: "hidden",
            }}
            onClick={(e) => e.stopPropagation()}
          >
            {/* Modal Header */}
            <div
              style={{
                padding: "20px 24px",
                borderBottom: "1px solid var(--border)",
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 16,
                background: "var(--bg-inner)",
              }}
            >
              <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
                <span
                  style={{
                    width: 34,
                    height: 34,
                    borderRadius: "var(--r-md)",
                    background: "var(--primary-soft)",
                    color: "var(--primary)",
                    display: "inline-flex",
                    alignItems: "center",
                    justifyContent: "center",
                  }}
                >
                  <Sparkles size={18} />
                </span>
                <div>
                  <h3
                    style={{
                      fontSize: "1.1rem",
                      fontWeight: 700,
                      color: "var(--t1)",
                      letterSpacing: "-0.01em",
                      margin: 0,
                    }}
                  >
                    Moteur d'Optimisation Multi-Univers & Niveaux de Risque
                  </h3>
                  <p style={{ fontSize: "0.76rem", color: "var(--t3)", margin: "2px 0 0 0" }}>
                    55 combinaisons évaluées (5 univers sectoriels × 11 algorithmes). Mandat strict : Cap ≥ 10B, P/E ≥ 19, Marges &gt; 0, Fondations ≥ 30%, International ≥ 20%, 10-20 lignes.
                  </p>
                </div>
              </div>

              <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                <button
                  className="btn-secondary"
                  onClick={() => fetchOpportunityGrid(true)}
                  disabled={gridLoading || applyingTiers}
                  style={{ fontSize: "0.75rem", padding: "6px 12px" }}
                >
                  <RefreshCw size={13} className={gridLoading ? "animate-spin" : ""} />
                  <span>Réexécuter (Force)</span>
                </button>
                <button
                  onClick={() => setShowOpportunityModal(false)}
                  style={{
                    background: "none",
                    border: "none",
                    color: "var(--t3)",
                    cursor: "pointer",
                    padding: 6,
                    display: "inline-flex",
                    alignItems: "center",
                    justifyContent: "center",
                    borderRadius: "var(--r-sm)",
                  }}
                >
                  <X size={20} />
                </button>
              </div>
            </div>

            {/* Modal Body */}
            <div
              style={{
                padding: "24px",
                overflowY: "auto",
                flex: 1,
              }}
            >
              {gridLoading ? (
                <div
                  style={{
                    display: "flex",
                    flexDirection: "column",
                    alignItems: "center",
                    justifyContent: "center",
                    padding: "80px 20px",
                    gap: 16,
                  }}
                >
                  <RefreshCw size={32} className="animate-spin" style={{ color: "var(--primary)" }} />
                  <p style={{ fontSize: "0.85rem", fontWeight: 600, color: "var(--t1)" }}>
                    Calcul matriciel des 55 combinaisons en cours...
                  </p>
                  <p style={{ fontSize: "0.75rem", color: "var(--t3)" }}>
                    Inversion de covariance, décomposition quasi-diagonale HRP et calibration non-linéaire Sortino.
                  </p>
                </div>
              ) : gridData ? (
                <div>
                  {/* Summary Strip & CTA */}
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      flexWrap: "wrap",
                      gap: 16,
                      background: "var(--bg-inner)",
                      border: "1px solid var(--border)",
                      borderRadius: "var(--r-lg)",
                      padding: "16px 20px",
                      marginBottom: 24,
                    }}
                  >
                    <div style={{ display: "flex", alignItems: "center", gap: 24, flexWrap: "wrap" }}>
                      <div>
                        <div style={{ fontSize: "0.7rem", color: "var(--t3)", textTransform: "uppercase" }}>
                          Configurations Testées
                        </div>
                        <div style={{ fontSize: "1.2rem", fontWeight: 700, color: "var(--t1)", fontVariantNumeric: "tabular-nums" }}>
                          {gridData.total_tested || 55}
                        </div>
                      </div>
                      <div style={{ borderLeft: "1px solid var(--border)", paddingLeft: 20 }}>
                        <div style={{ fontSize: "0.7rem", color: "var(--t3)", textTransform: "uppercase" }}>
                          Conformes au Mandat
                        </div>
                        <div style={{ fontSize: "1.2rem", fontWeight: 700, color: "var(--green)", fontVariantNumeric: "tabular-nums" }}>
                          {gridData.compliant_count || 33} <span style={{ fontSize: "0.75rem", fontWeight: 500, color: "var(--t3)" }}>/ {gridData.total_tested || 55}</span>
                        </div>
                      </div>
                      <div style={{ borderLeft: "1px solid var(--border)", paddingLeft: 20 }}>
                        <div style={{ fontSize: "0.7rem", color: "var(--t3)", textTransform: "uppercase" }}>
                          Paliers Calibrés
                        </div>
                        <div style={{ fontSize: "1.2rem", fontWeight: 700, color: "var(--primary)", fontVariantNumeric: "tabular-nums" }}>
                          5 Niveaux
                        </div>
                      </div>
                      <div style={{ borderLeft: "1px solid var(--border)", paddingLeft: 20 }}>
                        <div style={{ fontSize: "0.7rem", color: "var(--t3)", textTransform: "uppercase" }}>
                          Corridor Cible Modéré
                        </div>
                        <div style={{ fontSize: "1.2rem", fontWeight: 700, color: "var(--t1)", fontVariantNumeric: "tabular-nums" }}>
                          10% - 15%
                        </div>
                      </div>
                    </div>

                    <button
                      className="btn-primary"
                      onClick={() => handleApplyIdealPortfolios()}
                      disabled={applyingTiers}
                      style={{
                        padding: "8px 18px",
                        fontSize: "0.8rem",
                        display: "inline-flex",
                        alignItems: "center",
                        gap: 8,
                      }}
                    >
                      <Sparkles size={14} className={applyingTiers ? "animate-spin" : ""} />
                      <span>{applyingTiers ? "Synchronisation en cours..." : "Appliquer les 5 Portefeuilles au Terminal"}</span>
                    </button>
                  </div>

                  {/* 5 Calibrated Risk Tiers */}
                  <div style={{ marginBottom: 32 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 14 }}>
                      <Award size={16} style={{ color: "var(--primary)" }} />
                      <h4 style={{ fontSize: "0.82rem", fontWeight: 700, color: "var(--t1)", textTransform: "uppercase", letterSpacing: "0.04em" }}>
                        Les 5 Champions Calibrés par Palier de Risque
                      </h4>
                    </div>

                    <div
                      style={{
                        display: "grid",
                        gridTemplateColumns: "repeat(auto-fit, minmax(230px, 1fr))",
                        gap: 14,
                      }}
                    >
                      {Object.entries(gridData.ideal_portfolios || {}).map(([key, tier]: [string, any]) => {
                        const isBalancedTarget = tier.tier_code === "PF_TIER_3_BALANCED_OPTIMAL";
                        const pf = tier.portfolio;
                        return (
                          <div
                            key={key}
                            style={{
                              background: "var(--bg-card)",
                              border: isBalancedTarget ? "2px solid var(--primary)" : "1px solid var(--border)",
                              borderRadius: "var(--r-xl)",
                              padding: "16px",
                              display: "flex",
                              flexDirection: "column",
                              justifyContent: "space-between",
                              position: "relative",
                              boxShadow: isBalancedTarget ? "0 4px 20px -2px rgba(0, 74, 198, 0.25)" : "none",
                            }}
                          >
                            <div>
                              {isBalancedTarget && (
                                <span
                                  style={{
                                    position: "absolute",
                                    top: -10,
                                    right: 12,
                                    background: "var(--primary)",
                                    color: "#fff",
                                    fontSize: "0.6rem",
                                    fontWeight: 700,
                                    padding: "2px 8px",
                                    borderRadius: "var(--r-sm)",
                                    letterSpacing: "0.05em",
                                    textTransform: "uppercase",
                                  }}
                                >
                                  Cible Idéale
                                </span>
                              )}

                              <div style={{ fontSize: "0.68rem", fontWeight: 700, color: "var(--primary)", textTransform: "uppercase" }}>
                                Niveau {tier.tier_number} · {tier.risk_profile}
                              </div>
                              <h5 style={{ fontSize: "0.85rem", fontWeight: 700, color: "var(--t1)", margin: "4px 0 8px 0" }}>
                                {tier.tier_code.replace("PF_", "").replace(/_/g, " ")}
                              </h5>

                              <div style={{ fontSize: "0.7rem", color: "var(--t3)", marginBottom: 12, minHeight: 38 }}>
                                {tier.description}
                              </div>

                              <div
                                style={{
                                  background: "var(--bg-inner)",
                                  border: "1px solid var(--border)",
                                  borderRadius: "var(--r-md)",
                                  padding: "10px 12px",
                                  fontSize: "0.74rem",
                                  marginBottom: 12,
                                }}
                              >
                                <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 5 }}>
                                  <span style={{ color: "var(--t3)" }}>Méthode :</span>
                                  <span style={{ fontWeight: 600, color: "var(--t1)" }}>{pf.algorithm_label}</span>
                                </div>
                                <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 5 }}>
                                  <span style={{ color: "var(--t3)" }}>Volatilité :</span>
                                  <span style={{ fontWeight: 700, color: "var(--green)", fontVariantNumeric: "tabular-nums" }}>
                                    {pf.metrics.volatility.toFixed(2)}%
                                  </span>
                                </div>
                                <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 5 }}>
                                  <span style={{ color: "var(--t3)" }}>CAGR :</span>
                                  <span style={{ fontWeight: 700, color: isBalancedTarget ? "var(--primary)" : "var(--t1)", fontVariantNumeric: "tabular-nums" }}>
                                    +{pf.metrics.cagr.toFixed(2)}%
                                  </span>
                                </div>
                                <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 5 }}>
                                  <span style={{ color: "var(--t3)" }}>Sharpe :</span>
                                  <span style={{ fontWeight: 700, color: "var(--primary)", fontVariantNumeric: "tabular-nums" }}>
                                    {pf.metrics.sharpe.toFixed(2)}
                                  </span>
                                </div>
                                <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 5 }}>
                                  <span style={{ color: "var(--t3)" }}>Sortino :</span>
                                  <span style={{ fontWeight: 600, color: "var(--t1)", fontVariantNumeric: "tabular-nums" }}>
                                    {pf.metrics.sortino.toFixed(2)}
                                  </span>
                                </div>
                                <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 5 }}>
                                  <span style={{ color: "var(--t3)" }}>Fondations :</span>
                                  <span style={{ fontWeight: 600, color: "var(--green)", fontVariantNumeric: "tabular-nums" }}>
                                    {pf.foundations_pct.toFixed(1)}% (≥30%)
                                  </span>
                                </div>
                                <div style={{ display: "flex", justifyContent: "space-between" }}>
                                  <span style={{ color: "var(--t3)" }}>International :</span>
                                  <span style={{ fontWeight: 600, color: "var(--green)", fontVariantNumeric: "tabular-nums" }}>
                                    {pf.international_pct.toFixed(1)}% (≥20%)
                                  </span>
                                </div>
                              </div>
                            </div>

                            <button
                              className="btn-secondary"
                              onClick={() => handleApplyIdealPortfolios([tier.tier_code])}
                              disabled={applyingTiers}
                              style={{
                                width: "100%",
                                fontSize: "0.72rem",
                                padding: "6px 10px",
                                justifyContent: "center",
                                fontWeight: 600,
                              }}
                            >
                              Appliquer ce Palier
                            </button>
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  {/* All 55 Tested Configurations Matrix Table */}
                  <div>
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        flexWrap: "wrap",
                        gap: 12,
                        marginBottom: 12,
                      }}
                    >
                      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                        <SlidersHorizontal size={14} style={{ color: "var(--primary)" }} />
                        <h4 style={{ fontSize: "0.82rem", fontWeight: 700, color: "var(--t1)", textTransform: "uppercase", letterSpacing: "0.04em" }}>
                          Grille d'Exploration des 55 Combinaisons
                        </h4>
                      </div>

                      {/* Filters */}
                      <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                        <select
                          value={gridPresetFilter}
                          onChange={(e) => setGridPresetFilter(e.target.value)}
                          style={{
                            background: "var(--bg-inner)",
                            border: "1px solid var(--border)",
                            borderRadius: "var(--r-md)",
                            color: "var(--t1)",
                            fontSize: "0.72rem",
                            padding: "4px 8px",
                          }}
                        >
                          <option value="all">Tous les Univers (5)</option>
                          <option value="QUALITY_COMPOUNDER">Quality Compounder (16)</option>
                          <option value="LOW_VOL_DEFENSIVE">Low Vol Defensive (14)</option>
                          <option value="ASYMMETRIC_ALPHA">Asymmetric Alpha (16)</option>
                          <option value="MULTI_SECTOR_GARP">Multi-Sector GARP (17)</option>
                          <option value="BROAD_DIVERSIFIED_18">Broad Diversified (18)</option>
                        </select>

                        <select
                          value={gridAlgoFilter}
                          onChange={(e) => setGridAlgoFilter(e.target.value)}
                          style={{
                            background: "var(--bg-inner)",
                            border: "1px solid var(--border)",
                            borderRadius: "var(--r-md)",
                            color: "var(--t1)",
                            fontSize: "0.72rem",
                            padding: "4px 8px",
                          }}
                        >
                          <option value="all">Tous les Algorithmes (11)</option>
                          <option value="HRP">HRP (Hiérarchique)</option>
                          <option value="MinVol">MinVol (Variance Minimale)</option>
                          <option value="Max_Sharpe">Max Sharpe</option>
                          <option value="Max_Sortino">Max Sortino</option>
                          <option value="MeanVar">Markowitz (Mean-Variance)</option>
                          <option value="Inverse_Vol">Inverse Volatilité</option>
                          <option value="EqualWeights">Équipondéré</option>
                        </select>

                        <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: "0.72rem", color: "var(--t2)", cursor: "pointer" }}>
                          <input
                            type="checkbox"
                            checked={gridCompliantOnly}
                            onChange={(e) => setGridCompliantOnly(e.target.checked)}
                          />
                          <span>Conformes au mandat uniquement</span>
                        </label>
                      </div>
                    </div>

                    {/* Table */}
                    <div
                      style={{
                        background: "var(--bg-inner)",
                        border: "1px solid var(--border)",
                        borderRadius: "var(--r-lg)",
                        overflow: "hidden",
                      }}
                    >
                      <div style={{ maxHeight: 380, overflowY: "auto" }}>
                        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.74rem" }}>
                          <thead>
                            <tr style={{ background: "var(--bg-card)", borderBottom: "1px solid var(--border)", textAlign: "left", color: "var(--t3)" }}>
                              <th style={{ padding: "10px 14px" }}>Univers</th>
                              <th style={{ padding: "10px 14px" }}>Algorithme</th>
                              <th style={{ padding: "10px 14px", textAlign: "center" }}>Lignes</th>
                              <th style={{ padding: "10px 14px", textAlign: "right" }}>Fondations (%)</th>
                              <th style={{ padding: "10px 14px", textAlign: "right" }}>Intl (%)</th>
                              <th style={{ padding: "10px 14px", textAlign: "right" }}>Volatilité (%)</th>
                              <th style={{ padding: "10px 14px", textAlign: "right" }}>CAGR (%)</th>
                              <th style={{ padding: "10px 14px", textAlign: "right" }}>Sharpe</th>
                              <th style={{ padding: "10px 14px", textAlign: "right" }}>Sortino</th>
                              <th style={{ padding: "10px 14px", textAlign: "center" }}>Statut Mandat</th>
                            </tr>
                          </thead>
                          <tbody>
                            {gridData.all_opportunities
                              ?.filter((opp: any) => {
                                if (gridPresetFilter !== "all" && opp.preset_name !== gridPresetFilter) return false;
                                if (gridAlgoFilter !== "all" && !opp.algorithm_name.startsWith(gridAlgoFilter)) return false;
                                if (gridCompliantOnly && !opp.mandate_compliant) return false;
                                return true;
                              })
                              .map((opp: any, idx: number) => {
                                return (
                                  <tr
                                    key={opp.config_id || idx}
                                    style={{
                                      borderBottom: "1px solid var(--border)",
                                      background: idx % 2 === 0 ? "transparent" : "rgba(255, 255, 255, 0.015)",
                                    }}
                                  >
                                    <td style={{ padding: "8px 14px", fontWeight: 600, color: "var(--t1)" }}>
                                      {opp.preset_label}
                                    </td>
                                    <td style={{ padding: "8px 14px", color: "var(--t2)" }}>
                                      {opp.algorithm_label}
                                    </td>
                                    <td style={{ padding: "8px 14px", textAlign: "center", fontVariantNumeric: "tabular-nums" }}>
                                      {opp.n_assets}
                                    </td>
                                    <td style={{ padding: "8px 14px", textAlign: "right", fontVariantNumeric: "tabular-nums", color: opp.foundations_pct >= 30 ? "var(--green)" : "var(--red)" }}>
                                      {opp.foundations_pct.toFixed(1)}%
                                    </td>
                                    <td style={{ padding: "8px 14px", textAlign: "right", fontVariantNumeric: "tabular-nums", color: opp.international_pct >= 20 ? "var(--green)" : "var(--red)" }}>
                                      {opp.international_pct.toFixed(1)}%
                                    </td>
                                    <td style={{ padding: "8px 14px", textAlign: "right", fontVariantNumeric: "tabular-nums", color: "var(--t1)", fontWeight: 600 }}>
                                      {opp.metrics.volatility.toFixed(2)}%
                                    </td>
                                    <td style={{ padding: "8px 14px", textAlign: "right", fontVariantNumeric: "tabular-nums", color: opp.metrics.cagr >= 10 && opp.metrics.cagr <= 15 ? "var(--primary)" : "var(--t1)", fontWeight: 700 }}>
                                      +{opp.metrics.cagr.toFixed(2)}%
                                    </td>
                                    <td style={{ padding: "8px 14px", textAlign: "right", fontVariantNumeric: "tabular-nums", color: "var(--primary)", fontWeight: 600 }}>
                                      {opp.metrics.sharpe.toFixed(2)}
                                    </td>
                                    <td style={{ padding: "8px 14px", textAlign: "right", fontVariantNumeric: "tabular-nums", color: "var(--t2)" }}>
                                      {opp.metrics.sortino.toFixed(2)}
                                    </td>
                                    <td style={{ padding: "8px 14px", textAlign: "center" }}>
                                      {opp.mandate_compliant ? (
                                        <span
                                          style={{
                                            fontSize: "0.65rem",
                                            fontWeight: 700,
                                            padding: "2px 8px",
                                            borderRadius: "var(--r-sm)",
                                            background: "rgba(22, 163, 74, 0.12)",
                                            color: "var(--green)",
                                            border: "1px solid rgba(22, 163, 74, 0.25)",
                                          }}
                                        >
                                          Conforme
                                        </span>
                                      ) : (
                                        <span
                                          style={{
                                            fontSize: "0.65rem",
                                            fontWeight: 700,
                                            padding: "2px 8px",
                                            borderRadius: "var(--r-sm)",
                                            background: "rgba(220, 38, 38, 0.12)",
                                            color: "var(--red)",
                                            border: "1px solid rgba(220, 38, 38, 0.25)",
                                          }}
                                        >
                                          Non-conforme
                                        </span>
                                      )}
                                    </td>
                                  </tr>
                                );
                              })}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  </div>
                </div>
              ) : null}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
