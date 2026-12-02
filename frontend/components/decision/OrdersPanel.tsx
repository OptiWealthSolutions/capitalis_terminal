"use client";

import { Fragment, useMemo, useState } from "react";
import { AlertTriangle, ChevronRight, Copy } from "lucide-react";
import toast from "react-hot-toast";
import { useI18n } from "@/lib/i18n";
import type { ActionPlan, Order } from "./types";
import { money, num, pct, shares, shortDate, splitWarning } from "./format";

function Stat({ label, value, sub, tone }: { label: string; value: string; sub?: string; tone?: "warn" }) {
  return (
    <div className="flex flex-col gap-1.5 px-5 py-4 min-w-[150px] flex-1">
      <span className="label-sm text-[var(--t3)]">{label}</span>
      <span className="mono text-[1.35rem] font-semibold leading-none" style={{ color: tone === "warn" ? "var(--yellow)" : "var(--t1)" }}>
        {value}
      </span>
      {sub && <span className="mono text-[0.72rem] text-[var(--t2)]">{sub}</span>}
    </div>
  );
}

function brokerLines(orders: Order[]): string {
  return orders
    .flatMap((o) =>
      o.tranches.map((tr) =>
        [
          o.side,
          shares(tr.shares),
          o.ticker,
          tr.order_type,
          tr.limit_price_local !== null ? `${tr.limit_price_local.toFixed(2)} ${o.currency}` : "",
          tr.order_type === "LIMIT" ? `GTD ${tr.valid_until}` : "",
        ]
          .filter(Boolean)
          .join(" "),
      ),
    )
    .join("\n");
}

