"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import apiClient, { get } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { notifyError } from "@/components/decision/notify";
import OrdersPanel from "@/components/decision/OrdersPanel";
import MandatePanel from "@/components/decision/MandatePanel";
import StatmanPanel from "@/components/decision/StatmanPanel";
import HouseholdPanel from "@/components/decision/HouseholdPanel";
import ResearchPanel from "@/components/decision/ResearchPanel";
import AgentPanel from "@/components/decision/AgentPanel";
import type { ActionPlan, HouseholdView, MandateResponse, PortfolioRef } from "@/components/decision/types";
import { shortDate } from "@/components/decision/format";

type Tab = "orders" | "mandate" | "diversification" | "household" | "research" | "agent";
const TABS: Tab[] = ["orders", "mandate", "diversification", "household", "research", "agent"];

export default function DecisionPage() {
  const { t } = useI18n();
  const d = t.decision;
  const qc = useQueryClient();
  const [tab, setTab] = useState<Tab>("orders");
  const [picked, setPicked] = useState<string | null>(null);
  const [withContribution, setWithContribution] = useState(false);

  const portfolios = useQuery({
    queryKey: ["decision", "portfolios"],
    queryFn: () => get<PortfolioRef[]>("/decision/portfolios"),
  });

  const list = portfolios.data ?? [];
  const current = useMemo(
    () => list.find((p) => p.ref === picked) ?? list.find((p) => p.has_mandate) ?? list[0] ?? null,
    [list, picked],
  );
  const ref = current?.ref ?? null;

  const mandate = useQuery({
    queryKey: ["decision", "mandate", ref],
    queryFn: () => get<MandateResponse>(`/decision/mandates/${encodeURIComponent(ref!)}`),
    enabled: Boolean(ref),
  });

  const household = useQuery({
    queryKey: ["decision", "household"],
    queryFn: () => get<HouseholdView>("/decision/household"),
    enabled: tab === "household",
    staleTime: 5 * 60_000,
  });

  const plan = useMutation({
    mutationFn: (commit: boolean) =>
      apiClient
        .post<ActionPlan>(`/decision/action-plan/${encodeURIComponent(ref!)}`, { commit, add_contribution: withContribution }, { timeout: 180_000 })
        .then((r) => r.data),
    onSuccess: (p) => {
      if (p.committed) {
        toast.success(d.actions.committed);
        qc.invalidateQueries({ queryKey: ["decision", "portfolios"] });
        qc.invalidateQueries({ queryKey: ["decision", "research-queue"] });
      }
    },
    onError: notifyError,
  });
  const result = plan.data && plan.data.portfolio_id === ref ? plan.data : null;

  const selectPortfolio = (next: string) => {
    setPicked(next);
    plan.reset();
  };

  const hasMandate = Boolean(mandate.data?.exists);
  const tabLabels = d.tabs as Record<Tab, string>;

  return (
    <div className="flex flex-col gap-6 pb-16 min-w-0 max-w-full overflow-x-hidden text-sm">
      <header className="flex flex-col gap-5 border-b border-[var(--border)] pb-5">
        <div>
          <h1 className="text-[1.5rem] font-semibold tracking-tight text-[var(--t1)]">{d.title}</h1>
          <p className="text-[0.8rem] text-[var(--t3)] mt-1">{d.subtitle}</p>
        </div>

        <div className="flex flex-wrap items-end gap-x-4 gap-y-3">
          <div className="flex flex-col gap-1.5">
            <label htmlFor="decision-portfolio" className="label-sm text-[var(--t3)]">{d.portfolio}</label>
            <select
              id="decision-portfolio"
              className="input-field w-[min(420px,80vw)]"
              value={ref ?? ""}
              disabled={portfolios.isLoading || list.length === 0}
              onChange={(e) => selectPortfolio(e.target.value)}
            >
              {list.length === 0 && <option value="">{d.selectPortfolio}</option>}
              {list.map((p) => (
                <option key={p.ref} value={p.ref}>
                  {p.name} · {p.kind} · {p.n_positions}{p.has_mandate ? "" : ` · ${d.noMandate}`}
                </option>
              ))}
            </select>
          </div>
          <label className="flex items-center gap-2 text-[0.78rem] text-[var(--t2)] pb-2.5 cursor-pointer mr-auto">
            <input
              type="checkbox"
              className="h-4 w-4 accent-[var(--primary-container)]"
              checked={withContribution}
              onChange={(e) => setWithContribution(e.target.checked)}
            />
            {d.actions.addContribution}
          </label>
          <button
            type="button"
            className="btn-secondary"
            disabled={!ref || !hasMandate || plan.isPending}
            onClick={() => { setTab("orders"); plan.mutate(false); }}
          >
            {d.actions.preview}
          </button>
          <button
            type="button"
            className="btn-primary"
            disabled={!result || result.committed || plan.isPending}
            onClick={() => plan.mutate(true)}
          >
            {d.actions.commit}
          </button>
        </div>
      </header>

      <nav className="tab-bar overflow-x-auto whitespace-nowrap" role="tablist" aria-label={d.title}>
        {TABS.map((k) => (
          <button
            key={k}
            type="button"
            role="tab"
            aria-selected={tab === k}
            className={`tab-item ${tab === k ? "active" : ""}`}
            onClick={() => setTab(k)}
          >
            {tabLabels[k]}
          </button>
        ))}
      </nav>

      <main role="tabpanel" className="min-w-0">
        {tab === "orders" && (
          plan.isPending ? (
            <div className="flex flex-col gap-4">
              <div className="skeleton h-[92px] rounded-[var(--r-xl)]" />
              <div className="skeleton h-[320px] rounded-[var(--r-xl)]" />
            </div>
          ) : result ? (
            <>
              <p className="mono text-[0.72rem] text-[var(--t3)] mb-4">
                {result.portfolio_name} · {shortDate(result.as_of)} · {result.summary.solver} {result.summary.solver_status}
                {result.committed && result.journal_id ? ` · journal ${result.journal_id.slice(0, 8)}` : ""}
                {result.data_sources
                  ? ` · data ${Object.entries(result.data_sources.counts).map(([k, v]) => `${k.toUpperCase()} ${v}`).join(" / ")}`
                  : ""}
              </p>
              <OrdersPanel plan={result} />
            </>
          ) : (
            <EmptyState
              text={hasMandate ? d.orders.notComputed : d.orders.noMandate}
              action={hasMandate ? d.actions.preview : d.tabs.mandate}
              disabled={!ref}
              onAction={() => (hasMandate ? plan.mutate(false) : setTab("mandate"))}
              note={current?.last_committed_at ? `${d.orders.lastCommitted} ${shortDate(current.last_committed_at)}` : undefined}
            />
          )
        )}

        {tab === "mandate" && ref && mandate.data && (
          <MandatePanel key={ref + String(mandate.dataUpdatedAt)} portfolioRef={ref} mandate={mandate.data.mandate} exists={mandate.data.exists} />
        )}
        {tab === "mandate" && mandate.isLoading && <div className="skeleton h-[480px] rounded-[var(--r-xl)]" />}

        {tab === "diversification" && <StatmanPanel statman={result?.statman ?? null} currency={result?.base_currency ?? "EUR"} />}

        {tab === "household" && (
          household.isLoading ? <div className="skeleton h-[420px] rounded-[var(--r-xl)]" /> :
          household.data ? <HouseholdPanel data={household.data} /> : null
        )}

        {tab === "research" && <ResearchPanel portfolioRef={hasMandate ? ref : null} />}
        {tab === "agent" && <AgentPanel />}
      </main>
    </div>
  );
}

function EmptyState({ text, action, onAction, disabled, note }: {
  text: string; action: string; onAction: () => void; disabled?: boolean; note?: string;
}) {
  return (
    <div className="rounded-[var(--r-xl)] border border-dashed border-[var(--card-border)] px-6 py-12 flex flex-col items-center gap-4 text-center">
      <p className="text-[0.85rem] text-[var(--t2)] max-w-[60ch]">{text}</p>
      <button type="button" className="btn-primary" disabled={disabled} onClick={onAction}>{action}</button>
      {note && <p className="mono text-[0.72rem] text-[var(--t3)]">{note}</p>}
    </div>
  );
}
