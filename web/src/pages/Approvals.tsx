import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api";
import { ApprovalCard, type DecisionPayload } from "../components/ApprovalCard";
import type { Approval, ApprovalListItem, DecisionResult } from "../types";

export function ApprovalsPage() {
  const [status, setStatus] = useState("pending");
  const { data, isLoading, error } = useQuery({
    queryKey: ["approvals", status],
    queryFn: () => api<ApprovalListItem[]>(`/approvals?status_filter=${status}`),
  });
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2">
        <h1 className="text-xl font-semibold">Approvals</h1>
        <select aria-label="status" className="rounded border p-1 text-sm" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="pending">pending</option>
          <option value="approved">approved</option>
          <option value="rejected">rejected</option>
        </select>
      </div>
      {isLoading && <p>Loading…</p>}
      {error && <p className="text-rose-700">{(error as Error).message}</p>}
      <ul className="space-y-2">
        {data?.map((a) => (
          <li key={a.approval_id} className="rounded-lg border bg-white p-3">
            <a className="font-mono text-indigo-700 underline" href={`#/approvals/${a.approval_id}`}>
              {a.approval_id}
            </a>{" "}
            · {a.action_count} action(s) · requested by {a.requester_id} · {new Date(a.created_at).toLocaleString()}
            {a.is_mine && <span className="ml-2 rounded bg-slate-100 px-2 text-xs">yours</span>}
            {a.can_decide && <span className="ml-2 rounded bg-emerald-100 px-2 text-xs text-emerald-800">you can decide</span>}
            {a.summary && <div className="text-sm italic text-slate-600">{a.summary}</div>}
          </li>
        ))}
        {data && data.length === 0 && <li className="text-slate-500">Nothing here.</li>}
      </ul>
    </div>
  );
}

export function ApprovalDetailPage({ id }: { id: string }) {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({ queryKey: ["approval", id], queryFn: () => api<Approval>(`/approvals/${id}`) });
  const decide = useMutation({
    mutationFn: (p: DecisionPayload) =>
      api<DecisionResult>(`/approvals/${id}/decision`, { method: "POST", body: JSON.stringify(p) }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["approval", id] });
      qc.invalidateQueries({ queryKey: ["approvals"] });
    },
  });
  if (isLoading) return <p>Loading…</p>;
  if (error) return <p className="text-rose-700">{(error as Error).message}</p>;
  if (!data) return null;
  return (
    <div className="space-y-4">
      {decide.data && (
        <div className="rounded-lg border border-emerald-300 bg-emerald-50 p-4 text-sm">
          <p className="font-semibold">Decision recorded: run {decide.data.status}</p>
          <p>
            {decide.data.results.filter((r) => r.ok).length} of {decide.data.results.length} approved action(s) executed.
          </p>
          {decide.data.answer && <pre className="mt-2 whitespace-pre-wrap font-sans">{decide.data.answer}</pre>}
        </div>
      )}
      {decide.error && <p role="alert" className="rounded bg-rose-50 p-3 text-rose-800">{(decide.error as Error).message}</p>}
      <ApprovalCard
        key={`${data.approval_id}:${data.status}:${data.eligibility ? "eligible" : "view"}`}
        approval={data}
        onDecide={(p) => decide.mutate(p)}
        busy={decide.isPending}
      />
      <a className="text-sm text-indigo-700 underline" href={`#/runs/${data.run_id}`}>
        Run {data.run_id}
      </a>
    </div>
  );
}
