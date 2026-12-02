"use client";

import { useI18n } from "@/lib/i18n";
import type { HouseholdView } from "./types";
import { money, num, pct } from "./format";

function Bars({ rows }: { rows: { label: string; weight: number }[] }) {
  const max = Math.max(...rows.map((r) => r.weight), 0.0001);
  return (
    <ul className="flex flex-col gap-1.5">
      {rows.map((r) => (
        <li key={r.label} className="grid grid-cols-[minmax(0,140px)_minmax(0,1fr)_52px] items-center gap-3 text-[0.78rem]">
          <span className="truncate text-[var(--t2)]">{r.label}</span>
          <span className="h-[6px] rounded-full bg-[var(--bg-hover)] overflow-hidden">
            <span className="block h-full rounded-full bg-[var(--primary-container)]" style={{ width: `${(r.weight / max) * 100}%` }} />
          </span>
          <span className="mono text-right text-[var(--t1)]">{pct(r.weight)}</span>
        </li>
      ))}
    </ul>
  );
}

export default function HouseholdPanel({ data }: { data: HouseholdView }) {
  const { t } = useI18n();
  const d = t.decision.household;

  if (!data.risk) {
    return <p className="rounded-[var(--r-lg)] border border-dashed border-[var(--card-border)] px-5 py-8 text-center text-[0.85rem] text-[var(--t2)]">{d.empty}</p>;
  }

  return (
    <div className="flex flex-col gap-8">
      <div className="flex flex-wrap gap-x-10 gap-y-4">
        {([
          [d.totalValue, money(data.total_value)],
          [d.invested, money(data.invested)],
          [d.cash, money(data.cash)],
          [d.vol, pct(data.risk.vol_forecast)],
          [d.enb, num(data.risk.effective_number_of_bets, 1)],
          [d.dr, num(data.risk.diversification_ratio, 2)],
        ] as [string, string][]).map(([k, v]) => (
          <div key={k} className="flex flex-col gap-1">
            <span className="label-sm text-[var(--t3)]">{k}</span>
            <span className="mono text-[1.2rem] font-semibold text-[var(--t1)]">{v}</span>
          </div>
        ))}
      </div>

      <section>
        <h2 className="label-md text-[var(--t1)] mb-3">{d.portfolios}</h2>
        <div className="overflow-x-auto rounded-[var(--r-xl)] border border-[var(--card-border)]">
          <table className="terminal-table w-full">
            <thead>
              <tr>
                <th>{t.decision.portfolio}</th>
                <th className="text-right">{d.value}</th>
                <th className="text-right">{d.share}</th>
                <th className="text-right">Vol</th>
                <th className="text-right">{d.target}</th>
                <th className="text-right">{d.gap}</th>
                <th className="text-right">{d.lines}</th>
              </tr>
            </thead>
            <tbody>
              {data.portfolios.map((p) => (
                <tr key={p.portfolio_id}>
                  <td className="text-[0.8rem]">
                    {p.name}
                    {p.envelope && <span className="badge badge-gray ml-2">{p.envelope}</span>}
                  </td>
                  <td className="num">{money(p.value)}</td>
                  <td className="num">{pct(p.share_of_household)}</td>
                  <td className="num">{pct(p.vol_forecast)}</td>
                  <td className="num">{pct(p.target_vol)}</td>
                  <td className="num" style={{ color: p.vol_gap !== null && Math.abs(p.vol_gap) > 0.02 ? "var(--yellow)" : undefined }}>
                    {p.vol_gap === null ? "–" : `${p.vol_gap > 0 ? "+" : ""}${pct(p.vol_gap)}`}
                  </td>
                  <td className="num">{p.n_lines}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <div className="grid gap-8 lg:grid-cols-3">
        <section>
          <h2 className="label-md text-[var(--t1)] mb-3">{d.topRisk}</h2>
          <Bars rows={data.risk.top_risk_contributors.map((r) => ({ label: r.ticker, weight: r.risk_contribution }))} />
        </section>
        <section>
          <h2 className="label-md text-[var(--t1)] mb-3">{d.sectors}</h2>
          <Bars rows={data.sectors.slice(0, 10).map((r) => ({ label: r.sector, weight: r.weight }))} />
        </section>
        <section>
          <h2 className="label-md text-[var(--t1)] mb-3">{d.currencies}</h2>
          <Bars rows={data.currencies.map((r) => ({ label: r.currency, weight: r.weight }))} />
        </section>
      </div>

      {data.overlaps.length > 0 && (
        <section>
          <h2 className="label-md text-[var(--t1)] mb-3">
            {d.overlaps} <span className="mono text-[var(--t3)] font-normal ml-1">{data.overlaps.length}</span>
          </h2>
          <div className="overflow-x-auto rounded-[var(--r-xl)] border border-[var(--card-border)]">
            <table className="terminal-table w-full">
              <thead>
                <tr>
                  <th>{t.decision.orders.ticker}</th>
                  <th className="text-right">{d.value}</th>
                  <th className="text-right">{d.share}</th>
                  <th>{d.heldIn}</th>
                </tr>
              </thead>
              <tbody>
                {data.overlaps.map((o) => (
                  <tr key={o.ticker}>
                    <td className="ticker">{o.ticker}</td>
                    <td className="num">{money(o.value)}</td>
                    <td className="num">{pct(o.weight)}</td>
                    <td className="text-[0.75rem] text-[var(--t2)]">{o.portfolios.join(" · ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
