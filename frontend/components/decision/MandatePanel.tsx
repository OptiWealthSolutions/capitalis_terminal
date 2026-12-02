"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { del, put } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { notifyError } from "./notify";
import type { Mandate } from "./types";

type FieldKind = "number" | "select" | "bool" | "list";
interface FieldDef {
  key: keyof Mandate;
  kind: FieldKind;
  step?: number;
  min?: number;
  max?: number;
  options?: string[];
  optional?: boolean;
  int?: boolean;
}

const SECTIONS: { title: "risk" | "account" | "costs" | "construction" | "execution" | "qualitative"; fields: FieldDef[] }[] = [
  {
    title: "risk",
    fields: [
      { key: "target_vol", kind: "number", step: 0.005, min: 0.02, max: 0.6 },
      { key: "max_drawdown_tolerance", kind: "number", step: 0.01, min: 0.01, max: 1, optional: true },
      { key: "vol_band", kind: "number", step: 0.01, min: 0, max: 0.5 },
      { key: "cash_min", kind: "number", step: 0.01, min: 0, max: 0.5 },
      { key: "cash_max", kind: "number", step: 0.01, min: 0, max: 0.5 },
      { key: "max_var", kind: "number", step: 0.01, min: 0.01, max: 1 },
      { key: "var_confidence", kind: "number", step: 0.005, min: 0.9, max: 0.995 },
      { key: "var_include_drift", kind: "bool" },
      { key: "max_beta", kind: "number", step: 0.05, min: 0.05, max: 2 },
      { key: "min_diversification_ratio", kind: "number", step: 0.1, min: 1, max: 5 },
      { key: "weighting", kind: "select", options: ["max_diversification", "hrp", "fixed"] },
      { key: "benchmark", kind: "select", options: ["ACWI", "URTH", "SPY", "VT"] },
      { key: "cash_yield", kind: "number", step: 0.0025, min: 0, max: 0.15 },
      { key: "equity_premium", kind: "number", step: 0.005, min: 0, max: 0.15 },
    ],
  },
  {
    title: "account",
    fields: [
      { key: "envelope", kind: "select", options: ["CTO", "PEA", "PEA_PME", "AV"] },
      { key: "base_currency", kind: "select", options: ["EUR", "USD", "GBP", "CHF"] },
      { key: "cash_balance", kind: "number", step: 100, min: 0 },
      { key: "monthly_contribution", kind: "number", step: 50, min: 0 },
    ],
  },
  {
    title: "costs",
    fields: [
      { key: "fee_per_order", kind: "number", step: 0.5, min: 0, max: 100 },
      { key: "fee_bps", kind: "number", step: 0.0005, min: 0, max: 0.02 },
      { key: "max_fee_drag", kind: "number", step: 0.001, min: 0.001, max: 0.05 },
    ],
  },
  {
    title: "construction",
    fields: [
      { key: "eps_convergence", kind: "number", step: 0.01, min: 0.02, max: 0.49 },
      { key: "max_weight", kind: "number", step: 0.01, min: 0.02, max: 1 },
      { key: "max_sector_weight", kind: "number", step: 0.05, min: 0.1, max: 1 },
      { key: "rho_duplicate", kind: "number", step: 0.01, min: 0.51, max: 1 },
      { key: "conviction_kappa", kind: "number", step: 0.05, min: 0, max: 0.5 },
      { key: "use_scorer_universe", kind: "bool" },
      { key: "scorer_top_k", kind: "number", step: 5, min: 0, max: 200, int: true },
      { key: "candidates", kind: "list" },
      { key: "pea_whitelist", kind: "list" },
    ],
  },
  {
    title: "execution",
    fields: [
      { key: "max_tranches", kind: "number", step: 1, min: 1, max: 6, int: true },
      { key: "tranche_vol_ref", kind: "number", step: 0.05, min: 0.05, max: 1 },
      { key: "ladder_atr", kind: "number", step: 0.25, min: 0.25, max: 5 },
      { key: "time_stop_days", kind: "number", step: 7, min: 1, max: 180, int: true },
      { key: "drift_abs", kind: "number", step: 0.01, min: 0.01, max: 0.5 },
      { key: "drift_rel", kind: "number", step: 0.05, min: 0.05, max: 1 },
      { key: "allow_sells", kind: "bool" },
      { key: "allow_fractional", kind: "bool" },
      { key: "require_ibkr", kind: "bool" },
      { key: "stop_exits", kind: "bool" },
      { key: "exit_review_drawdown", kind: "number", step: 0.05, min: 0.05, max: 0.9 },
      { key: "exit_loss_budget", kind: "number", step: 0.005, min: 0.005, max: 0.2 },
      { key: "exit_stop_min", kind: "number", step: 0.05, min: 0.05, max: 0.9 },
      { key: "exit_stop_max", kind: "number", step: 0.05, min: 0.1, max: 0.95 },
    ],
  },
  {
    title: "qualitative",
    fields: [
      { key: "qual_veto", kind: "bool" },
      { key: "qual_max_age_days", kind: "number", step: 15, min: 7, max: 730, int: true },
    ],
  },
];

