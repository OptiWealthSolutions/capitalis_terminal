"use client";

import { useEffect, useState, useMemo } from "react";
import {
  Compass, ShieldAlert, Target, TrendingUp, TrendingDown,
  Clock, CheckCircle2, AlertTriangle, ArrowUpRight, DollarSign,
  Percent, RefreshCw, Copy, Layers, Filter, Eye, X, Wallet,
  ShieldCheck, Zap, Info, ChevronRight, BarChart2, Edit3, Save,
  Sliders, Play,
} from "lucide-react";
import { get, post, errMsg } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { useTheme } from "@/lib/theme";
import TickerLogo from "@/components/ui/TickerLogo";
import toast from "react-hot-toast";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------
interface PositionItem {
  id?: string;
  ticker: string;
  shares: number;
  entry_price: number;
  entry_date?: string;
  is_entered?: boolean;
  notes?: string;
  weight?: number;
}

interface PortfolioMeta {
  id: string;
  name: string;
  positions: PositionItem[];
  capital?: number;
  tickers?: string[];
  weights?: number[];
}

interface AssetIndicators {
  atr_14: number;
  atr_pct: number;
  sma_20: number;
  sma_50: number;
  sma_200: number;
  rsi_14: number;
  ath_period: number;
  dist_ath_pct: number;
}

interface AssetStopsTargets {
  chandelier_stop: number;
  dist_to_stop_pct: number;
  is_stop_triggered: boolean;
  target_palier_1: number;
  target_palier_2: number;
  is_target_1_hit: boolean;
  is_target_2_hit: boolean;
}

interface AssetTranches {
  tranche_1_shares: number;
  tranche_1_budget: number;
  tranche_2_shares: number;
  tranche_2_limit_price: number;
  tranche_2_dist_pct: number;
  is_in_buy_zone: boolean;
  anti_martingale_warning: boolean;
}

interface OrderTicket {
  order_action: string;
  order_type: string;
  shares_to_execute: number;
  price_target: number;
  estimated_amount_eur: number;
  time_in_force: string;
  stop_loss_initial: number;
  order_instruction: string;
  detailed_rationale: string;
}

interface AssetAction {
  code: string;
  badge: "danger" | "warning" | "success" | "caution" | "info" | "neutral";
  title: string;
  description: string;
}

interface AssetRoadmapItem {
  ticker: string;
  is_entered: boolean;
  status_text: string;
  entry_date: string;
  notes: string;
  shares: number;
  entry_price: number;
  current_price: number;
  cost_eur: number;
  market_value_eur: number;
  pnl_eur: number;
  pnl_pct: number;
  target_budget_eur: number;
  target_weight_pct?: number;
  indicators: AssetIndicators;
  stops_and_targets: AssetStopsTargets;
  tranches: AssetTranches;
  liquidity: {
    priority: "HAUTE" | "MOYENNE" | "FAIBLE";
    reason: string;
  };
  action: AssetAction;
  order_ticket: OrderTicket;
}

interface CrashReserveData {
  target_cash_eur: number;
  invested_target_eur: number;
  cash_reserve_pct: number;
  support_monetaire: string;
  taux_sans_risque_pct: number;
  interets_annuels_estimes_eur: number;
  sp500_current: number;
  sp500_drawdown_pct: number;
  vix_current: number;
  tranche_1_trigger: boolean;
  tranche_2_trigger: boolean;
  deployable_cash_today_eur: number;
  crash_action_text: string;
  status_badge: string;
}

interface RoadmapResponse {
  total_capital: number;
  invested_capital: number;
  current_market_value: number;
  cash_reserve: CrashReserveData;
  summary: {
    total_assets: number;
    positions_entered: number;
    positions_awaiting_launch: number;
    actions_required_today: number;
    stop_loss_warnings: number;
    buy_opportunities_tranche_2: number;
  };
  assets: AssetRoadmapItem[];
}

// ---------------------------------------------------------------------------
// Formatters
// ---------------------------------------------------------------------------
function fmtEur(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return new Intl.NumberFormat("fr-FR", {
    style: "currency",
    currency: "EUR",
    maximumFractionDigits: 2,
  }).format(v);
}

