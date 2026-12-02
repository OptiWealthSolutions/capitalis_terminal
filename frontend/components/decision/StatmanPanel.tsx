"use client";

import { useMemo } from "react";
import type { Data, Layout } from "plotly.js";
import PlotlyChart from "@/components/charts/PlotlyChart";
import { useI18n } from "@/lib/i18n";
import type { Statman } from "./types";
import { money, num, pct } from "./format";

export default function StatmanPanel({ statman, currency }: { statman: Statman | null; currency: string }) {
  const { t } = useI18n();
  const d = t.decision.statman;

  const { data, layout } = useMemo(() => {
    if (!statman) return { data: [], layout: {} };
    const pts = statman.curve;
    const emp = pts.filter((p) => p.sigma_p50 !== null);
    const xMax = Math.max(statman.n_star_risk + 6, statman.n_max_cost ?? 0, statman.universe_size) + 2;
    const shown = pts.filter((p) => p.n <= Math.min(xMax, 60));
    const traces: Partial<Data>[] = [
      {
        x: emp.map((p) => p.n), y: emp.map((p) => p.sigma_p90), type: "scatter", mode: "lines",
        line: { width: 0 }, hoverinfo: "skip", showlegend: false,
      },
      {
        x: emp.map((p) => p.n), y: emp.map((p) => p.sigma_p10), type: "scatter", mode: "lines",
        fill: "tonexty", fillcolor: "rgba(0,74,198,0.08)", line: { width: 0 }, name: d.band,
        hovertemplate: `P10 %{y:.1%}<extra></extra>`,
      },
      {
        x: emp.map((p) => p.n), y: emp.map((p) => p.sigma_p50), type: "scatter", mode: "lines",
        line: { color: "rgba(0,74,198,0.55)", width: 1.5, dash: "dot" }, name: d.median,
        hovertemplate: `${d.median} %{y:.1%}<extra></extra>`,
      },
      {
        x: shown.map((p) => p.n), y: shown.map((p) => p.sigma_theory), type: "scatter", mode: "lines",
        line: { color: "#004AC6", width: 2.25 }, name: d.theory,
        hovertemplate: `N=%{x} · ${d.theory} %{y:.1%}<extra></extra>`,
      },
    ];
    const shapes: Partial<Layout>["shapes"] = [
      { type: "line", xref: "paper", x0: 0, x1: 1, y0: statman.sigma_inf, y1: statman.sigma_inf,
        line: { color: "rgba(11,28,51,0.45)", width: 1, dash: "dash" } },
      { type: "line", yref: "paper", y0: 0, y1: 1, x0: statman.n_star, x1: statman.n_star,
        line: { color: "#004AC6", width: 1 } },
    ];
    if (statman.target_vol) {
      shapes.push({ type: "line", xref: "paper", x0: 0, x1: 1, y0: statman.target_vol, y1: statman.target_vol,
        line: { color: "#D97706", width: 1, dash: "dot" } });
    }
    if (statman.n_max_cost && statman.n_max_cost < xMax) {
      shapes.push({ type: "rect", yref: "paper", y0: 0, y1: 1, x0: statman.n_max_cost, x1: xMax,
        fillcolor: "rgba(186,26,26,0.05)", line: { width: 0 } });
    }
    const annotations: Partial<Layout>["annotations"] = [
      { x: statman.n_star, yref: "paper", y: 1, text: `N* = ${statman.n_star}`, showarrow: false,
        xanchor: "left", yanchor: "bottom", font: { size: 10, color: "#004AC6" } },
      { xref: "paper", x: 1, y: statman.sigma_inf, text: `${d.sigmaInf} ${pct(statman.sigma_inf)}`, showarrow: false,
        xanchor: "right", yanchor: "bottom", font: { size: 10 } },
    ];
    if (statman.target_vol) {
      annotations.push({ xref: "paper", x: 1, y: statman.target_vol, text: `${d.targetVol} ${pct(statman.target_vol)}`,
        showarrow: false, xanchor: "right", yanchor: "top", font: { size: 10, color: "#D97706" } });
    }
    return {
      data: traces,
      layout: {
        shapes, annotations,
        xaxis: { title: { text: d.lines, font: { size: 10 } }, range: [1, xMax], dtick: 5 },
        yaxis: { tickformat: ".0%", rangemode: "tozero" as const },
        margin: { l: 48, r: 16, t: 28, b: 40 },
      } as Partial<Layout>,
    };
  }, [statman, d]);

  if (!statman) {
    return <p className="rounded-[var(--r-lg)] border border-dashed border-[var(--card-border)] px-5 py-8 text-center text-[0.85rem] text-[var(--t2)]">{d.noData}</p>;
  }

  const rows: [string, string][] = [
    [d.universe, String(statman.universe_size)],
    [d.avgVol, pct(statman.sigma_bar)],
    [d.avgCorr, num(statman.rho_bar, 2)],
    [d.sigmaInf, pct(statman.sigma_inf)],
    [d.nRisk, String(statman.n_star_risk)],
    [d.nCost, statman.n_max_cost !== null ? String(statman.n_max_cost) : "–"],
    [d.minTicket, statman.min_ticket !== null ? money(statman.min_ticket, currency) : "–"],
    [d.binding, d[`binding_${statman.binding}` as const]],
  ];

  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_260px]">
      <div className="min-w-0">
        <h2 className="label-md text-[var(--t1)] mb-1">{d.title}</h2>
        <p className="mono text-[0.75rem] text-[var(--t3)] mb-2">σ²(N) = c̄ + (σ̄² − c̄) / N · ε = {pct(statman.eps, 0)}</p>
        <PlotlyChart data={data} layout={layout} height={360} card={false} />
      </div>
      <dl className="grid grid-cols-[1fr_auto] gap-x-4 gap-y-2.5 text-[0.82rem] content-start lg:border-l lg:border-[var(--border)] lg:pl-6 pt-1">
        {rows.map(([k, v]) => (
          <div key={k} className="contents">
            <dt className="text-[var(--t2)]">{k}</dt>
            <dd className="mono text-right text-[var(--t1)]">{v}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