const LABEL_KEY: Partial<Record<keyof Mandate, string>> = {
  target_vol: "targetVol", max_drawdown_tolerance: "maxDrawdown", vol_band: "volBand",
  envelope: "envelope", base_currency: "baseCurrency", cash_balance: "cashBalance", monthly_contribution: "monthlyContribution",
  fee_per_order: "feePerOrder", fee_bps: "feeBps", max_fee_drag: "maxFeeDrag",
  eps_convergence: "eps", max_weight: "maxWeight", max_sector_weight: "maxSectorWeight", rho_duplicate: "rhoDuplicate",
  conviction_kappa: "kappa", use_scorer_universe: "scorerUniverse", scorer_top_k: "scorerTopK", candidates: "candidates",
  pea_whitelist: "pea", max_tranches: "maxTranches", tranche_vol_ref: "trancheVolRef", ladder_atr: "ladderAtr",
  time_stop_days: "timeStop", drift_abs: "driftAbs", drift_rel: "driftRel", allow_sells: "allowSells",
  allow_fractional: "allowFractional", qual_veto: "qualVeto", qual_max_age_days: "qualMaxAge",
  max_var: "maxVar", var_confidence: "varConfidence", var_include_drift: "varIncludeDrift", max_beta: "maxBeta",
  min_diversification_ratio: "minDr", weighting: "weighting", benchmark: "benchmark", cash_yield: "cashYield",
  equity_premium: "equityPremium", require_ibkr: "requireIbkr",
  stop_exits: "stopExits", cash_min: "cashMin", cash_max: "cashMax", exit_review_drawdown: "exitReviewDd", exit_loss_budget: "exitLossBudget",
  exit_stop_min: "exitStopMin", exit_stop_max: "exitStopMax",
};

type Draft = Record<string, string | boolean>;

function toDraft(m: Mandate): Draft {
  const out: Draft = {};
  for (const s of SECTIONS) {
    for (const f of s.fields) {
      const v = m[f.key];
      if (f.kind === "bool") out[f.key] = Boolean(v);
      else if (f.kind === "list") out[f.key] = (v as string[]).join(", ");
      else out[f.key] = v === null || v === undefined ? "" : String(v);
    }
  }
  return out;
}

function fromDraft(base: Mandate, draft: Draft): { mandate: Mandate; errors: string[] } {
  const next: Record<string, unknown> = { ...base };
  const errors: string[] = [];
  for (const s of SECTIONS) {
    for (const f of s.fields) {
      const raw = draft[f.key];
      if (f.kind === "bool") next[f.key] = Boolean(raw);
      else if (f.kind === "select") next[f.key] = raw;
      else if (f.kind === "list") {
        next[f.key] = String(raw).split(/[\s,;]+/).map((x) => x.trim().toUpperCase()).filter(Boolean);
      } else {
        const str = String(raw).trim().replace(",", ".");
        if (str === "" && f.optional) { next[f.key] = null; continue; }
        const val = Number(str);
        if (!Number.isFinite(val) || (f.min !== undefined && val < f.min) || (f.max !== undefined && val > f.max)) {
          errors.push(String(f.key));
          continue;
        }
        next[f.key] = f.int ? Math.round(val) : val;
      }
    }
  }
  return { mandate: next as unknown as Mandate, errors };
}