function fmtPct(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${v >= 0 ? "+" : ""}${v.toFixed(digits)}%`;
}

// ---------------------------------------------------------------------------
// Road Map Page Component
// ---------------------------------------------------------------------------
export default function RoadMapPage() {
  const { t } = useI18n();
  const { theme } = useTheme();
  const isDark = theme === "dark";

  // State
  const [portfolios, setPortfolios] = useState<PortfolioMeta[]>([]);
  const [activePfId, setActivePfId] = useState<string>("");
  const [data, setData] = useState<RoadmapResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  // Filters & detail modal
  const [filterMode, setFilterMode] = useState<"ALL" | "LAUNCH_PLAN" | "ACTIONS_REQUIRED" | "STOP_WARNINGS" | "BUY_TRANCHE_2" | "ACTIVE">("ALL");
  const [dcaFilter, setDcaFilter] = useState<"ALL" | "TODAY_ONLY" | "COMPLETED">("ALL");
  const [selectedAsset, setSelectedAsset] = useState<AssetRoadmapItem | null>(null);

  // Entry Points Editor Modal
  const [editModalOpen, setEditModalOpen] = useState<boolean>(false);
  const [editPositions, setEditPositions] = useState<PositionItem[]>([]);
  const [savingEntries, setSavingEntries] = useState<boolean>(false);

  // Single line quick entry modal
  const [quickEntryAsset, setQuickEntryAsset] = useState<AssetRoadmapItem | null>(null);
  const [singlePrice, setSinglePrice] = useState<number>(0);
  const [singleDate, setSingleDate] = useState<string>(new Date().toISOString().slice(0, 10));
  const [singleShares, setSingleShares] = useState<number>(0);
  const [singleNotes, setSingleNotes] = useState<string>("Tranche 1 exécutée");

  // 1. Fetch available portfolios
  const loadPortfolios = () => {
    Promise.all([
      get<any[]>("/portfolio/tracker").catch(() => []),
      get<any[]>("/portfolio/saved").catch(() => []),
    ]).then(([trackerPfs, savedPfs]) => {
      const list: PortfolioMeta[] = [];

      trackerPfs.forEach((p: any) => {
        list.push({
          id: p.id,
          name: p.name,
          positions: (p.positions || []).map((pos: any) => ({
            ...pos,
            weight: typeof pos.weight === "number" ? pos.weight : undefined,
          })),
          capital: p.capital,
          tickers: p.tickers,
          weights: p.weights,
        });
      });

      savedPfs.forEach((p: any) => {
        if (!list.some((existing) => existing.id === p.id || existing.name === p.name)) {
          let posList: PositionItem[] = [];
          if (p.tickers && p.weights) {
            posList = p.tickers.map((sym: string, i: number) => ({
              ticker: sym,
              shares: 0,
              entry_price: 0,
              is_entered: false,
              weight: p.weights[i],
            }));
          }
          list.push({
            id: p.id || p.name,
            name: p.name,
            positions: posList,
            capital: p.capital,
            tickers: p.tickers,
            weights: p.weights,
          });
        }
      });

      setPortfolios(list);
      if (list.length > 0 && !activePfId) {
        const preferred =
          list.find((p) => p.name === "PF_COMB_4_MAXSHARPE_ASYMMETRIC_SORTINO") ||
          list.find((p) => p.name === "PF_2_low_RISK") ||
          list.find((p) => p.name === "PF_1_low_RISK_&_DIversification") ||
          list[0];
        setActivePfId(preferred.id);
      }
    });
  };

  useEffect(() => {
    loadPortfolios();
  }, []);

  // 2. Fetch Road Map data whenever active portfolio changes
  const fetchRoadmap = async () => {
    if (!activePfId) return;
    setLoading(true);
    setError(null);

    const active = portfolios.find((p) => p.id === activePfId);

    try {
      const payload: any = {
        portfolio_id: activePfId,
        total_capital: active?.capital || 20000.0,
        cash_reserve_pct: 10.0,
      };
      if (active?.positions && active.positions.length > 0) {
        payload.positions = active.positions;
      }
      if (active?.weights && active.weights.length > 0) {
        payload.weights = active.weights;
      }

      const res = await post<RoadmapResponse>("/portfolio/roadmap", payload);
      setData(res);
    } catch (err: any) {
      console.error("[RoadMap] Error fetching:", err);
      setError(errMsg(err?.response?.data?.detail) || "Échec de l'extraction des données pour la Road Map.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchRoadmap();
  }, [activePfId]);

  const activePf = useMemo(() => portfolios.find((p) => p.id === activePfId) || null, [portfolios, activePfId]);

  // Filtered asset rows
  const filteredAssets = useMemo(() => {
    if (!data?.assets) return [];
    if (filterMode === "ALL") return data.assets;
    if (filterMode === "LAUNCH_PLAN") {
      return data.assets.filter((a) => !a.is_entered);
    }
    if (filterMode === "ACTIVE") {
      return data.assets.filter((a) => a.is_entered);
    }
    if (filterMode === "ACTIONS_REQUIRED") {
      return data.assets.filter((a) =>
        ["PRE_LAUNCH_BUY", "STOP_LOSS", "THESIS_EXIT", "TAKE_PROFIT_1", "TAKE_PROFIT_2", "BUY_TRANCHE_2"].includes(a.action.code)
      );
    }
    if (filterMode === "STOP_WARNINGS") {
      return data.assets.filter((a) => a.stops_and_targets.dist_to_stop_pct < 4.0 || a.stops_and_targets.is_stop_triggered);
    }
    if (filterMode === "BUY_TRANCHE_2") {
      return data.assets.filter((a) => a.tranches.is_in_buy_zone);
    }
    return data.assets;
  }, [data?.assets, filterMode]);

  // ── DCA & TRANCHE EXECUTION SCHEDULE CALCULATION ──
  const dcaData = useMemo(() => {
    if (!data?.assets) {
      return {
        rows: [],
        totalBudget: 0,
        totalAlreadyInvested: 0,
        totalRemaining: 0,
        totalTodayAmount: 0,
        progressGlobalPct: 0,
      };
    }

    let totalBudget = 0;
    let totalAlreadyInvested = 0;
    let totalRemaining = 0;
    let totalTodayAmount = 0;

    const rows = data.assets.map((asset) => {
      const targetBudget = asset.target_budget_eur || 0;
      const isEntered = Boolean(asset.is_entered && asset.shares > 0 && asset.entry_price > 0);
      const alreadyInvested = isEntered ? (asset.cost_eur > 0 ? asset.cost_eur : asset.shares * asset.entry_price) : 0;
      const sharesRealized = isEntered ? asset.shares : 0;
      const entryPriceRealized = isEntered ? asset.entry_price : 0;

      const remainingBudget = Math.max(0, targetBudget - alreadyInvested);
      const progressPct = targetBudget > 0 ? Math.min(100, Math.round((alreadyInvested / targetBudget) * 100)) : 0;

      let todayAmount = 0;
      let todayShares = 0;
      let todayPriceTarget = asset.current_price;
      let phaseLabel = "";
      let badgeTone: "success" | "warning" | "caution" | "info" | "neutral" = "neutral";
      let rationale = "";

      if (!isEntered) {
        // Line not yet initiated: Tranche 1 (33% of target budget)
        const tr1Budget = asset.tranches?.tranche_1_budget > 0 ? asset.tranches.tranche_1_budget : targetBudget * 0.33;
        todayAmount = Math.min(remainingBudget, tr1Budget);
        todayShares = asset.order_ticket?.shares_to_execute > 0
          ? asset.order_ticket.shares_to_execute
          : (asset.current_price > 0 ? Math.max(1, Math.round(todayAmount / asset.current_price)) : 0);
        todayPriceTarget = asset.order_ticket?.price_target || asset.current_price;
        phaseLabel = "Tranche 1 (Ancrage 33%)";
        badgeTone = "success";
        rationale = `Achat d'ancrage initial (${fmtEur(todayAmount)}) au cours actuel pour initialiser la ligne.`;
      } else if (remainingBudget <= 5 || alreadyInvested >= targetBudget * 0.98) {
        // Line fully allocated
        todayAmount = 0;
        todayShares = 0;
        phaseLabel = "Budget 100% Déployé";
        badgeTone = "neutral";
        rationale = `Ligne complète (${fmtEur(alreadyInvested)} investis). Aucun achat supplémentaire requis.`;
      } else {
        // Partially allocated line: check pullback buy zone or regular DCA tranche
        if (asset.tranches?.is_in_buy_zone || asset.action?.code === "BUY_TRANCHE_2") {
          todayAmount = Math.min(remainingBudget, targetBudget * 0.33);
          todayPriceTarget = asset.tranches?.tranche_2_limit_price || asset.current_price;
          todayShares = asset.tranches?.tranche_2_shares > 0
            ? asset.tranches.tranche_2_shares
            : (todayPriceTarget > 0 ? Math.max(1, Math.round(todayAmount / todayPriceTarget)) : 0);
          phaseLabel = "Tranche 2 (Renfort Repli)";
          badgeTone = "success";
          rationale = `Zone de repli atteinte (-0.8x ATR) : achat limite de renfort à ${fmtEur(todayPriceTarget)}.`;
        } else if (asset.tranches?.anti_martingale_warning) {
          todayAmount = 0;
          todayShares = 0;
          phaseLabel = "Renfort Bloqué (>1.5 ATR)";
          badgeTone = "caution";
          rationale = `Perte supérieure à 1.5 ATR. Moyennage à la baisse interdit par la règle de risque.`;
        } else {
          const nextTrancheBudget = Math.min(remainingBudget, targetBudget * 0.33);
          todayAmount = nextTrancheBudget;
          todayPriceTarget = asset.current_price;
          todayShares = asset.current_price > 0 ? Math.max(1, Math.round(todayAmount / asset.current_price)) : 0;
          phaseLabel = "DCA Programmé (Tranche Suivante)";
          badgeTone = "info";
          rationale = `Accumulation échelonnée : ${fmtEur(todayAmount)} restant à déployer (${fmtPct(progressPct)} fait).`;
        }
      }

      totalBudget += targetBudget;
      totalAlreadyInvested += alreadyInvested;
      totalRemaining += remainingBudget;
      totalTodayAmount += todayAmount;

      return {
        ticker: asset.ticker,
        asset,
        targetBudget,
        weightPct: typeof asset.target_weight_pct === "number" && asset.target_weight_pct > 0
          ? asset.target_weight_pct
          : (data.invested_capital > 0 ? (targetBudget / data.invested_capital) * 100 : 0),
        alreadyInvested,
        sharesRealized,
        entryPriceRealized,
        progressPct,
        remainingBudget,
        todayAmount,
        todayShares,
        todayPriceTarget,
        phaseLabel,
        badgeTone,
        rationale,
      };
    });

    const progressGlobalPct = totalBudget > 0 ? Math.round((totalAlreadyInvested / totalBudget) * 100) : 0;

    return {
      rows,
      totalBudget,
      totalAlreadyInvested,
      totalRemaining,
      totalTodayAmount,
      progressGlobalPct,
    };
  }, [data?.assets, data?.invested_capital]);

  const filteredDcaRows = useMemo(() => {
    if (dcaFilter === "ALL") return dcaData.rows;
    if (dcaFilter === "TODAY_ONLY") return dcaData.rows.filter((r) => r.todayAmount > 0);
    if (dcaFilter === "COMPLETED") return dcaData.rows.filter((r) => r.remainingBudget <= 5);
    return dcaData.rows;
  }, [dcaData.rows, dcaFilter]);

  const handleCopyAllDcaOrders = () => {
    const orders = dcaData.rows.filter((r) => r.todayAmount > 0);
    if (orders.length === 0) {
      toast.error("Aucun ordre à exécuter aujourd'hui.");
      return;
    }
    let text = `PLAN DCA DU JOUR — CAPITALIS V2 (${new Date().toISOString().slice(0, 10)})\n`;
    text += `Montant Total du Jour : ${fmtEur(dcaData.totalTodayAmount)} (${orders.length} ordres)\n\n`;
    orders.forEach((r, idx) => {
      text += `${idx + 1}. ACHAT ${r.ticker} : ${r.todayShares} actions @ ${fmtEur(r.todayPriceTarget)} (Montant : ${fmtEur(r.todayAmount)}) — ${r.phaseLabel}\n`;
    });
    navigator.clipboard.writeText(text);
    toast.success(`Plan DCA copié (${orders.length} ordres, ${fmtEur(dcaData.totalTodayAmount)}) !`);
  };

  // Open Global Entry Points Editor
  const handleOpenEditModal = () => {
    if (!data?.assets || !activePf) return;
    const editableList: PositionItem[] = data.assets.map((a) => {
      const origPos = activePf?.positions.find((p) => p.ticker === a.ticker);
      const w = origPos?.weight ?? (typeof a.target_weight_pct === "number" ? a.target_weight_pct / 100 : undefined);
      return {
        ticker: a.ticker,
        shares: a.shares,
        entry_price: a.entry_price,
        entry_date: a.entry_date || new Date().toISOString().slice(0, 10),
        is_entered: a.is_entered,
        notes: a.notes || "",
        weight: w,
      };
    });
    setEditPositions(editableList);
    setEditModalOpen(true);
  };

  // Save all entry points to local SQLite
  const handleSaveEntryPoints = async () => {
    if (!activePf) return;
    setSavingEntries(true);
    try {
      await post("/portfolio/roadmap/entry-points", {
        portfolio_id: activePf.id,
        portfolio_name: activePf.name,
        positions: editPositions,
      });
      toast.success("Points d'entrée enregistrés localement avec succès !");
      setEditModalOpen(false);
      // Reload portfolios and roadmap
      loadPortfolios();
      await fetchRoadmap();
    } catch (err: any) {
      console.error("[RoadMap] Save entries error:", err);
      toast.error(errMsg(err?.response?.data?.detail) || "Échec de l'enregistrement des points d'entrée.");
    } finally {
      setSavingEntries(false);
    }
  };

  // Save single position entry point
  const handleSaveSingleEntry = async () => {
    if (!quickEntryAsset || !activePf || !data) return;
    const updatedPositions = data.assets.map((a) => {
      const origPos = activePf?.positions.find((p) => p.ticker === a.ticker);
      const w = origPos?.weight ?? (typeof a.target_weight_pct === "number" ? a.target_weight_pct / 100 : undefined);
      if (a.ticker === quickEntryAsset.ticker) {
        return {
          ticker: a.ticker,
          entry_price: Number(singlePrice),
          entry_date: singleDate,
          shares: Number(singleShares),
          is_entered: Number(singleShares) > 0 && Number(singlePrice) > 0,
          notes: singleNotes,
          weight: w,
        };
      }
      return {
        ticker: a.ticker,
        entry_price: a.entry_price,
        entry_date: a.entry_date,
        shares: a.shares,
        is_entered: a.is_entered,
        notes: a.notes,
        weight: w,
      };
    });

    try {
      await post("/portfolio/roadmap/entry-points", {
        portfolio_id: activePf.id,
        portfolio_name: activePf.name,
        positions: updatedPositions,
      });
      toast.success(`Point d'entrée pour ${quickEntryAsset.ticker} enregistré !`);
      setQuickEntryAsset(null);
      loadPortfolios();
      await fetchRoadmap();
    } catch (err: any) {
      toast.error(errMsg(err?.response?.data?.detail) || "Erreur d'enregistrement.");
    }
  };

  // Export Daily Action Plan to clipboard
  const handleExportPlan = () => {
    if (!data || !activePf) return;
    const dateStr = new Date().toISOString().slice(0, 10);
    let md = `# CAPITALIS ROAD MAP — PLAN D'EXÉCUTION & ORDRES DU JOUR (${dateStr})\n`;
    md += `Portefeuille : ${activePf.name} | Capital Total : ${fmtEur(data.total_capital)}\n`;
    md += `Réserve Cash for Crash (10%) : ${fmtEur(data.cash_reserve.target_cash_eur)} sur ${data.cash_reserve.support_monetaire}\n`;
    md += `Statut Macro : S&P 500 (${data.cash_reserve.sp500_drawdown_pct}%), VIX (${data.cash_reserve.vix_current})\n`;
    md += `Directive Réserve : ${data.cash_reserve.crash_action_text}\n\n`;
    md += `## CARNET D'ORDRES DÉTAILLÉ DU JOUR :\n\n`;

    data.assets.forEach((a) => {
      const ot = a.order_ticket;
      md += `### ${a.ticker} (${a.is_entered ? "Position Active" : "Plan de Lancement"})\n`;
      md += `- **Action** : ${a.action.title}\n`;
      md += `- **Ordre Conseillé** : ${ot.order_type} (${ot.order_action})\n`;
      md += `- **Quantité & Montant** : ${ot.shares_to_execute} actions @ ${fmtEur(ot.price_target)} (Total : ${fmtEur(ot.estimated_amount_eur)})\n`;
      md += `- **Stop Chandelier** : ${fmtEur(a.stops_and_targets.chandelier_stop)} (Marge : ${fmtPct(a.stops_and_targets.dist_to_stop_pct)})\n`;
      md += `- **Instruction Broker** : \`${ot.order_instruction}\`\n`;
      md += `- **Justification Quant** : ${ot.detailed_rationale}\n\n`;
    });

    navigator.clipboard.writeText(md);
    toast.success("Carnet d'ordres complet copié dans le presse-papier !");
  };

  return (
    <div className="fade-in" style={{ padding: "28px 32px", maxWidth: 1600, margin: "0 auto" }}>
      {/* ── Header ── */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-end", flexWrap: "wrap", gap: 16, marginBottom: 24 }}>
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 4 }}>
            <span
              style={{
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                width: 26,
                height: 26,
                borderRadius: "var(--r-md)",
                background: "var(--orange-dim)",
                color: "var(--orange)",
              }}
            >
              <Compass size={16} />
            </span>
            <h1
              style={{
                fontFamily: "DM Sans, sans-serif",
                fontSize: "1.75rem",
                fontWeight: 700,
                color: "var(--t1)",
                letterSpacing: "-0.015em",
                lineHeight: 1.15,
              }}
            >
              Feuille de Route & Règles de Gestion (Road Map)
            </h1>
            <span
              style={{
                fontSize: "0.65rem",
                fontWeight: 700,
                padding: "2px 8px",
                borderRadius: "var(--r-sm)",
                background: data?.summary.positions_entered === 0 ? "rgba(234, 179, 8, 0.15)" : "rgba(34, 197, 94, 0.12)",
                color: data?.summary.positions_entered === 0 ? "#EAB308" : "var(--green)",
                border: `1px solid ${data?.summary.positions_entered === 0 ? "rgba(234, 179, 8, 0.3)" : "rgba(34, 197, 94, 0.25)"}`,
                textTransform: "uppercase",
                letterSpacing: "0.05em",
              }}
            >
              {data?.summary.positions_entered === 0 ? "Mode Lancement (Non Entré)" : "Mode Live Exécuté"}
            </span>
          </div>
          <p style={{ fontSize: "0.82rem", color: "var(--t3)" }}>
            Contrôle systématique des positions : réserve de cash, stops suiveurs Chandelier (ATR), paliers de take profit et protocoles d&apos;entrée.
          </p>
        </div>

        {/* ── Portfolio Selector & Quick Actions ── */}
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          {portfolios.length > 0 && (
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <span style={{ fontSize: "0.72rem", color: "var(--t3)", fontWeight: 600, textTransform: "uppercase" }}>
                Portefeuille :
              </span>
              <select
                aria-label="Sélectionner le portefeuille Road Map"
                value={activePfId}
                onChange={(e) => setActivePfId(e.target.value)}
                style={{
                  padding: "6px 12px",
                  fontSize: "0.78rem",
                  fontWeight: 600,
                  borderRadius: "var(--r-md)",
                  border: "1px solid var(--orange-border)",
                  background: "var(--bg-card)",
                  color: "var(--orange)",
                  cursor: "pointer",
                  outline: "none",
                }}
              >
                {portfolios.map((p) => (
                  <option key={p.id} value={p.id} style={{ color: "var(--t1)", background: "var(--bg-card)" }}>
                    {p.name} ({p.positions.length} lignes)
                  </option>
                ))}
              </select>
            </div>
          )}

          {/* Bouton Gérer les Points d'Entrée */}
          <button
            onClick={handleOpenEditModal}
            className="btn-secondary"
            style={{ padding: "6px 12px", fontSize: "0.75rem", borderColor: "var(--orange-border)", color: "var(--orange)" }}
            title="Saisir ou ajuster vos prix, dates d'entrée et volumes"
          >
            <Edit3 size={13} />
            Mes Points d&apos;Entrée
          </button>

          <button
            onClick={fetchRoadmap}
            disabled={loading}
            className="btn-secondary"
            style={{ padding: "6px 12px", fontSize: "0.75rem" }}
            title="Rafraîchir les données de marché et directives du jour"
          >
            <RefreshCw size={13} className={loading ? "animate-spin" : ""} />
            {loading ? "Actualisation…" : "Actualiser"}
          </button>

          <button
            onClick={handleExportPlan}
            disabled={!data}
            className="btn-primary"
            style={{ padding: "6px 12px", fontSize: "0.75rem" }}
            title="Copier le carnet d'ordres détaillé du jour pour Interactive Brokers"
          >
            <Copy size={13} />
            Exporter Ordres IB
          </button>
        </div>
      </div>

      {error && (
        <div
          style={{
            padding: "14px 18px",
            background: "rgba(239, 68, 68, 0.1)",
            border: "1px solid rgba(239, 68, 68, 0.3)",
            borderRadius: "var(--r-lg)",
            color: "var(--red)",
            fontSize: "0.85rem",
            marginBottom: 20,
          }}
        >
          {error}
        </div>
      )}

      {/* ── BANNIÈRE DU CAPITAL CONSOLIDÉ & CASH FOR CRASH ── */}
      {data && (
        <div
          style={{
            background: "linear-gradient(180deg, var(--bg-card) 0%, var(--bg-surface) 100%)",
            border: "1px solid var(--card-border)",
            borderRadius: "var(--r-xl)",
            padding: "20px 24px",
            marginBottom: 24,
            boxShadow: "0 4px 20px rgba(0,0,0,0.15)",
          }}
        >
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 16, marginBottom: 16 }}>
            {/* Total Capital */}
            <div>
              <div style={{ fontSize: "0.62rem", color: "var(--t3)", fontWeight: 600, textTransform: "uppercase", letterSpacing: "0.06em", marginBottom: 4 }}>
                Capital Global Consolidé
              </div>
              <div style={{ fontFamily: "DM Sans, sans-serif", fontSize: "1.45rem", fontWeight: 700, color: "var(--t1)" }}>
                {fmtEur(data.total_capital)}
              </div>
              <div style={{ fontSize: "0.72rem", color: "var(--t3)", marginTop: 2 }}>
                {data.summary.positions_entered} lignes exécutées • {data.summary.positions_awaiting_launch} en attente de lancement
              </div>
            </div>

            {/* Invested Allocation */}
            <div>
              <div style={{ fontSize: "0.62rem", color: "var(--t3)", fontWeight: 600, textTransform: "uppercase", letterSpacing: "0.06em", marginBottom: 4 }}>
                Actifs Risqués Cible (90%)
              </div>
              <div style={{ fontFamily: "DM Sans, sans-serif", fontSize: "1.45rem", fontWeight: 700, color: "#60A5FA" }}>
                {fmtEur(data.cash_reserve.invested_target_eur)}
              </div>
              <div style={{ fontSize: "0.72rem", color: "var(--t3)", marginTop: 2 }}>
                Investi réel : <strong style={{ color: "var(--t1)" }}>{fmtEur(data.invested_capital)}</strong> ({fmtEur(data.current_market_value)} marché)
              </div>
            </div>

            {/* Cash for Crash Reserve */}
            <div>
              <div style={{ fontSize: "0.62rem", color: "var(--t3)", fontWeight: 600, textTransform: "uppercase", letterSpacing: "0.06em", marginBottom: 4 }}>
                Réserve Cash for Crash (10%)
              </div>
              <div style={{ fontFamily: "DM Sans, sans-serif", fontSize: "1.45rem", fontWeight: 700, color: "var(--orange)" }}>
                {fmtEur(data.cash_reserve.target_cash_eur)}
              </div>
              <div style={{ fontSize: "0.72rem", color: "var(--green)", marginTop: 2 }}>
                Support : {data.cash_reserve.support_monetaire} (~+{data.cash_reserve.interets_annuels_estimes_eur} €/an sans risque)
              </div>
            </div>

            {/* Deployable Cash Status */}
            <div>
              <div style={{ fontSize: "0.62rem", color: "var(--t3)", fontWeight: 600, textTransform: "uppercase", letterSpacing: "0.06em", marginBottom: 4 }}>
                Cash à Déployer Aujourd&apos;hui
              </div>
              <div
                style={{
                  fontFamily: "DM Sans, sans-serif",
                  fontSize: "1.45rem",
                  fontWeight: 700,
                  color: data.cash_reserve.deployable_cash_today_eur > 0 ? "var(--green)" : "var(--t3)",
                }}
              >
                {fmtEur(data.cash_reserve.deployable_cash_today_eur)}
              </div>
              <div style={{ fontSize: "0.72rem", color: "var(--t3)", marginTop: 2 }}>
                {data.cash_reserve.deployable_cash_today_eur > 0 ? "Alerte repli validée !" : "Aucun creux extrême à acheter"}
              </div>
            </div>
          </div>

          {/* ── Macro Radar / Cash Action Bar ── */}
          <div
            style={{
              padding: "12px 16px",
              background: data.cash_reserve.deployable_cash_today_eur > 0 ? "rgba(34, 197, 94, 0.12)" : "var(--bg-inner)",
              border: `1px solid ${data.cash_reserve.deployable_cash_today_eur > 0 ? "rgba(34, 197, 94, 0.3)" : "var(--card-border)"}`,
              borderRadius: "var(--r-lg)",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              flexWrap: "wrap",
              gap: 12,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
              <span
                style={{
                  padding: "4px 8px",
                  borderRadius: "var(--r-sm)",
                  fontSize: "0.68rem",
                  fontWeight: 700,
                  background: data.cash_reserve.deployable_cash_today_eur > 0 ? "var(--green)" : "var(--orange-dim)",
                  color: data.cash_reserve.deployable_cash_today_eur > 0 ? "#fff" : "var(--orange)",
                }}
              >
                {data.cash_reserve.status_badge}
              </span>
              <span style={{ fontSize: "0.78rem", color: "var(--t1)", fontWeight: 500 }}>
                {data.cash_reserve.crash_action_text}
              </span>
            </div>

            <div style={{ display: "flex", alignItems: "center", gap: 14, fontSize: "0.72rem", color: "var(--t3)" }}>
              <span>
                S&P 500 :{" "}
                <strong style={{ color: data.cash_reserve.sp500_drawdown_pct <= -10 ? "var(--red)" : "var(--t1)" }}>
                  {data.cash_reserve.sp500_drawdown_pct}%
                </strong>{" "}
                (52W High)
              </span>
              <span>
                VIX :{" "}
                <strong style={{ color: data.cash_reserve.vix_current >= 32 ? "var(--red)" : "var(--t1)" }}>
                  {data.cash_reserve.vix_current}
                </strong>
              </span>
              <span style={{ color: "var(--green)" }}>
                Rendement €STR : <strong>{data.cash_reserve.taux_sans_risque_pct}%</strong>
              </span>
            </div>
          </div>
        </div>
      )}

      {/* ── FILTER TABS & SUMMARY COUNTERS ── */}
      {data && (
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12, marginBottom: 16 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
            <button
              onClick={() => setFilterMode("ALL")}
              style={{
                padding: "6px 12px",
                fontSize: "0.75rem",
                borderRadius: "var(--r-md)",
                border: "1px solid",
                borderColor: filterMode === "ALL" ? "var(--orange)" : "var(--card-border)",
                background: filterMode === "ALL" ? "var(--orange-dim)" : "transparent",
                color: filterMode === "ALL" ? "var(--orange)" : "var(--t3)",
                fontWeight: filterMode === "ALL" ? 700 : 500,
                cursor: "pointer",
              }}
            >
              Toutes les Lignes ({data.summary.total_assets})
            </button>

            <button
              onClick={() => setFilterMode("LAUNCH_PLAN")}
              style={{
                padding: "6px 12px",
                fontSize: "0.75rem",
                borderRadius: "var(--r-md)",
                border: "1px solid",
                borderColor: filterMode === "LAUNCH_PLAN" ? "#EAB308" : "var(--card-border)",
                background: filterMode === "LAUNCH_PLAN" ? "rgba(234, 179, 8, 0.15)" : "transparent",
                color: filterMode === "LAUNCH_PLAN" ? "#EAB308" : "var(--t3)",
                fontWeight: filterMode === "LAUNCH_PLAN" ? 700 : 500,
                cursor: "pointer",
                display: "flex",
                alignItems: "center",
                gap: 5,
              }}
            >
              <Play size={12} />
              Plan de Lancement ({data.summary.positions_awaiting_launch})
            </button>

            <button
              onClick={() => setFilterMode("ACTIONS_REQUIRED")}
              style={{
                padding: "6px 12px",
                fontSize: "0.75rem",
                borderRadius: "var(--r-md)",
                border: "1px solid",
                borderColor: filterMode === "ACTIONS_REQUIRED" ? "var(--red)" : "var(--card-border)",
                background: filterMode === "ACTIONS_REQUIRED" ? "rgba(239, 68, 68, 0.15)" : "transparent",
                color: filterMode === "ACTIONS_REQUIRED" ? "var(--red)" : "var(--t3)",
                fontWeight: filterMode === "ACTIONS_REQUIRED" ? 700 : 500,
                cursor: "pointer",
                display: "flex",
                alignItems: "center",
                gap: 5,
              }}
            >
              <AlertTriangle size={12} />
              Ordres du Jour ({data.summary.actions_required_today})
            </button>

            <button
              onClick={() => setFilterMode("STOP_WARNINGS")}
              style={{
                padding: "6px 12px",
                fontSize: "0.75rem",
                borderRadius: "var(--r-md)",
                border: "1px solid",
                borderColor: filterMode === "STOP_WARNINGS" ? "var(--orange)" : "var(--card-border)",
                background: filterMode === "STOP_WARNINGS" ? "var(--orange-dim)" : "transparent",
                color: filterMode === "STOP_WARNINGS" ? "var(--orange)" : "var(--t3)",
                fontWeight: filterMode === "STOP_WARNINGS" ? 700 : 500,
                cursor: "pointer",
                display: "flex",
                alignItems: "center",
                gap: 5,
              }}
            >
              <ShieldAlert size={12} />
              Surveillance Stops ({data.summary.stop_loss_warnings})
            </button>

            <button
              onClick={() => setFilterMode("BUY_TRANCHE_2")}
              style={{
                padding: "6px 12px",
                fontSize: "0.75rem",
                borderRadius: "var(--r-md)",
                border: "1px solid",
                borderColor: filterMode === "BUY_TRANCHE_2" ? "var(--green)" : "var(--card-border)",
                background: filterMode === "BUY_TRANCHE_2" ? "rgba(34, 197, 94, 0.15)" : "transparent",
                color: filterMode === "BUY_TRANCHE_2" ? "var(--green)" : "var(--t3)",
                fontWeight: filterMode === "BUY_TRANCHE_2" ? 700 : 500,
                cursor: "pointer",
                display: "flex",
                alignItems: "center",
                gap: 5,
              }}
            >
              <ArrowUpRight size={12} />
              Repli Tranche 2 ({data.summary.buy_opportunities_tranche_2})
            </button>
          </div>

          <span style={{ fontSize: "0.72rem", color: "var(--t3)" }}>
            Affichage de <strong>{filteredAssets.length}</strong> sur {data.assets.length} lignes
          </span>
        </div>
      )}

      {/* ── EXECUTION DIRECTIVES TABLE ── */}
      {data && (
        <section
          style={{
            background: "var(--bg-card)",
            border: "1px solid var(--card-border)",
            borderRadius: "var(--r-xl)",
            overflow: "hidden",
            marginBottom: 28,
          }}
        >
          <div className="overflow-x-auto">
            <table className="table-clean" style={{ width: "100%", textAlign: "left", fontSize: "0.78rem" }}>
              <thead>
                <tr style={{ background: "var(--bg-inner)", borderBottom: "1px solid var(--card-border)" }}>
                  <th style={{ padding: "12px 16px" }}>Actif & Statut</th>
                  <th className="num">Cours Actuel</th>
                  <th className="num">Point d&apos;Entrée</th>
                  <th className="num">Stop Chandelier</th>
                  <th className="num">Cible P1 (33%)</th>
                  <th className="num">Limite Tranche 2</th>
                  <th style={{ padding: "12px 16px" }}>Directive Binaire & Ticket d&apos;Ordre</th>
                  <th style={{ padding: "12px 16px", textAlign: "right" }}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {filteredAssets.map((asset) => {
                  const pnlTone = asset.pnl_pct >= 0 ? "delta-up" : "delta-down";

                  let badgeBg = "rgba(59, 130, 246, 0.15)";
                  let badgeColor = "#60A5FA";
                  let badgeBorder = "rgba(59, 130, 246, 0.3)";

                  if (asset.action.badge === "danger") {
                    badgeBg = "rgba(239, 68, 68, 0.15)";
                    badgeColor = "var(--red)";
                    badgeBorder = "rgba(239, 68, 68, 0.3)";
                  } else if (asset.action.badge === "warning") {
                    badgeBg = "rgba(234, 179, 8, 0.15)";
                    badgeColor = "#EAB308";
                    badgeBorder = "rgba(234, 179, 8, 0.3)";
                  } else if (asset.action.badge === "success") {
                    badgeBg = "rgba(34, 197, 94, 0.15)";
                    badgeColor = "var(--green)";
                    badgeBorder = "rgba(34, 197, 94, 0.3)";
                  } else if (asset.action.badge === "caution") {
                    badgeBg = "rgba(249, 115, 22, 0.15)";
                    badgeColor = "var(--orange)";
                    badgeBorder = "rgba(249, 115, 22, 0.3)";
                  }

                  const stopDist = asset.stops_and_targets.dist_to_stop_pct;
                  const stopColor =
                    stopDist <= 0 ? "var(--red)" : stopDist < 4.0 ? "var(--orange)" : "var(--green)";

                  return (
                    <tr
                      key={asset.ticker}
                      style={{
                        borderBottom: "1px solid var(--card-border)",
                        transition: "background 0.15s ease",
                      }}
                      className="hover:bg-[var(--bg-inner)]"
                    >
                      {/* Ticker, Logo & Status */}
                      <td style={{ padding: "12px 16px" }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                          <TickerLogo ticker={asset.ticker} size={22} />
                          <div>
                            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                              <span style={{ fontWeight: 700, color: "var(--t1)" }}>{asset.ticker}</span>
                              <span
                                style={{
                                  fontSize: "0.6rem",
                                  padding: "1px 5px",
                                  borderRadius: 3,
                                  fontWeight: 600,
                                  background: asset.is_entered ? "rgba(34, 197, 94, 0.12)" : "rgba(234, 179, 8, 0.15)",
                                  color: asset.is_entered ? "var(--green)" : "#EAB308",
                                }}
                              >
                                {asset.is_entered ? "EN POSITION" : "LANCEMENT"}
                              </span>
                            </div>
                            <div style={{ fontSize: "0.68rem", color: "var(--t3)" }}>
                              Budget : {fmtEur(asset.target_budget_eur)} {asset.notes ? `• ${asset.notes}` : ""}
                            </div>
                          </div>
                        </div>
                      </td>

                      {/* Current Price & ATR */}
                      <td className="num" style={{ fontWeight: 600, color: "var(--t1)" }}>
                        {fmtEur(asset.current_price)}
                        <div style={{ fontSize: "0.65rem", color: "var(--t3)" }}>
                          ATR : {fmtEur(asset.indicators.atr_14)} ({asset.indicators.atr_pct}%)
                        </div>
                      </td>

                      {/* Entry Price & Realized P&L */}
                      <td className="num">
                        {asset.is_entered ? (
                          <>
                            <div style={{ fontWeight: 600, color: "var(--t1)" }}>
                              {fmtEur(asset.entry_price)}
                            </div>
                            <div className={pnlTone} style={{ fontSize: "0.68rem", fontWeight: 600 }}>
                              {fmtPct(asset.pnl_pct)} ({fmtEur(asset.pnl_eur)})
                            </div>
                            <div style={{ fontSize: "0.62rem", color: "var(--t3)" }}>
                              {asset.shares} actions {asset.entry_date ? `(${asset.entry_date})` : ""}
                            </div>
                          </>
                        ) : (
                          <span style={{ fontSize: "0.72rem", color: "var(--t3)", fontStyle: "italic" }}>
                            Non entré (attente)
                          </span>
                        )}
                      </td>

                      {/* Chandelier Stop */}
                      <td className="num" style={{ fontWeight: 600, color: "var(--t1)" }}>
                        {fmtEur(asset.stops_and_targets.chandelier_stop)}
                        <div style={{ fontSize: "0.65rem", fontWeight: 600, color: stopColor }}>
                          Marge : {fmtPct(stopDist)}
                        </div>
                      </td>

                      {/* Take Profit Palier 1 */}
                      <td className="num" style={{ color: "var(--t2)" }}>
                        {fmtEur(asset.stops_and_targets.target_palier_1)}
                        <div style={{ fontSize: "0.65rem", color: asset.stops_and_targets.is_target_1_hit ? "var(--green)" : "var(--t3)" }}>
                          {asset.stops_and_targets.is_target_1_hit ? "ATTEINT (Alléger 33%)" : "Cible +15%"}
                        </div>
                      </td>

                      {/* Tranche 2 Pullback Limit */}
                      <td className="num" style={{ color: "var(--t2)" }}>
                        {fmtEur(asset.tranches.tranche_2_limit_price)}
                        <div style={{ fontSize: "0.65rem", color: asset.tranches.is_in_buy_zone ? "var(--green)" : "var(--t3)" }}>
                          {asset.tranches.is_in_buy_zone ? "ZONE D'ACHAT" : `${asset.tranches.tranche_2_dist_pct > 0 ? "+" : ""}${asset.tranches.tranche_2_dist_pct}% écart`}
                        </div>
                      </td>

                      {/* Action Directive & Explicit Ticket */}
                      <td style={{ padding: "12px 16px" }}>
                        <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                          <span
                            style={{
                              display: "inline-block",
                              width: "fit-content",
                              padding: "2px 8px",
                              borderRadius: "var(--r-sm)",
                              fontSize: "0.68rem",
                              fontWeight: 700,
                              background: badgeBg,
                              color: badgeColor,
                              border: `1px solid ${badgeBorder}`,
                            }}
                          >
                            {asset.action.title}
                          </span>
                          <span style={{ fontSize: "0.72rem", color: "var(--t2)", fontWeight: 500, maxWidth: 360, lineHeight: 1.3 }}>
                            {asset.order_ticket.order_instruction}
                          </span>
                        </div>
                      </td>

                      {/* Action buttons */}
                      <td style={{ paddingRight: 16, textAlign: "right" }}>
                        <div style={{ display: "flex", alignItems: "center", justifyContent: "flex-end", gap: 4 }}>
                          {/* Copy Order button */}
                          <button
                            onClick={() => {
                              navigator.clipboard.writeText(asset.order_ticket.order_instruction);
                              toast.success(`Ordre copié pour ${asset.ticker} !`);
                            }}
                            className="btn-ghost"
                            style={{ padding: "4px 6px", fontSize: "0.7rem" }}
                            title="Copier l'instruction d'ordre pour Interactive Brokers"
                          >
                            <Copy size={12} />
                          </button>

                          {/* Quick entry edit button */}
                          <button
                            onClick={() => {
                              setQuickEntryAsset(asset);
                              setSinglePrice(asset.entry_price || asset.current_price);
                              setSingleShares(asset.shares || asset.tranches.tranche_1_shares);
                              setSingleDate(asset.entry_date || new Date().toISOString().slice(0, 10));
                              setSingleNotes(asset.notes || (asset.is_entered ? "Position active" : "Tranche 1 exécutée"));
                            }}
                            className="btn-ghost"
                            style={{ padding: "4px 6px", fontSize: "0.7rem", color: "var(--orange)" }}
                            title="Renseigner mon entrée pour cette ligne"
                          >
                            <Edit3 size={12} />
                          </button>

                          {/* Detail button */}
                          <button
                            onClick={() => setSelectedAsset(asset)}
                            className="btn-ghost"
                            style={{ padding: "4px 6px", fontSize: "0.7rem" }}
                            title="Voir la fiche d'exécution complète"
                          >
                            <Eye size={12} />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* ── TABLEAU DE DCA & TRANSACTIONS DU JOUR ── */}
      {data && (
        <section
          style={{
            background: "var(--bg-card)",
            border: "1px solid var(--card-border)",
            borderRadius: "var(--r-xl)",
            overflow: "hidden",
            marginBottom: 28,
          }}
        >
          {/* Header */}
          <div
            style={{
              padding: "16px 20px",
              borderBottom: "1px solid var(--card-border)",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              flexWrap: "wrap",
              gap: 12,
              background: "var(--bg-inner)",
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
              <div
                style={{
                  width: 34,
                  height: 34,
                  borderRadius: "var(--r-md)",
                  background: "rgba(34, 197, 94, 0.15)",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  color: "var(--green)",
                }}
              >
                <Layers size={18} />
              </div>
              <div>
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <h3 style={{ fontSize: "0.95rem", fontWeight: 700, color: "var(--t1)" }}>
                    Tableau de DCA & Plan d&apos;Exécution du Jour
                  </h3>
                  <span
                    style={{
                      fontSize: "0.65rem",
                      fontWeight: 700,
                      padding: "2px 6px",
                      borderRadius: "var(--r-sm)",
                      background: "rgba(34, 197, 94, 0.15)",
                      color: "var(--green)",
                      border: "1px solid rgba(34, 197, 94, 0.3)",
                    }}
                  >
                    DYNAMIQUE DÉDUIT
                  </span>
                </div>
                <p style={{ fontSize: "0.72rem", color: "var(--t3)", marginTop: 2 }}>
                  Prend en compte les transactions déjà réalisées pour calculer le solde restant et le montant exact de l&apos;ordre d&apos;aujourd&apos;hui.
                </p>
              </div>
            </div>

            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              {/* DCA Filter Tabs */}
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  background: "var(--bg-card)",
                  padding: 3,
                  borderRadius: "var(--r-md)",
                  border: "1px solid var(--card-border)",
                }}
              >
                <button
                  type="button"
                  onClick={() => setDcaFilter("ALL")}
                  style={{
                    padding: "4px 10px",
                    fontSize: "0.7rem",
                    borderRadius: "var(--r-sm)",
                    background: dcaFilter === "ALL" ? "var(--green)" : "transparent",
                    color: dcaFilter === "ALL" ? "#fff" : "var(--t3)",
                    fontWeight: dcaFilter === "ALL" ? 700 : 500,
                    cursor: "pointer",
                    border: "none",
                    transition: "all 0.15s ease",
                  }}
                >
                  Toutes ({dcaData.rows.length})
                </button>
                <button
                  type="button"
                  onClick={() => setDcaFilter("TODAY_ONLY")}
                  style={{
                    padding: "4px 10px",
                    fontSize: "0.7rem",
                    borderRadius: "var(--r-sm)",
                    background: dcaFilter === "TODAY_ONLY" ? "var(--green)" : "transparent",
                    color: dcaFilter === "TODAY_ONLY" ? "#fff" : "var(--t3)",
                    fontWeight: dcaFilter === "TODAY_ONLY" ? 700 : 500,
                    cursor: "pointer",
                    border: "none",
                    transition: "all 0.15s ease",
                  }}
                >
                  À Exécuter ({dcaData.rows.filter((r) => r.todayAmount > 0).length})
                </button>
                <button
                  type="button"
                  onClick={() => setDcaFilter("COMPLETED")}
                  style={{
                    padding: "4px 10px",
                    fontSize: "0.7rem",
                    borderRadius: "var(--r-sm)",
                    background: dcaFilter === "COMPLETED" ? "var(--green)" : "transparent",
                    color: dcaFilter === "COMPLETED" ? "#fff" : "var(--t3)",
                    fontWeight: dcaFilter === "COMPLETED" ? 700 : 500,
                    cursor: "pointer",
                    border: "none",
                    transition: "all 0.15s ease",
                  }}
                >
                  Complétés ({dcaData.rows.filter((r) => r.remainingBudget <= 5).length})
                </button>
              </div>

              {/* Copy All DCA Orders */}
              <button
                type="button"
                onClick={handleCopyAllDcaOrders}
                className="btn-primary"
                style={{ padding: "6px 12px", fontSize: "0.72rem", display: "flex", alignItems: "center", gap: 6 }}
                title="Copier le plan DCA complet pour Interactive Brokers"
              >
                <Copy size={13} />
                Copier Ordres DCA ({fmtEur(dcaData.totalTodayAmount)})
              </button>
            </div>
          </div>

          {/* DCA Metric Strip */}
          <div
            style={{
              padding: "12px 20px",
              background: "var(--bg-card)",
              borderBottom: "1px solid var(--card-border)",
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))",
              gap: 12,
            }}
          >
            <div
              style={{
                padding: "10px 14px",
                background: "rgba(34, 197, 94, 0.08)",
                border: "1px solid rgba(34, 197, 94, 0.25)",
                borderRadius: "var(--r-md)",
              }}
            >
              <div style={{ fontSize: "0.68rem", color: "var(--green)", fontWeight: 700, textTransform: "uppercase" }}>
                Total Transactions du Jour
              </div>
              <div style={{ fontSize: "1.35rem", fontWeight: 700, color: "var(--green)", marginTop: 2 }} className="num">
                {fmtEur(dcaData.totalTodayAmount)}
              </div>
              <div style={{ fontSize: "0.68rem", color: "var(--t3)" }}>
                {dcaData.rows.filter((r) => r.todayAmount > 0).length} ordres prêts pour exécution
              </div>
            </div>

            <div
              style={{
                padding: "10px 14px",
                background: "var(--bg-inner)",
                border: "1px solid var(--card-border)",
                borderRadius: "var(--r-md)",
              }}
            >
              <div style={{ fontSize: "0.68rem", color: "var(--t3)", fontWeight: 700, textTransform: "uppercase" }}>
                Capital Déjà Réalisé
              </div>
              <div style={{ fontSize: "1.35rem", fontWeight: 700, color: "var(--t1)", marginTop: 2 }} className="num">
                {fmtEur(dcaData.totalAlreadyInvested)}
              </div>
              <div style={{ fontSize: "0.68rem", color: "var(--t3)" }}>
                Progression : {dcaData.progressGlobalPct}% du budget cible alloué
              </div>
            </div>

            <div
              style={{
                padding: "10px 14px",
                background: "var(--bg-inner)",
                border: "1px solid var(--card-border)",
                borderRadius: "var(--r-md)",
              }}
            >
              <div style={{ fontSize: "0.68rem", color: "var(--t3)", fontWeight: 700, textTransform: "uppercase" }}>
                Capital Restant à Déployer
              </div>
              <div style={{ fontSize: "1.35rem", fontWeight: 700, color: "var(--orange)", marginTop: 2 }} className="num">
                {fmtEur(dcaData.totalRemaining)}
              </div>
              <div style={{ fontSize: "0.68rem", color: "var(--t3)" }}>
                Tranches 2 & 3 à mobiliser sur replis techniques
              </div>
            </div>

            <div
              style={{
                padding: "10px 14px",
                background: "var(--bg-inner)",
                border: "1px solid var(--card-border)",
                borderRadius: "var(--r-md)",
              }}
            >
              <div style={{ fontSize: "0.68rem", color: "var(--t3)", fontWeight: 700, textTransform: "uppercase" }}>
                Réserve Cash for Crash
              </div>
              <div style={{ fontSize: "1.35rem", fontWeight: 700, color: "var(--t1)", marginTop: 2 }} className="num">
                {fmtEur(data.cash_reserve.target_cash_eur)}
              </div>
              <div style={{ fontSize: "0.68rem", color: "var(--green)" }}>
                {data.cash_reserve.cash_reserve_pct}% sanctuarisé sur €STR (~3.6%)
              </div>
            </div>
          </div>

          {/* DCA Execution Table */}
          <div className="overflow-x-auto">
            <table className="table-clean" style={{ width: "100%", textAlign: "left", fontSize: "0.78rem" }}>
              <thead>
                <tr style={{ background: "var(--bg-inner)", borderBottom: "1px solid var(--card-border)" }}>
                  <th style={{ padding: "12px 16px" }}>Actif & Rôle</th>
                  <th className="num">Budget Cible</th>
                  <th className="num">Déjà Réalisé</th>
                  <th style={{ padding: "12px 16px", minWidth: 150 }}>Progression DCA</th>
                  <th className="num">Reste à Allouer</th>
                  <th className="num" style={{ background: "rgba(34, 197, 94, 0.08)", color: "var(--green)" }}>
                    Transaction Aujourd&apos;hui
                  </th>
                  <th style={{ padding: "12px 16px" }}>Phase DCA & Directive</th>
                  <th style={{ padding: "12px 16px", textAlign: "right" }}>Action Rapide</th>
                </tr>
              </thead>
              <tbody>
                {filteredDcaRows.map((row) => {
                  let phaseBadgeBg = "rgba(59, 130, 246, 0.15)";
                  let phaseBadgeColor = "#60A5FA";
                  let phaseBadgeBorder = "rgba(59, 130, 246, 0.3)";

                  if (row.badgeTone === "success") {
                    phaseBadgeBg = "rgba(34, 197, 94, 0.15)";
                    phaseBadgeColor = "var(--green)";
                    phaseBadgeBorder = "rgba(34, 197, 94, 0.3)";
                  } else if (row.badgeTone === "caution") {
                    phaseBadgeBg = "rgba(249, 115, 22, 0.15)";
                    phaseBadgeColor = "var(--orange)";
                    phaseBadgeBorder = "rgba(249, 115, 22, 0.3)";
                  } else if (row.badgeTone === "neutral") {
                    phaseBadgeBg = "rgba(148, 163, 184, 0.15)";
                    phaseBadgeColor = "var(--t3)";
                    phaseBadgeBorder = "rgba(148, 163, 184, 0.3)";
                  }

                  const isFoundation = ["GLD", "SPY", "TLT"].includes(row.ticker);

                  return (
                    <tr
                      key={`dca-${row.ticker}`}
                      style={{
                        borderBottom: "1px solid var(--card-border)",
                        transition: "background 0.15s ease",
                      }}
                      className="hover:bg-[var(--bg-inner)]"
                    >
                      {/* Ticker & Role */}
                      <td style={{ padding: "12px 16px" }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                          <TickerLogo ticker={row.ticker} size={22} />
                          <div>
                            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                              <span style={{ fontWeight: 700, color: "var(--t1)" }}>{row.ticker}</span>
                              <span
                                style={{
                                  fontSize: "0.6rem",
                                  padding: "1px 5px",
                                  borderRadius: 3,
                                  fontWeight: 600,
                                  background: isFoundation ? "rgba(59, 130, 246, 0.15)" : "var(--bg-card)",
                                  color: isFoundation ? "#60A5FA" : "var(--t2)",
                                  border: `1px solid ${isFoundation ? "rgba(59, 130, 246, 0.3)" : "var(--card-border)"}`,
                                }}
                              >
                                {isFoundation ? "FONDATION" : "ACTION"}
                              </span>
                            </div>
                            <div style={{ fontSize: "0.68rem", color: "var(--t3)" }}>
                              Pondération : {row.weightPct.toFixed(1)}% du portefeuille
                            </div>
                          </div>
                        </div>
                      </td>

                      {/* Target Budget */}
                      <td className="num" style={{ fontWeight: 700, color: "var(--t1)" }}>
                        {fmtEur(row.targetBudget)}
                        <div style={{ fontSize: "0.65rem", color: "var(--t3)" }}>
                          {(row.weightPct).toFixed(1)}% de {fmtEur(data.invested_capital)}
                        </div>
                      </td>

                      {/* Already Invested */}
                      <td className="num">
                        {row.alreadyInvested > 0 ? (
                          <>
                            <div style={{ fontWeight: 700, color: "var(--t1)" }}>
                              {fmtEur(row.alreadyInvested)}
                            </div>
                            <div style={{ fontSize: "0.65rem", color: "var(--t2)" }}>
                              {row.sharesRealized} actions @ {fmtEur(row.entryPriceRealized)}
                            </div>
                          </>
                        ) : (
                          <div style={{ color: "var(--t3)", fontStyle: "italic", fontSize: "0.72rem" }}>
                            0.00 € (0 action)
                          </div>
                        )}
                      </td>

                      {/* DCA Progress Bar */}
                      <td style={{ padding: "12px 16px" }}>
                        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 4 }}>
                          <span style={{ fontSize: "0.68rem", fontWeight: 700, color: row.progressPct >= 100 ? "var(--green)" : "var(--t1)" }}>
                            {row.progressPct}%
                          </span>
                          <span style={{ fontSize: "0.65rem", color: "var(--t3)" }}>
                            {row.progressPct >= 100 ? "Complet" : `Reste ${fmtEur(row.remainingBudget)}`}
                          </span>
                        </div>
                        <div
                          style={{
                            width: "100%",
                            height: 6,
                            borderRadius: 3,
                            background: "var(--bg-surface)",
                            overflow: "hidden",
                            border: "1px solid var(--card-border)",
                          }}
                        >
                          <div
                            style={{
                              width: `${Math.min(100, Math.max(0, row.progressPct))}%`,
                              height: "100%",
                              background: row.progressPct >= 100 ? "var(--green)" : "var(--orange)",
                              borderRadius: 3,
                              transition: "width 0.3s ease",
                            }}
                          />
                        </div>
                      </td>

                      {/* Remaining Budget */}
                      <td className="num" style={{ fontWeight: 600, color: row.remainingBudget > 5 ? "var(--orange)" : "var(--t3)" }}>
                        {fmtEur(row.remainingBudget)}
                        <div style={{ fontSize: "0.65rem", color: "var(--t3)" }}>
                          {row.remainingBudget > 5 ? "À mobiliser" : "Soldé"}
                        </div>
                      </td>

                      {/* Today's Transaction Amount */}
                      <td
                        className="num"
                        style={{
                          background: row.todayAmount > 0 ? "rgba(34, 197, 94, 0.08)" : "transparent",
                          paddingRight: 16,
                        }}
                      >
                        {row.todayAmount > 0 ? (
                          <>
                            <div style={{ fontSize: "0.92rem", fontWeight: 700, color: "var(--green)" }}>
                              {fmtEur(row.todayAmount)}
                            </div>
                            <div style={{ fontSize: "0.68rem", color: "var(--t2)", fontWeight: 600 }}>
                              {row.todayShares} actions @ ~{fmtEur(row.todayPriceTarget)}
                            </div>
                          </>
                        ) : (
                          <div style={{ fontSize: "0.75rem", color: "var(--t3)", fontStyle: "italic" }}>
                            0.00 € (En attente)
                          </div>
                        )}
                      </td>

                      {/* Phase & Directive */}
                      <td style={{ padding: "12px 16px" }}>
                        <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                          <span
                            style={{
                              display: "inline-block",
                              width: "fit-content",
                              padding: "2px 8px",
                              borderRadius: "var(--r-sm)",
                              fontSize: "0.65rem",
                              fontWeight: 700,
                              background: phaseBadgeBg,
                              color: phaseBadgeColor,
                              border: `1px solid ${phaseBadgeBorder}`,
                            }}
                          >
                            {row.phaseLabel}
                          </span>
                          <span style={{ fontSize: "0.7rem", color: "var(--t3)", lineHeight: 1.3 }}>
                            {row.rationale}
                          </span>
                        </div>
                      </td>

                      {/* Action buttons */}
                      <td style={{ paddingRight: 16, textAlign: "right" }}>
                        <div style={{ display: "flex", alignItems: "center", justifyContent: "flex-end", gap: 6 }}>
                          {/* Copy Order */}
                          <button
                            type="button"
                            onClick={() => {
                              const txt = `ACHAT ${row.ticker} : ${row.todayShares} actions @ ${fmtEur(row.todayPriceTarget)} (Montant: ${fmtEur(row.todayAmount)}) — ${row.phaseLabel}`;
                              navigator.clipboard.writeText(txt);
                              toast.success(`Ordre DCA copié pour ${row.ticker} !`);
                            }}
                            disabled={row.todayAmount <= 0}
                            className="btn-ghost"
                            style={{
                              padding: "4px 8px",
                              fontSize: "0.7rem",
                              opacity: row.todayAmount > 0 ? 1 : 0.4,
                              cursor: row.todayAmount > 0 ? "pointer" : "not-allowed",
                            }}
                            title="Copier l'instruction d'ordre pour votre courtier"
                          >
                            <Copy size={12} />
                          </button>

                          {/* Quick execution register */}
                          <button
                            type="button"
                            onClick={() => {
                              setQuickEntryAsset(row.asset);
                              setSinglePrice(row.todayPriceTarget || row.asset.current_price);
                              setSingleShares(row.todayShares || row.asset.tranches.tranche_1_shares);
                              setSingleDate(new Date().toISOString().slice(0, 10));
                              setSingleNotes(row.phaseLabel);
                            }}
                            className="btn-ghost"
                            style={{
                              padding: "4px 8px",
                              fontSize: "0.7rem",
                              color: "var(--green)",
                              background: "rgba(34, 197, 94, 0.1)",
                              border: "1px solid rgba(34, 197, 94, 0.25)",
                            }}
                            title="Enregistrer cette transaction comme exécutée"
                          >
                            <CheckCircle2 size={12} />
                            <span style={{ fontSize: "0.68rem", fontWeight: 700, marginLeft: 4 }}>Exécuté</span>
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>

              {/* Table Summary Footer */}
              <tfoot>
                <tr
                  style={{
                    background: "var(--bg-inner)",
                    borderTop: "2px solid var(--card-border)",
                    fontWeight: 700,
                  }}
                >
                  <td style={{ padding: "12px 16px", color: "var(--t1)" }}>
                    TOTAL PORTEFEUILLE ({dcaData.rows.length} LIGNES)
                  </td>
                  <td className="num" style={{ color: "var(--t1)" }}>
                    {fmtEur(dcaData.totalBudget)}
                  </td>
                  <td className="num" style={{ color: "var(--t1)" }}>
                    {fmtEur(dcaData.totalAlreadyInvested)}
                  </td>
                  <td style={{ padding: "12px 16px" }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                      <span style={{ fontSize: "0.72rem", color: "var(--t1)" }}>
                        {dcaData.progressGlobalPct}%
                      </span>
                      <span style={{ fontSize: "0.65rem", color: "var(--t3)" }}>global déployé</span>
                    </div>
                  </td>
                  <td className="num" style={{ color: "var(--orange)" }}>
                    {fmtEur(dcaData.totalRemaining)}
                  </td>
                  <td
                    className="num"
                    style={{
                      background: "rgba(34, 197, 94, 0.15)",
                      color: "var(--green)",
                      fontSize: "0.95rem",
                    }}
                  >
                    {fmtEur(dcaData.totalTodayAmount)}
                  </td>
                  <td colSpan={2} style={{ padding: "12px 16px", color: "var(--t3)", fontSize: "0.7rem" }}>
                    Réserve Cash for Crash : {fmtEur(data.cash_reserve.target_cash_eur)} ({data.cash_reserve.cash_reserve_pct}%) conservée sur €STR
                  </td>
                </tr>
              </tfoot>
            </table>
          </div>
        </section>
      )}

      {/* ── METHODOLOGICAL RECAPITULATION (INSTITUTIONAL QUANT STANDARDS) ── */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))",
          gap: 16,
          marginTop: 20,
        }}
      >
        <div
          style={{
            background: "var(--bg-card)",
            border: "1px solid var(--card-border)",
            borderRadius: "var(--r-lg)",
            padding: "16px 20px",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
            <Wallet size={16} style={{ color: "var(--orange)" }} />
            <h3 style={{ fontSize: "0.85rem", fontWeight: 700, color: "var(--t1)" }}>
              1. Règle du Cash for Crash (10% = 2 000 €)
            </h3>
          </div>
          <p style={{ fontSize: "0.72rem", color: "var(--t3)", lineHeight: 1.45 }}>
            Placé en continu sur un ETF monétaire €STR (CSH2 / XEON) rapportant ~3.6% sans risque (0 cash drag).
            Déploiement en 2 tranches systématiques : Tranche 1 (1 000 €) si S&P 500 &le; -10% ou RSI &lt; 30 ;
            Tranche 2 (1 000 €) si S&P 500 &le; -18% ou VIX &ge; 32. Reconstitution programmée sur rebond (+10%).
          </p>
        </div>

        <div
          style={{
            background: "var(--bg-card)",
            border: "1px solid var(--card-border)",
            borderRadius: "var(--r-lg)",
            padding: "16px 20px",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
            <ShieldAlert size={16} style={{ color: "var(--red)" }} />
            <h3 style={{ fontSize: "0.85rem", fontWeight: 700, color: "var(--t1)" }}>
              2. Discipline de Sortie Binaire (Kaminski & Lo)
            </h3>
          </div>
          <p style={{ fontSize: "0.72rem", color: "var(--t3)", lineHeight: 1.45 }}>
            Élimine l&apos;asymétrie de vente cognitive documentée par Akepanidtaworn et al. (2023).
            Sortie immédiate sur rupture de tendance SMA200 (Death Cross) ou violation du trailing stop Chandelier
            adapté à la volatilité intrinsèque : <code>P_stop = H_max - 2.8 &times; ATR_14</code>.
          </p>
        </div>

        <div
          style={{
            background: "var(--bg-card)",
            border: "1px solid var(--card-border)",
            borderRadius: "var(--r-lg)",
            padding: "16px 20px",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
            <Layers size={16} style={{ color: "var(--green)" }} />
            <h3 style={{ fontSize: "0.85rem", fontWeight: 700, color: "var(--t1)" }}>
              3. Entrée en 3 Tranches & Anti-Martingale
            </h3>
          </div>
          <p style={{ fontSize: "0.72rem", color: "var(--t3)", lineHeight: 1.45 }}>
            Concilie l&apos;espérance mathématique du Lump Sum et la réduction de variance de la moyenne harmonique (DCA).
            Tranche 1 (33% au marché), Tranche 2 (33% sur repli SMA20 - 0.8&times;ATR), Tranche 3 (34% sur breakout).
            Moyennage à la baisse strictement interdit si la perte dépasse 1.5&times;ATR.
          </p>
        </div>
      </div>

      {/* ── MODAL 1 : GESTION GLOBALE DES POINTS D'ENTRÉE (TOUTES LES LIGNES) ── */}
      {editModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4"
          style={{ background: "rgba(0,0,0,0.7)", backdropFilter: "blur(6px)" }}
        >
          <div
            style={{
              width: "100%",
              maxWidth: 880,
              maxHeight: "90vh",
              background: "var(--bg-surface)",
              border: "1px solid var(--card-border)",
              borderRadius: "var(--r-xl)",
              display: "flex",
              flexDirection: "column",
              boxShadow: "0 20px 60px rgba(0,0,0,0.5)",
              overflow: "hidden",
            }}
          >
            {/* Modal Header */}
            <div
              style={{
                padding: "18px 24px",
                borderBottom: "1px solid var(--card-border)",
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
              }}
            >
              <div>
                <h3 style={{ fontSize: "1.15rem", fontWeight: 700, color: "var(--t1)" }}>
                  Configuration des Points d&apos;Entrée ({activePf?.name})
                </h3>
                <p style={{ fontSize: "0.75rem", color: "var(--t3)" }}>
                  Indiquez vos prix d&apos;entrée réels, dates et volumes exécutés. Ces données sont sauvegardées en local de manière persistante.
                </p>
              </div>
              <button onClick={() => setEditModalOpen(false)} style={{ color: "var(--t3)", cursor: "pointer" }}>
                <X size={18} />
              </button>
            </div>

            {/* Modal Actions Bar */}
            <div
              style={{
                padding: "10px 24px",
                background: "var(--bg-inner)",
                borderBottom: "1px solid var(--card-border)",
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                flexWrap: "wrap",
                gap: 10,
              }}
            >
              <div style={{ display: "flex", gap: 8 }}>
                <button
                  type="button"
                  onClick={() => {
                    if (!data) return;
                    setEditPositions((prev) =>
                      prev.map((p) => {
                        const asset = data.assets.find((a) => a.ticker === p.ticker);
                        const currP = asset?.current_price || p.entry_price || 100;
                        const tr1Shares = asset?.tranches.tranche_1_shares || 1;
                        return {
                          ...p,
                          entry_price: currP,
                          shares: tr1Shares,
                          entry_date: new Date().toISOString().slice(0, 10),
                          is_entered: true,
                          notes: "Tranche 1 au marché",
                        };
                      })
                    );
                    toast.success("Toutes les lignes pré-remplies au cours actuel avec Tranche 1 !");
                  }}
                  className="btn-secondary"
                  style={{ padding: "4px 10px", fontSize: "0.7rem" }}
                >
                  Pré-remplir avec cours actuels (Tranche 1)
                </button>

                <button
                  type="button"
                  onClick={() => {
                    setEditPositions((prev) =>
                      prev.map((p) => ({
                        ...p,
                        shares: 0,
                        entry_price: 0,
                        is_entered: false,
                        notes: "En attente d'entrée",
                      }))
                    );
                    toast.success("Toutes les lignes marquées comme 'En attente de lancement' !");
                  }}
                  className="btn-secondary"
                  style={{ padding: "4px 10px", fontSize: "0.7rem" }}
                >
                  Réinitialiser en &quot;Attente de Lancement&quot;
                </button>
              </div>

              <span style={{ fontSize: "0.72rem", color: "var(--t3)" }}>
                {editPositions.filter((p) => p.is_entered).length} / {editPositions.length} lignes actives
              </span>
            </div>

            {/* Editable List */}
            <div style={{ flex: 1, overflowY: "auto", padding: "16px 24px" }}>
              <table style={{ width: "100%", fontSize: "0.75rem", textAlign: "left", borderCollapse: "collapse" }}>
                <thead>
                  <tr style={{ color: "var(--t3)", borderBottom: "1px solid var(--card-border)" }}>
                    <th style={{ paddingBottom: 8 }}>Actif</th>
                    <th style={{ paddingBottom: 8 }}>Statut</th>
                    <th style={{ paddingBottom: 8 }}>Prix d&apos;Entrée (€)</th>
                    <th style={{ paddingBottom: 8 }}>Date d&apos;Entrée</th>
                    <th style={{ paddingBottom: 8 }}>Actions (Shares)</th>
                    <th style={{ paddingBottom: 8 }}>Notes / Thèse</th>
                  </tr>
                </thead>
                <tbody>
                  {editPositions.map((pos, idx) => (
                    <tr key={pos.ticker} style={{ borderBottom: "1px solid var(--card-border)" }}>
                      <td style={{ padding: "10px 0", fontWeight: 700, color: "var(--t1)" }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                          <TickerLogo ticker={pos.ticker} size={18} />
                          {pos.ticker}
                        </div>
                      </td>

                      <td style={{ padding: "10px 4px" }}>
                        <button
                          type="button"
                          onClick={() => {
                            const next = [...editPositions];
                            next[idx].is_entered = !next[idx].is_entered;
                            if (!next[idx].is_entered) {
                              next[idx].shares = 0;
                            }
                            setEditPositions(next);
                          }}
                          style={{
                            padding: "3px 8px",
                            borderRadius: 4,
                            fontSize: "0.65rem",
                            fontWeight: 700,
                            cursor: "pointer",
                            background: pos.is_entered ? "rgba(34, 197, 94, 0.15)" : "rgba(234, 179, 8, 0.15)",
                            color: pos.is_entered ? "var(--green)" : "#EAB308",
                            border: `1px solid ${pos.is_entered ? "rgba(34, 197, 94, 0.3)" : "rgba(234, 179, 8, 0.3)"}`,
                          }}
                        >
                          {pos.is_entered ? "EN POSITION" : "LANCEMENT"}
                        </button>
                      </td>

                      <td style={{ padding: "10px 4px" }}>
                        <input
                          type="number"
                          step="0.01"
                          value={pos.entry_price || ""}
                          onChange={(e) => {
                            const next = [...editPositions];
                            next[idx].entry_price = parseFloat(e.target.value) || 0;
                            setEditPositions(next);
                          }}
                          placeholder="ex: 80.50"
                          className="input-field"
                          style={{ width: 100, padding: "4px 8px", fontSize: "0.75rem" }}
                        />
                      </td>

                      <td style={{ padding: "10px 4px" }}>
                        <input
                          type="date"
                          value={pos.entry_date || ""}
                          onChange={(e) => {
                            const next = [...editPositions];
                            next[idx].entry_date = e.target.value;
                            setEditPositions(next);
                          }}
                          className="input-field"
                          style={{ width: 130, padding: "4px 8px", fontSize: "0.75rem" }}
                        />
                      </td>

                      <td style={{ padding: "10px 4px" }}>
                        <input
                          type="number"
                          step="1"
                          value={pos.shares || ""}
                          onChange={(e) => {
                            const next = [...editPositions];
                            next[idx].shares = parseFloat(e.target.value) || 0;
                            if (next[idx].shares > 0) next[idx].is_entered = true;
                            setEditPositions(next);
                          }}
                          placeholder="ex: 10"
                          className="input-field"
                          style={{ width: 80, padding: "4px 8px", fontSize: "0.75rem" }}
                        />
                      </td>

                      <td style={{ padding: "10px 4px" }}>
                        <input
                          type="text"
                          value={pos.notes || ""}
                          onChange={(e) => {
                            const next = [...editPositions];
                            next[idx].notes = e.target.value;
                            setEditPositions(next);
                          }}
                          placeholder="ex: Tranche 1 au marché"
                          className="input-field"
                          style={{ width: 160, padding: "4px 8px", fontSize: "0.75rem" }}
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {/* Modal Footer */}
            <div
              style={{
                padding: "16px 24px",
                borderTop: "1px solid var(--card-border)",
                display: "flex",
                justifyContent: "flex-end",
                gap: 10,
              }}
            >
              <button
                type="button"
                onClick={() => setEditModalOpen(false)}
                className="btn-secondary"
                style={{ padding: "8px 16px" }}
              >
                Annuler
              </button>
              <button
                type="button"
                onClick={handleSaveEntryPoints}
                disabled={savingEntries}
                className="btn-primary"
                style={{ padding: "8px 20px" }}
              >
                <Save size={14} />
                {savingEntries ? "Enregistrement…" : "Enregistrer les Points d'Entrée"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ── MODAL 2 : QUICK ENTRY SINGLE ASSET ── */}
      {quickEntryAsset && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4"
          style={{ background: "rgba(0,0,0,0.65)", backdropFilter: "blur(5px)" }}
        >
          <div
            style={{
              width: "100%",
              maxWidth: 440,
              background: "var(--bg-surface)",
              border: "1px solid var(--card-border)",
              borderRadius: "var(--r-xl)",
              padding: "20px 24px",
              boxShadow: "0 20px 60px rgba(0,0,0,0.5)",
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <TickerLogo ticker={quickEntryAsset.ticker} size={24} />
                <h3 style={{ fontSize: "1.05rem", fontWeight: 700, color: "var(--t1)" }}>
                  Saisir Entrée : {quickEntryAsset.ticker}
                </h3>
              </div>
              <button onClick={() => setQuickEntryAsset(null)} style={{ color: "var(--t3)" }}>
                <X size={16} />
              </button>
            </div>

            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <div>
                <label style={{ fontSize: "0.68rem", color: "var(--t3)", textTransform: "uppercase", fontWeight: 600, display: "block", marginBottom: 4 }}>
                  Prix d&apos;Entrée Exécuté (€)
                </label>
                <input
                  type="number"
                  step="0.01"
                  value={singlePrice}
                  onChange={(e) => setSinglePrice(parseFloat(e.target.value) || 0)}
                  className="input-field w-full"
                />
              </div>

              <div>
                <label style={{ fontSize: "0.68rem", color: "var(--t3)", textTransform: "uppercase", fontWeight: 600, display: "block", marginBottom: 4 }}>
                  Nombre d&apos;Actions
                </label>
                <input
                  type="number"
                  step="1"
                  value={singleShares}
                  onChange={(e) => setSingleShares(parseFloat(e.target.value) || 0)}
                  className="input-field w-full"
                />
              </div>

              <div>
                <label style={{ fontSize: "0.68rem", color: "var(--t3)", textTransform: "uppercase", fontWeight: 600, display: "block", marginBottom: 4 }}>
                  Date d&apos;Exécution
                </label>
                <input
                  type="date"
                  value={singleDate}
                  onChange={(e) => setSingleDate(e.target.value)}
                  className="input-field w-full"
                />
              </div>

              <div>
                <label style={{ fontSize: "0.68rem", color: "var(--t3)", textTransform: "uppercase", fontWeight: 600, display: "block", marginBottom: 4 }}>
                  Notes d&apos;Exécution
                </label>
                <input
                  type="text"
                  value={singleNotes}
                  onChange={(e) => setSingleNotes(e.target.value)}
                  placeholder="ex: Tranche 1 au marché"
                  className="input-field w-full"
                />
              </div>
            </div>

            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 18 }}>
              <button onClick={() => setQuickEntryAsset(null)} className="btn-secondary" style={{ padding: "6px 14px", fontSize: "0.75rem" }}>
                Annuler
              </button>
              <button onClick={handleSaveSingleEntry} className="btn-primary" style={{ padding: "6px 16px", fontSize: "0.75rem" }}>
                <Save size={12} />
                Enregistrer l&apos;Entrée
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ── MODAL 3 : FICHE D'EXÉCUTION DÉTAILLÉE DU TITRE ── */}
      {selectedAsset && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4"
          style={{ background: "rgba(0,0,0,0.65)", backdropFilter: "blur(5px)" }}
        >
          <div
            style={{
              width: "100%",
              maxWidth: 620,
              background: "var(--bg-surface)",
              border: "1px solid var(--card-border)",
              borderRadius: "var(--r-xl)",
              padding: "24px",
              boxShadow: "0 20px 60px rgba(0,0,0,0.5)",
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                <TickerLogo ticker={selectedAsset.ticker} size={28} />
                <div>
                  <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    <h3 style={{ fontSize: "1.15rem", fontWeight: 700, color: "var(--t1)" }}>
                      Fiche d&apos;Ordre : {selectedAsset.ticker}
                    </h3>
                    <span
                      style={{
                        fontSize: "0.62rem",
                        padding: "1px 6px",
                        borderRadius: 3,
                        fontWeight: 700,
                        background: selectedAsset.is_entered ? "rgba(34, 197, 94, 0.15)" : "rgba(234, 179, 8, 0.15)",
                        color: selectedAsset.is_entered ? "var(--green)" : "#EAB308",
                      }}
                    >
                      {selectedAsset.is_entered ? "EN POSITION" : "EN ATTENTE DE LANCEMENT"}
                    </span>
                  </div>
                  <p style={{ fontSize: "0.72rem", color: "var(--t3)" }}>
                    Cours : <strong>{fmtEur(selectedAsset.current_price)}</strong> | Budget Cible : {fmtEur(selectedAsset.target_budget_eur)}
                  </p>
                </div>
              </div>
              <button onClick={() => setSelectedAsset(null)} style={{ color: "var(--t3)", cursor: "pointer" }}>
                <X size={16} />
              </button>
            </div>

            {/* Modal Content */}
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              {/* Order Ticket Box */}
              <div
                style={{
                  padding: "14px 16px",
                  background: "var(--bg-inner)",
                  border: "1px solid var(--orange-border)",
                  borderRadius: "var(--r-lg)",
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                  <span style={{ fontSize: "0.65rem", color: "var(--orange)", fontWeight: 700, textTransform: "uppercase" }}>
                    Ticket d&apos;Ordre Courtier (Interactive Brokers)
                  </span>
                  <button
                    onClick={() => {
                      navigator.clipboard.writeText(selectedAsset.order_ticket.order_instruction);
                      toast.success("Instruction d'ordre copiée !");
                    }}
                    className="btn-ghost"
                    style={{ padding: "2px 6px", fontSize: "0.65rem" }}
                  >
                    <Copy size={11} /> Copier l&apos;Ordre
                  </button>
                </div>
                <div style={{ fontSize: "0.95rem", fontWeight: 700, color: "var(--t1)", marginBottom: 4 }}>
                  {selectedAsset.order_ticket.order_action} : {selectedAsset.order_ticket.shares_to_execute} actions @ {fmtEur(selectedAsset.order_ticket.price_target)}
                </div>
                <div style={{ fontSize: "0.75rem", color: "var(--t2)", background: "var(--bg-card)", padding: "8px 10px", borderRadius: 4, fontVariantNumeric: "tabular-nums", marginBottom: 6 }}>
                  {selectedAsset.order_ticket.order_instruction}
                </div>
                <div style={{ fontSize: "0.72rem", color: "var(--t3)", lineHeight: 1.4 }}>
                  <strong>Justification Quant :</strong> {selectedAsset.order_ticket.detailed_rationale}
                </div>
              </div>

              {/* Stops & Targets */}
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                <div style={{ padding: "10px 12px", background: "var(--bg-inner)", borderRadius: "var(--r-md)", border: "1px solid var(--card-border)" }}>
                  <div style={{ fontSize: "0.62rem", color: "var(--t3)", textTransform: "uppercase", fontWeight: 600 }}>
                    Stop Chandelier (2.8x ATR)
                  </div>
                  <div style={{ fontSize: "1.1rem", fontWeight: 700, color: "var(--t1)", marginTop: 2 }}>
                    {fmtEur(selectedAsset.stops_and_targets.chandelier_stop)}
                  </div>
                  <div style={{ fontSize: "0.68rem", color: "var(--t3)", marginTop: 2 }}>
                    Marge : {fmtPct(selectedAsset.stops_and_targets.dist_to_stop_pct)}
                  </div>
                </div>

                <div style={{ padding: "10px 12px", background: "var(--bg-inner)", borderRadius: "var(--r-md)", border: "1px solid var(--card-border)" }}>
                  <div style={{ fontSize: "0.62rem", color: "var(--t3)", textTransform: "uppercase", fontWeight: 600 }}>
                    Cible Take Profit P1 (33%)
                  </div>
                  <div style={{ fontSize: "1.1rem", fontWeight: 700, color: "var(--green)", marginTop: 2 }}>
                    {fmtEur(selectedAsset.stops_and_targets.target_palier_1)}
                  </div>
                  <div style={{ fontSize: "0.68rem", color: "var(--t3)", marginTop: 2 }}>
                    Palier 2 : {fmtEur(selectedAsset.stops_and_targets.target_palier_2)}
                  </div>
                </div>
              </div>

              {/* Technical Indicators */}
              <div style={{ padding: "10px 12px", background: "var(--bg-inner)", borderRadius: "var(--r-md)", border: "1px solid var(--card-border)" }}>
                <div style={{ fontSize: "0.62rem", color: "var(--t3)", textTransform: "uppercase", fontWeight: 600, marginBottom: 6 }}>
                  Indicateurs Techniques Validés
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 8, textAlign: "center" }}>
                  <div>
                    <div style={{ fontSize: "0.6rem", color: "var(--t3)" }}>ATR 14</div>
                    <div style={{ fontSize: "0.85rem", fontWeight: 600, color: "var(--t1)" }}>{fmtEur(selectedAsset.indicators.atr_14)}</div>
                  </div>
                  <div>
                    <div style={{ fontSize: "0.6rem", color: "var(--t3)" }}>RSI 14</div>
                    <div style={{ fontSize: "0.85rem", fontWeight: 600, color: "var(--t1)" }}>{selectedAsset.indicators.rsi_14}</div>
                  </div>
                  <div>
                    <div style={{ fontSize: "0.6rem", color: "var(--t3)" }}>SMA 50</div>
                    <div style={{ fontSize: "0.85rem", fontWeight: 600, color: "var(--t1)" }}>{fmtEur(selectedAsset.indicators.sma_50)}</div>
                  </div>
                  <div>
                    <div style={{ fontSize: "0.6rem", color: "var(--t3)" }}>SMA 200</div>
                    <div style={{ fontSize: "0.85rem", fontWeight: 600, color: "var(--t1)" }}>{fmtEur(selectedAsset.indicators.sma_200)}</div>
                  </div>
                </div>
              </div>

              {/* Tranche 2 Execution Rule */}
              <div style={{ padding: "10px 12px", background: "var(--bg-inner)", borderRadius: "var(--r-md)", border: "1px solid var(--card-border)" }}>
                <div style={{ fontSize: "0.62rem", color: "var(--t3)", textTransform: "uppercase", fontWeight: 600 }}>
                  Protocole d&apos;Entrée Tranche 2 (Scale-In)
                </div>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 4 }}>
                  <span style={{ fontSize: "0.75rem", color: "var(--t2)" }}>
                    Ordre limite conseillé : <strong>{fmtEur(selectedAsset.tranches.tranche_2_limit_price)}</strong> ({selectedAsset.tranches.tranche_2_shares} actions)
                  </span>
                  <span
                    style={{
                      fontSize: "0.65rem",
                      fontWeight: 700,
                      padding: "2px 6px",
                      borderRadius: 3,
                      background: selectedAsset.tranches.is_in_buy_zone ? "rgba(34, 197, 94, 0.15)" : "var(--bg-card)",
                      color: selectedAsset.tranches.is_in_buy_zone ? "var(--green)" : "var(--t3)",
                    }}
                  >
                    {selectedAsset.tranches.is_in_buy_zone ? "DÉCLENCHEMENT" : "ATTENTE REPLI"}
                  </span>
                </div>
              </div>
            </div>

            <button
              onClick={() => setSelectedAsset(null)}
              className="btn-secondary w-full mt-4"
              style={{ padding: "8px 0", fontSize: "0.78rem" }}
            >
              Fermer
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