export default function OrdersPanel({ plan }: { plan: ActionPlan }) {
  const { t } = useI18n();
  const d = t.decision;
  const [open, setOpen] = useState<string | null>(null);

  const { summary, risk, statman } = plan;
  const vt = risk.vol_target;
  const ccy = plan.base_currency;
  const reasons = d.reasons as Record<string, string>;
  const warnText = d.warnings as Record<string, string>;

  const warnings = useMemo(
    () => plan.warnings.map((w) => {
      const { key, detail } = splitWarning(w);
      return { key, text: warnText[key] ?? key, detail };
    }),
    [plan.warnings, warnText],
  );

  const copyOrders = async () => {
    try {
      await navigator.clipboard.writeText(brokerLines(plan.orders));
      toast.success(d.agent.copied);
    } catch {
      /* clipboard denied: nothing to surface, the table stays readable */
    }
  };

  const volAfter = risk.portfolio_vol_after;
  const volOff = volAfter !== null && Math.abs(volAfter - risk.target_vol) > 0.02;

  return (
    <div className="flex flex-col gap-6">
      {/* Summary strip */}
      <div className="flex flex-wrap rounded-[var(--r-xl)] border border-[var(--card-border)] bg-[var(--bg-card)] divide-x divide-[var(--border)]">
        <Stat label={d.summary.totalValue} value={money(summary.total_value, ccy)} sub={`${d.summary.riskySleeve} ${pct(vt.risky_target, 0)}`} />
        <Stat
          label={d.summary.vol}
          value={pct(volAfter)}
          sub={`${d.summary.before} ${pct(risk.portfolio_vol_before)} · ${d.summary.volTarget} ${pct(risk.target_vol)}`}
          tone={volOff ? "warn" : undefined}
        />
        <Stat
          label={d.summary.cash}
          value={money(summary.cash_after, ccy)}
          sub={`${d.summary.cashTarget} ${money(summary.cash_target, ccy)}`}
        />
        <Stat
          label={d.summary.lines}
          value={`${risk.n_lines_target}`}
          sub={statman ? `${d.summary.nStar} ${statman.n_star} · ${d.statman[`binding_${statman.binding}` as const]}` : undefined}
        />
        {risk.var && (
          <Stat
            label={`VaR ${Math.round(risk.var.confidence * 100)}% 1Y`}
            value={pct(risk.var.parametric_after)}
            sub={`${d.summary.limit} ${pct(risk.var.limit, 0)}${risk.var.binding ? ` · ${d.summary.binding}` : ""}`}
            tone={risk.var.within_limit ? undefined : "warn"}
          />
        )}
        {risk.beta && (
          <Stat
            label={`Beta / ${risk.beta.benchmark}`}
            value={num(risk.beta.portfolio_beta_after, 2)}
            sub={`${d.summary.sleeve} ${num(risk.beta.sleeve_beta, 2)} · max ${num(risk.beta.max_sleeve_beta, 2)}`}
          />
        )}
        <Stat
          label={d.summary.diversification}
          value={num(risk.diversification?.ratio ?? risk.diversification_ratio, 2)}
          sub={`${d.summary.enb} ${num(risk.effective_number_of_bets, 1)}${risk.diversification ? ` · min ${num(risk.diversification.target_min, 1)}` : ""}`}
          tone={risk.diversification?.status === "below_target" ? "warn" : undefined}
        />
        <Stat label={d.summary.fees} value={money(summary.est_fees, ccy, 2)} sub={`${summary.n_buy} BUY · ${summary.n_sell} SELL`} />
      </div>

      {(vt.hysteresis_hold || vt.status === "under_target") && (
        <p className="text-[0.78rem] text-[var(--t2)] -mt-3">
          {d.summary.riskySleeve} {pct(vt.risky_target, 0)}
          {vt.hysteresis_hold ? ` · ${d.summary.hold}` : ""}
          {vt.status === "under_target" ? ` · ${d.summary.underTarget}` : ""}
        </p>
      )}

      {warnings.length > 0 && (
        <section aria-label={d.warningsTitle} className="rounded-[var(--r-lg)] border border-[rgba(217,119,6,0.25)] bg-[var(--yellow-dim)] px-4 py-3">
          <div className="flex items-center gap-2 label-sm text-[var(--yellow)] mb-2">
            <AlertTriangle size={13} aria-hidden /> {d.warningsTitle}
          </div>
          <ul className="flex flex-col gap-1">
            {warnings.map((w) => (
              <li key={w.key + w.detail} className="text-[0.8rem] text-[var(--t1)] leading-snug">
                {w.text}
                {w.detail && <span className="mono text-[var(--t3)] ml-2 text-[0.72rem] break-all">{w.detail}</span>}
              </li>
            ))}
          </ul>
        </section>
      )}

      {/* Orders */}
      <section>
        <div className="flex items-end justify-between mb-3">
          <h2 className="label-md text-[var(--t1)]">
            {d.orders.title} <span className="mono text-[var(--t3)] font-normal ml-1">{plan.orders.length}</span>
          </h2>
          {plan.orders.length > 0 && (
            <button type="button" className="btn-ghost text-[0.78rem] flex items-center gap-1.5" onClick={copyOrders}>
              <Copy size={13} aria-hidden /> {d.actions.copyOrders}
            </button>
          )}
        </div>

        {plan.orders.length === 0 ? (
          <p className="rounded-[var(--r-lg)] border border-dashed border-[var(--card-border)] px-5 py-8 text-center text-[0.85rem] text-[var(--t2)]">
            {d.orders.empty}
          </p>
        ) : (
          <div className="overflow-x-auto rounded-[var(--r-xl)] border border-[var(--card-border)]">
            <table className="terminal-table w-full">
              <thead>
                <tr>
                  <th className="w-8" aria-hidden />
                  <th>{d.orders.side}</th>
                  <th>{d.orders.ticker}</th>
                  <th className="text-right">{d.orders.shares}</th>
                  <th>{d.orders.execution}</th>
                  <th className="text-right">{d.orders.amount}</th>
                  <th>{d.orders.why}</th>
                </tr>
              </thead>
              <tbody>
                {plan.orders.map((o) => {
                  const key = `${o.side}-${o.ticker}`;
                  const isOpen = open === key;
                  const r = o.rationale;
                  return (
                    <Fragment key={key}>
                      <tr className="cursor-pointer" onClick={() => setOpen(isOpen ? null : key)}>
                        <td>
                          <button
                            type="button"
                            aria-expanded={isOpen}
                            aria-label={o.ticker}
                            className="flex items-center text-[var(--t3)]"
                            onClick={(e) => { e.stopPropagation(); setOpen(isOpen ? null : key); }}
                          >
                            <ChevronRight size={14} style={{ transform: isOpen ? "rotate(90deg)" : "none", transition: "transform 160ms cubic-bezier(0.16,1,0.3,1)" }} />
                          </button>
                        </td>
                        <td>
                          <span className={`badge ${o.side === "BUY" ? "badge-orange" : "badge-red"}`}>{o.side}</span>
                        </td>
                        <td className="ticker">{o.ticker}</td>
                        <td className="num">{shares(o.shares)}</td>
                        <td>
                          <div className="flex flex-col gap-0.5 mono text-[0.75rem]">
                            {o.tranches.map((tr) => (
                              <span key={tr.index} className="whitespace-nowrap">
                                <span className="text-[var(--t3)]">{tr.index}/{o.tranches.length}</span>{" "}
                                {tr.order_type === "MARKET" ? d.orders.market : d.orders.limit} {shares(tr.shares)}
                                {tr.limit_price_local !== null && <> @ {money(tr.limit_price_local, o.currency, 2)}</>}
                              </span>
                            ))}
                          </div>
                        </td>
                        <td className="num">{money(o.est_amount_base, plan.base_currency)}</td>
                        <td>
                          <div className="flex flex-wrap gap-1">
                            {r.reasons.map((code) => (
                              <span key={code} className={`badge ${code === "qualitative_veto_exit" ? "badge-red" : "badge-gray"}`}>
                                {reasons[code] ?? code}
                              </span>
                            ))}
                            {r.qual_composite !== null && (
                              <span className="badge badge-gray mono">{d.orders.qual} {num(r.qual_composite, 1)}/5</span>
                            )}
                          </div>
                        </td>
                      </tr>
                      {isOpen && (
                        <tr className="bg-[var(--bg-inner)]">
                          <td />
                          <td colSpan={6} className="!py-4">
                            <OrderDetail order={o} />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Targets */}
      <section>
        <h2 className="label-md text-[var(--t1)] mb-3">{d.targets.title}</h2>
        <div className="overflow-x-auto rounded-[var(--r-xl)] border border-[var(--card-border)]">
          <table className="terminal-table w-full">
            <thead>
              <tr>
                <th>{d.orders.ticker}</th>
                <th>{d.targets.sector}</th>
                <th className="text-right">{d.targets.current}</th>
                <th className="text-right">{d.targets.target}</th>
                <th className="text-right">{d.targets.value}</th>
                <th className="text-right">{d.targets.shares}</th>
                <th className="text-right">{d.targets.vol}</th>
                <th className="text-right">{d.targets.qual}</th>
              </tr>
            </thead>
            <tbody>
              {plan.targets.map((row) => (
                <tr key={row.ticker}>
                  <td className="ticker">{row.ticker}</td>
                  <td className="text-[var(--t2)] text-[0.78rem]">{row.sector ?? "–"}</td>
                  <td className="num">{pct(row.w_current)}</td>
                  <td className="num">{pct(row.w_target)}</td>
                  <td className="num">{money(row.target_value, plan.base_currency)}</td>
                  <td className="num">{shares(row.final_shares)}</td>
                  <td className="num">{pct(row.asset_vol, 0)}</td>
                  <td className="num">{row.qual_composite !== null ? num(row.qual_composite, 1) : "–"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

function OrderDetail({ order }: { order: Order }) {
  const { t } = useI18n();
  const d = t.decision.orders;
  const r = order.rationale;
  const tp = order.tranche_plan;
  return (
    <div className="grid gap-6 md:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
      <div className="flex flex-col gap-3 min-w-0">
        <div>
          <div className="label-sm text-[var(--t3)] mb-1">{d.thesis}</div>
          <p className="text-[0.85rem] text-[var(--t1)] leading-relaxed max-w-[70ch]">{r.thesis || d.noThesis}</p>
        </div>
        {r.kill_criteria.length > 0 && (
          <div>
            <div className="label-sm text-[var(--t3)] mb-1">{d.killCriteria}</div>
            <ol className="list-decimal pl-5 text-[0.82rem] text-[var(--t1)] flex flex-col gap-0.5">
              {r.kill_criteria.map((k) => <li key={k}>{k}</li>)}
            </ol>
          </div>
        )}
        {r.veto_reasons.length > 0 && (
          <div>
            <div className="label-sm text-[var(--red)] mb-1">{d.vetoReasons}</div>
            <ul className="text-[0.82rem] text-[var(--t1)] flex flex-col gap-0.5">
              {r.veto_reasons.map((k) => <li key={k}>{k}</li>)}
            </ul>
          </div>
        )}
      </div>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-[0.8rem] content-start">
        <dt className="text-[var(--t3)]">{d.quantRank}</dt>
        <dd className="mono text-right">{r.quant_rank ?? "–"}</dd>
        <dt className="text-[var(--t3)]">{d.drift}</dt>
        <dd className="mono text-right">{pct(r.w_current)} / {pct(r.w_target)}</dd>
        <dt className="text-[var(--t3)]">{d.riskContribution}</dt>
        <dd className="mono text-right">{pct(r.risk_contribution_after)}</dd>
        <dt className="text-[var(--t3)]">Vol</dt>
        <dd className="mono text-right">{pct(r.asset_vol, 0)}</dd>
        {tp && (
          <>
            <dt className="text-[var(--t3)]">ATR</dt>
            <dd className="mono text-right">{money(tp.atr_local, order.currency, 2)}</dd>
            <dt className="text-[var(--t3)]">{tp.is_new_plan ? d.newPlan : d.runningSince}</dt>
            <dd className="mono text-right">{shortDate(tp.started_at)}</dd>
            <dt className="text-[var(--t3)]">{tp.time_stop_reached ? d.timeStop : d.validUntil}</dt>
            <dd className="mono text-right">{shortDate(tp.time_stop_date)}</dd>
          </>
        )}
      </dl>
    </div>
  );
}
