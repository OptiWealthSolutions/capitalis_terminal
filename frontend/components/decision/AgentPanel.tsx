"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, KeyRound } from "lucide-react";
import toast from "react-hot-toast";
import { del, get, post } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { notifyError } from "./notify";
import type { AgentKey } from "./types";
import { shortDate } from "./format";

interface SetupInfo { repo_root: string; python: string; api_url: string }

function CodeBlock({ code }: { code: string }) {
  const { t } = useI18n();
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      toast.success(t.decision.agent.copied);
    } catch {
      /* clipboard denied: text stays selectable */
    }
  };
  return (
    <div className="relative group">
      <pre className="mono text-[0.72rem] leading-relaxed bg-[var(--bg-inner)] border border-[var(--card-border)] rounded-[var(--r-lg)] p-3 pr-10 overflow-x-auto whitespace-pre text-[var(--t1)]">{code}</pre>
      <button
        type="button"
        onClick={copy}
        aria-label={t.decision.agent.copy}
        className="absolute top-2 right-2 btn-ghost !p-1.5"
      >
        <Copy size={12} />
      </button>
    </div>
  );
}

export default function AgentPanel() {
  const { t } = useI18n();
  const d = t.decision.agent;
  const qc = useQueryClient();
  const [name, setName] = useState("gemini-cli");
  const [fresh, setFresh] = useState<AgentKey | null>(null);

  const keys = useQuery({ queryKey: ["decision", "agent-keys"], queryFn: () => get<AgentKey[]>("/decision/agent-keys") });
  const setup = useQuery({ queryKey: ["decision", "agent-setup"], queryFn: () => get<SetupInfo>("/decision/agent-keys/setup"), staleTime: Infinity });

  const create = useMutation({
    mutationFn: () => post<AgentKey>("/decision/agent-keys", { name, scopes: ["read", "research:write"] }),
    onSuccess: (k) => {
      setFresh(k);
      qc.invalidateQueries({ queryKey: ["decision", "agent-keys"] });
    },
    onError: notifyError,
  });
  const revoke = useMutation({
    mutationFn: (id: string) => del(`/decision/agent-keys/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["decision", "agent-keys"] }),
    onError: notifyError,
  });

  const snippets = useMemo(() => {
    const s = setup.data ?? { repo_root: "/path/to/capitalis_terminal", python: "python3", api_url: "http://127.0.0.1:8002" };
    const server = {
      command: s.python,
      args: ["-m", "integrations.capitalis_mcp.server"],
      cwd: s.repo_root,
      env: { CAPITALIS_API_URL: s.api_url },
      timeout: 180000,
    };
    const keyValue = fresh?.key ?? "cap_xxx";
    return {
      store: `mkdir -p ~/.capitalis && printf '%s' '${keyValue}' > ~/.capitalis/agent_key && chmod 600 ~/.capitalis/agent_key`,
      gemini: JSON.stringify({ mcpServers: { capitalis: server } }, null, 2),
      antigravity: JSON.stringify({ mcpServers: { capitalis: { command: server.command, args: server.args, cwd: server.cwd, env: server.env } } }, null, 2),
      usage: "/research_company ASML.AS\n/research_queue\n/monthly_review tracker:<portfolio-id>",
    };
  }, [setup.data, fresh]);

  return (
    <div className="grid gap-10 xl:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]">
      <section className="flex flex-col gap-5 min-w-0">
        <div>
          <h2 className="label-md text-[var(--t1)] mb-1">{d.title}</h2>
          <p className="text-[0.8rem] text-[var(--t2)] max-w-[65ch]">{d.intro}</p>
        </div>

        <form
          className="flex items-end gap-3"
          onSubmit={(e) => { e.preventDefault(); if (name.trim().length >= 2) create.mutate(); }}
        >
          <div className="flex flex-col gap-1.5 flex-1">
            <label htmlFor="agent-key-name" className="text-[0.75rem] font-medium text-[var(--t2)]">{d.name}</label>
            <input id="agent-key-name" className="input-field" value={name} maxLength={60} onChange={(e) => setName(e.target.value)} />
          </div>
          <button type="submit" className="btn-primary inline-flex items-center gap-2" disabled={create.isPending || name.trim().length < 2}>
            <KeyRound size={14} aria-hidden /> {d.create}
          </button>
        </form>

        {fresh?.key && (
          <div className="rounded-[var(--r-lg)] border border-[var(--primary-border)] bg-[var(--primary-soft)] p-4 flex flex-col gap-2" role="status">
            <span className="text-[0.78rem] text-[var(--t1)] font-medium">{d.copyOnce}</span>
            <CodeBlock code={fresh.key} />
          </div>
        )}

        {(keys.data ?? []).length === 0 ? (
          <p className="text-[0.8rem] text-[var(--t3)]">{d.empty}</p>
        ) : (
          <div className="overflow-x-auto rounded-[var(--r-xl)] border border-[var(--card-border)]">
            <table className="terminal-table w-full">
              <thead>
                <tr>
                  <th>{d.name}</th>
                  <th>Prefix</th>
                  <th>{d.lastUsed}</th>
                  <th aria-label={d.revoke} />
                </tr>
              </thead>
              <tbody>
                {keys.data!.map((k) => (
                  <tr key={k.id} style={k.revoked_at ? { opacity: 0.5 } : undefined}>
                    <td className="text-[0.8rem]">{k.name}</td>
                    <td className="mono text-[0.75rem]">{k.prefix}…</td>
                    <td className="num">{k.last_used_at ? shortDate(k.last_used_at) : d.never}</td>
                    <td className="text-right">
                      {k.revoked_at ? (
                        <span className="badge badge-gray">{d.revokedTag}</span>
                      ) : (
                        <button type="button" className="btn-ghost text-[0.75rem]" style={{ color: "var(--red)" }} disabled={revoke.isPending} onClick={() => revoke.mutate(k.id)}>
                          {d.revoke}
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="flex flex-col gap-4 min-w-0">
        <h2 className="label-md text-[var(--t1)]">{d.setup}</h2>
        <p className="text-[0.78rem] text-[var(--t2)] max-w-[70ch]">{d.backendNote}</p>
        <div className="flex flex-col gap-2"><span className="text-[0.78rem] font-medium">{d.step1}</span><CodeBlock code={snippets.store} /></div>
        <div className="flex flex-col gap-2"><span className="text-[0.78rem] font-medium">{d.step2}</span><CodeBlock code={snippets.gemini} /></div>
        <div className="flex flex-col gap-2"><span className="text-[0.78rem] font-medium">{d.step3}</span><CodeBlock code={snippets.antigravity} /></div>
        <div className="flex flex-col gap-2"><span className="text-[0.78rem] font-medium">{d.step4}</span><CodeBlock code={snippets.usage} /></div>
      </section>
    </div>
  );
}
