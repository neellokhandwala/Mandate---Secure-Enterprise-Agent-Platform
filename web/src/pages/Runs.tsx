import { useQuery } from "@tanstack/react-query";
import { api } from "../api";
import type { Approval, Run, RunEvent } from "../types";

export function RunsPage() {
  const { data, isLoading } = useQuery({ queryKey: ["runs"], queryFn: () => api<Run[]>("/runs") });
  return (
    <div className="space-y-3">
      <h1 className="text-xl font-semibold">My runs</h1>
      {isLoading && <p>Loading…</p>}
      <table className="w-full text-left text-sm [&_td]:px-2 [&_td]:py-1 [&_th]:px-2">
        <thead className="text-xs uppercase text-slate-500">
          <tr>
            <th>Run</th><th>Status</th><th>Request</th><th>Tokens</th><th>Est. cost</th><th>Latency</th>
          </tr>
        </thead>
        <tbody>
          {data?.map((r) => (
            <tr key={r.run_id} className="border-t">
              <td><a className="font-mono text-indigo-700 underline" href={`#/runs/${r.run_id}`}>{r.run_id}</a></td>
              <td>{r.status}</td>
              <td className="max-w-md truncate">{r.request}</td>
              <td>{r.input_tokens + r.output_tokens}</td>
              <td>${Number(r.est_cost_usd).toFixed(4)}</td>
              <td>{r.latency_ms ?? "–"} ms</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function RunDetailPage({ id }: { id: string }) {
  const { data, isLoading, error } = useQuery({
    queryKey: ["run", id],
    queryFn: () => api<{ run: Run; events: RunEvent[]; approval: Approval | null }>(`/runs/${id}`),
  });
  if (isLoading) return <p>Loading…</p>;
  if (error) return <p className="text-rose-700">{(error as Error).message}</p>;
  if (!data) return null;
  const { run, events, approval } = data;
  const stat = (label: string, value: string | number) => (
    <div className="rounded-lg border bg-white p-3">
      <div className="text-xs uppercase text-slate-500">{label}</div>
      <div className="font-semibold">{value}</div>
    </div>
  );
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Run <span className="font-mono">{run.run_id}</span></h1>
      <p className="text-sm italic text-slate-600">“{run.request}”</p>
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        {stat("Status", run.status)}
        {stat("Model", `${run.llm_provider}/${run.llm_model} (prompt ${run.prompt_version})`)}
        {stat("Tokens in / out", `${run.input_tokens} / ${run.output_tokens}`)}
        {stat("Estimated cost", `$${Number(run.est_cost_usd).toFixed(6)}`)}
        {stat("Latency", `${run.latency_ms ?? "–"} ms`)}
        {stat("Tool calls", run.tool_calls)}
        {stat("Intent", run.intent ?? "–")}
        {stat("Trace id", run.trace_id ?? "–")}
      </div>
      {approval && (
        <p className="text-sm">
          Approval <a className="font-mono text-indigo-700 underline" href={`#/approvals/${approval.approval_id}`}>{approval.approval_id}</a>:{" "}
          {approval.status}
          {approval.decided_by && ` by ${approval.decided_by}`}
        </p>
      )}
      {run.answer && <pre className="whitespace-pre-wrap rounded-lg border bg-white p-4 font-sans text-sm">{run.answer}</pre>}
      {run.error && <p className="rounded bg-rose-50 p-3 text-rose-800">{run.error}</p>}
      <h2 className="font-semibold">Steps</h2>
      <table className="w-full text-left text-xs [&_td]:px-2 [&_td]:py-1 [&_th]:px-2">
        <thead className="uppercase text-slate-500">
          <tr><th>#</th><th>Kind</th><th>Name</th><th>Latency</th><th>Detail</th></tr>
        </thead>
        <tbody>
          {events.map((e) => (
            <tr key={e.id} className={`border-t ${e.data?.decision === "denied" ? "bg-rose-50" : ""}`}>
              <td>{e.id}</td>
              <td>{e.kind}</td>
              <td className="font-mono">{e.name}</td>
              <td>{e.latency_ms ?? ""}</td>
              <td className="max-w-xl truncate font-mono">{JSON.stringify(e.data)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
