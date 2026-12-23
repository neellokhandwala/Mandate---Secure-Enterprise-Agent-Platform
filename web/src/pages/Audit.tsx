import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api";
import type { AuditEntry } from "../types";

type Verify = { ok: boolean; checked: number; first_bad_id: number | null; reason: string | null };

export function AuditPage() {
  const [filters, setFilters] = useState({ run_id: "", actor_id: "", event: "", decision: "" });
  const qs = new URLSearchParams(Object.entries(filters).filter(([, v]) => v) as [string, string][]).toString();
  const { data, isLoading, error } = useQuery({
    queryKey: ["audit", qs],
    queryFn: () => api<{ entries: AuditEntry[] }>(`/audit?limit=200${qs ? `&${qs}` : ""}`),
  });
  const verify = useMutation({ mutationFn: () => api<Verify>("/audit/verify") });

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="text-xl font-semibold">Audit log</h1>
        <span className="text-xs text-slate-500">append-only, hash-chained</span>
        <button className="ml-auto rounded bg-slate-800 px-3 py-1.5 text-sm text-white" onClick={() => verify.mutate()}>
          Verify chain
        </button>
      </div>
      {verify.data && (
        <p role="status" className={`rounded p-2 text-sm ${verify.data.ok ? "bg-emerald-50 text-emerald-800" : "bg-rose-50 text-rose-800"}`}>
          {verify.data.ok
            ? `Chain intact: ${verify.data.checked} rows verified.`
            : `TAMPERING DETECTED at row ${verify.data.first_bad_id}: ${verify.data.reason}`}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        {(["run_id", "actor_id", "event", "decision"] as const).map((k) => (
          <input
            key={k}
            aria-label={k}
            placeholder={k}
            className="rounded border p-1 text-sm"
            value={filters[k]}
            onChange={(e) => setFilters({ ...filters, [k]: e.target.value })}
          />
        ))}
      </div>
      {isLoading && <p>Loading…</p>}
      {error && <p className="text-rose-700">{(error as Error).message}</p>}
      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs [&_td]:px-2 [&_td]:py-1 [&_th]:px-2">
          <thead className="uppercase text-slate-500">
            <tr>
              <th>id</th><th>time</th><th>source</th><th>event</th><th>actor</th><th>tool</th><th>decision</th>
              <th>status</th><th>run</th><th>trace</th><th>args (redacted)</th><th>detail</th>
            </tr>
          </thead>
          <tbody>
            {data?.entries.map((e) => (
              <tr key={e.id} className={`border-t align-top ${e.decision === "denied" ? "bg-rose-50" : ""}`}>
                <td>{e.id}</td>
                <td className="whitespace-nowrap">{new Date(e.ts).toLocaleString()}</td>
                <td>{e.source}</td>
                <td>{e.event}</td>
                <td>{e.actor_id} <span className="text-slate-500">({e.actor_role})</span></td>
                <td className="font-mono">{e.tool}</td>
                <td>{e.decision}</td>
                <td>{e.result_status}</td>
                <td className="font-mono">{e.run_id}</td>
                <td className="font-mono">{e.trace_id?.slice(0, 8)}</td>
                <td className="max-w-xs truncate font-mono">{e.args_json}</td>
                <td className="max-w-xs truncate">{e.detail}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