export default function MandatePanel({ portfolioRef, mandate, exists }: { portfolioRef: string; mandate: Mandate; exists: boolean }) {
  const { t } = useI18n();
  const d = t.decision.mandate;
  const labels = d as unknown as Record<string, string>;
  const qc = useQueryClient();
  const [draft, setDraft] = useState<Draft>(() => toDraft(mandate));
  const [invalid, setInvalid] = useState<string[]>([]);
  const [armed, setArmed] = useState(false);
  const enc = encodeURIComponent(portfolioRef);

  const save = useMutation({
    mutationFn: (m: Mandate) => put(`/decision/mandates/${enc}`, m),
    onSuccess: () => {
      toast.success(t.decision.actions.saved);
      qc.invalidateQueries({ queryKey: ["decision", "portfolios"] });
      qc.invalidateQueries({ queryKey: ["decision", "mandate", portfolioRef] });
    },
    onError: notifyError,
  });

  const remove = useMutation({
    mutationFn: () => del(`/decision/mandates/${enc}`),
    onSuccess: () => {
      toast.success(t.decision.actions.deleted);
      qc.invalidateQueries({ queryKey: ["decision", "portfolios"] });
      qc.invalidateQueries({ queryKey: ["decision", "mandate", portfolioRef] });
    },
    onError: notifyError,
  });

  const onSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const { mandate: next, errors } = fromDraft(mandate, draft);
    setInvalid(errors);
    if (errors.length === 0) save.mutate(next);
  };

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-8" noValidate>
      <p className="text-[0.82rem] text-[var(--t2)] max-w-[75ch]">{d.intro}</p>

      {SECTIONS.map((section) => (
        <fieldset key={section.title} className="grid gap-x-6 gap-y-4 md:grid-cols-[180px_minmax(0,1fr)] border-t border-[var(--border)] pt-5">
          <legend className="sr-only">{labels[section.title]}</legend>
          <div className="label-md text-[var(--t1)] pt-2" aria-hidden>{labels[section.title]}</div>
          <div className="grid gap-x-5 gap-y-4 sm:grid-cols-2 xl:grid-cols-4">
            {section.fields.map((f) => {
              const id = `mandate-${f.key}`;
              const label = labels[LABEL_KEY[f.key] ?? ""] ?? f.key;
              const bad = invalid.includes(String(f.key));
              if (f.kind === "bool") {
                return (
                  <label key={f.key} htmlFor={id} className="flex items-center gap-2.5 text-[0.82rem] text-[var(--t1)] cursor-pointer self-end pb-2">
                    <input
                      id={id}
                      type="checkbox"
                      className="h-4 w-4 accent-[var(--primary-container)]"
                      checked={Boolean(draft[f.key])}
                      onChange={(e) => setDraft((s) => ({ ...s, [f.key]: e.target.checked }))}
                    />
                    {label}
                  </label>
                );
              }
              return (
                <div key={f.key} className={`flex flex-col gap-1.5 ${f.kind === "list" ? "sm:col-span-2" : ""}`}>
                  <label htmlFor={id} className="text-[0.75rem] font-medium text-[var(--t2)]">{label}</label>
                  {f.kind === "select" ? (
                    <select
                      id={id}
                      className="input-field"
                      value={String(draft[f.key])}
                      onChange={(e) => setDraft((s) => ({ ...s, [f.key]: e.target.value }))}
                    >
                      {f.options!.map((o) => <option key={o} value={o}>{o}</option>)}
                    </select>
                  ) : (
                    <input
                      id={id}
                      className="input-field mono"
                      inputMode={f.kind === "number" ? "decimal" : "text"}
                      aria-invalid={bad}
                      style={bad ? { borderColor: "var(--red)" } : undefined}
                      placeholder={f.kind === "list" ? (f.key === "pea_whitelist" ? d.peaHint : d.candidatesHint) : undefined}
                      value={String(draft[f.key])}
                      onChange={(e) => setDraft((s) => ({ ...s, [f.key]: e.target.value }))}
                    />
                  )}
                  {bad && <span className="text-[0.7rem] text-[var(--red)] mono">[{f.min} ; {f.max}]</span>}
                </div>
              );
            })}
          </div>
        </fieldset>
      ))}

      <div className="flex items-center gap-3 border-t border-[var(--border)] pt-5">
        <button type="submit" className="btn-primary" disabled={save.isPending}>{t.decision.actions.save}</button>
        {exists && (
          <button
            type="button"
            className="btn-ghost"
            style={{ color: "var(--red)" }}
            disabled={remove.isPending}
            onBlur={() => setArmed(false)}
            onClick={() => (armed ? remove.mutate() : setArmed(true))}
          >
            {armed ? `${t.decision.actions.delete} ?` : t.decision.actions.delete}
          </button>
        )}
      </div>
    </form>
  );
}
