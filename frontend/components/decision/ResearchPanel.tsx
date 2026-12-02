"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, Play } from "lucide-react";
import apiClient, { get } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { notifyError } from "./notify";
import type { QueueItem, ReportDetail, ReportRow } from "./types";
import { num, pct, shortDate } from "./format";

const PILLARS = ["moat", "management", "business_quality", "competitive_position", "governance_risk"] as const;

export default function ResearchPanel({ portfolioRef }: { portfolioRef: string | null }) {
  const { t } = useI18n();
  const d = t.decision.research;
  const qc = useQueryClient();
  const [selected, setSelected] = useState<string | null>(null);

  const queue = useQuery({
    queryKey: ["decision", "research-queue", portfolioRef],
    queryFn: () => get<QueueItem[]>("/decision/research-queue", { portfolio_id: portfolioRef ?? undefined, limit: 30 }),
  });
  const reports = useQuery({
    queryKey: ["decision", "reports"],
    queryFn: () => get<ReportRow[]>("/decision/qualitative"),
  });
  const detail = useQuery({
    queryKey: ["decision", "report", selected],
    queryFn: () => get<ReportDetail>(`/decision/qualitative/${encodeURIComponent(selected!)}`),
    enabled: Boolean(selected),
  });

  const run = useMutation({
    mutationFn: (ticker: string) =>
      apiClient.post(`/decision/qualitative/${encodeURIComponent(ticker)}/run`, {}, { timeout: 240_000 }).then((r) => r.data),
    onSuccess: (_data, ticker) => {
      qc.invalidateQueries({ queryKey: ["decision", "research-queue"] });
      qc.invalidateQueries({ queryKey: ["decision", "reports"] });
      setSelected(ticker);
    },
    onError: notifyError,
  });

  const reasons = d.reasons as Record<string, string>;
  const statuses = d.statuses as Record<string, string>;

  return (
    <div className="grid gap-8 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)]">
      <div className="flex flex-col gap-8 min-w-0">
        <section>
          <h2 className="label-md text-[var(--t1)] mb-1">{d.queue}</h2>
          <p className="text-[0.75rem] text-[var(--t3)] mb-3 max-w-[70ch]">{d.runHint}</p>
          {queue.isLoading ? (
            <div className="skeleton h-40 rounded-[var(--r-xl)]" />
          ) : (queue.data ?? []).length === 0 ? (
            <p className="rounded-[var(--r-lg)] border border-dashed border-[var(--card-border)] px-5 py-6 text-center text-[0.82rem] text-[var(--t2)]">{d.empty}</p>
          ) : (
            <div className="overflow-x-auto rounded-[var(--r-xl)] border border-[var(--card-border)]">
              <table className="terminal-table w-full">
                <thead>
                  <tr>
                    <th>{d.ticker}</th>
                    <th>{d.reason}</th>
                    <th>{d.status}</th>
                    <th>{d.lastAsOf}</th>
                    <th className="text-right" aria-label={d.runServer} />
                  </tr>
                </thead>
                <tbody>
                  {queue.data!.map((q) => {
                    const busy = run.isPending && run.variables === q.ticker;
                    return (
                      <tr key={q.ticker}>
                        <td className="ticker">{q.ticker}</td>
                        <td className="text-[0.78rem] text-[var(--t2)]">{reasons[q.reason] ?? q.reason}</td>
                        <td>
                          <span className={`badge ${q.status === "missing" ? "badge-gray" : "badge-yellow"}`}>{statuses[q.status] ?? q.status}</span>
                        </td>
                        <td className="num">{shortDate(q.last_as_of)}</td>
                        <td className="text-right">
                          <button
                            type="button"
                            className="btn-ghost text-[0.75rem] inline-flex items-center gap-1.5"
                            disabled={run.isPending}
                            onClick={() => run.mutate(q.ticker)}
                          >
                            <Play size={12} aria-hidden /> {busy ? `${d.running}…` : d.runServer}
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section>
          <h2 className="label-md text-[var(--t1)] mb-3">{d.reports}</h2>
          {(reports.data ?? []).length === 0 ? (
            <p className="text-[0.82rem] text-[var(--t2)]">{d.noReports}</p>
          ) : (
            <div className="overflow-x-auto rounded-[var(--r-xl)] border border-[var(--card-border)]">
              <table className="terminal-table w-full">
                <thead>
                  <tr>
                    <th>{d.ticker}</th>
                    <th>{d.asOf}</th>
                    <th className="text-right">{d.composite}</th>
                    <th>{d.status}</th>
                    <th>{d.provider}</th>
                  </tr>
                </thead>
                <tbody>
                  {reports.data!.map((r) => (
                    <tr
                      key={r.id}
                      className="cursor-pointer"
                      aria-selected={selected === r.ticker}
                      style={selected === r.ticker ? { background: "var(--primary-soft)" } : undefined}
                      onClick={() => setSelected(r.ticker)}
                    >
                      <td className="ticker">{r.ticker}</td>
                      <td className="num">{shortDate(r.as_of)}</td>
                      <td className="num">{r.composite !== null ? num(r.composite, 2) : "–"}</td>
                      <td>
                        <div className="flex gap-1">
                          <span className={`badge ${r.accepted ? "badge-green" : "badge-yellow"}`}>{r.accepted ? d.accepted : d.rejected}</span>
                          {r.veto && <span className="badge badge-red">{d.veto}</span>}
                        </div>
                      </td>
                      <td className="text-[0.75rem] text-[var(--t2)]">{r.provider ?? "–"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>

      <section className="min-w-0" aria-live="polite">
        {selected && detail.isLoading && <div className="skeleton h-96 rounded-[var(--r-xl)]" />}
        {detail.data && <ReportView report={detail.data} />}
      </section>
    </div>
  );
}

function ReportView({ report }: { report: ReportDetail }) {
  const { t } = useI18n();
  const d = t.decision.research;
  const o = t.decision.orders;
  const rep = report.report;
  const pillars = d.pillars as Record<string, string>;

  return (
    <article className="rounded-[var(--r-xl)] border border-[var(--card-border)] bg-[var(--bg-card)] p-6 flex flex-col gap-6">
      <header className="flex flex-wrap items-baseline justify-between gap-3">
        <div>
          <h3 className="text-[1.15rem] font-semibold text-[var(--t1)]">
            <span className="mono">{rep.ticker}</span>
            {rep.company_name && <span className="text-[var(--t2)] font-normal ml-2">{rep.company_name}</span>}
          </h3>
          <p className="mono text-[0.72rem] text-[var(--t3)] mt-1">
            {shortDate(rep.as_of)} · {rep.provider ?? "–"} {rep.model ? `· ${rep.model}` : ""} · {report.assessment.distinct_sources} {d.sources}
          </p>
        </div>
        <div className="flex items-baseline gap-2">
          <span className="mono text-[1.6rem] font-semibold text-[var(--t1)]">{report.composite !== null ? num(report.composite, 2) : "–"}</span>
          <span className="mono text-[0.8rem] text-[var(--t3)]">/ 5</span>
        </div>
      </header>

      <div>
        <div className="label-sm text-[var(--t3)] mb-1">{o.thesis}</div>
        <p className="text-[0.86rem] leading-relaxed text-[var(--t1)] max-w-[70ch]">{rep.thesis}</p>
      </div>

      <ol className="flex flex-col divide-y divide-[var(--border)] border-y border-[var(--border)]">
        {PILLARS.map((key) => {
          const p = rep.pillars[key];
          return (
            <li key={key} className="py-3 grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-1.5">
              <span className="text-[0.82rem] font-medium text-[var(--t1)]">{pillars[key]}</span>
              <span className="mono text-[0.82rem] text-right">
                {p.status === "assessed" && p.score !== null ? (
                  <>
                    <span className="text-[var(--t1)]">{p.score}/5</span>
                    <span className="text-[var(--t3)] ml-2">{pct(p.confidence, 0)}</span>
                  </>
                ) : (
                  <span className="text-[var(--t3)]">{d.unknown}</span>
                )}
              </span>
              {p.summary && <p className="col-span-2 text-[0.78rem] text-[var(--t2)] max-w-[70ch]">{p.summary}</p>}
              {p.evidence.length > 0 && (
                <ul className="col-span-2 flex flex-col gap-1">
                  {p.evidence.map((e) => (
                    <li key={e.source_url + e.claim} className="text-[0.75rem] text-[var(--t2)] flex gap-2">
                      <a href={e.source_url} target="_blank" rel="noopener noreferrer nofollow" className="text-[var(--primary-container)] shrink-0 mt-[2px]" aria-label={e.source_title ?? e.source_url}>
                        <ExternalLink size={11} />
                      </a>
                      <span>
                        {e.claim}
                        <span className="mono text-[var(--t3)] ml-1.5">{e.source_title ?? ""} {e.published ? shortDate(e.published) : ""}</span>
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </li>
          );
        })}
      </ol>

      {rep.red_flags.length > 0 && (
        <div>
          <div className="label-sm text-[var(--red)] mb-2">{d.redFlags}</div>
          <ul className="flex flex-col gap-1.5">
            {rep.red_flags.map((f) => (
              <li key={f.evidence.claim} className="text-[0.78rem] text-[var(--t1)] flex gap-2 items-start">
                <span className={`badge ${f.severity === "high" ? "badge-red" : f.severity === "medium" ? "badge-yellow" : "badge-gray"}`}>{f.severity}</span>
                <span>{f.evidence.claim}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="grid gap-6 md:grid-cols-2">
        <div>
          <div className="label-sm text-[var(--t3)] mb-1">{o.killCriteria}</div>
          <ol className="list-decimal pl-5 text-[0.8rem] text-[var(--t1)] flex flex-col gap-0.5">
            {rep.kill_criteria.map((k) => <li key={k}>{k}</li>)}
          </ol>
        </div>
        {rep.catalysts.length > 0 && (
          <div>
            <div className="label-sm text-[var(--t3)] mb-1">{d.catalysts}</div>
            <ul className="text-[0.8rem] text-[var(--t1)] flex flex-col gap-0.5">
              {rep.catalysts.map((k) => <li key={k}>{k}</li>)}
            </ul>
          </div>
        )}
      </div>

      {report.assessment.issues.length > 0 && (
        <div>
          <div className="label-sm text-[var(--yellow)] mb-1">{d.issues}</div>
          <ul className="mono text-[0.72rem] text-[var(--t2)] flex flex-col gap-0.5">
            {report.assessment.issues.map((i) => <li key={i}>{i}</li>)}
          </ul>
        </div>
      )}
    </article>
  );
}
