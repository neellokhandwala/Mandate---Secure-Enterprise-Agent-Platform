import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApprovalReview, type DecisionPayload } from "../components/ApprovalReview";
import { IconArrowLeft } from "../components/icons";
import { Alert, Card, EmptyState, Mono, PageHeader, Spinner, StatusBadge, cx, tbl } from "../components/ui";
import { api } from "../lib/api";
import { ROLE_LABEL, TOOL_LABEL, fmtDate } from "../lib/format";
import { navigate } from "../lib/router";
import type { Approval, ApprovalListItem, DecisionResult } from "../lib/types";

const TABS = [
  ["pending", "Pending"],
  ["approved", "Approved"],
  ["rejected", "Rejected"],
] as const;

export function ApprovalsPage() {
  const [status, setStatus] = useState<string>("pending");
  const { data, isLoading, error } = useQuery({
    queryKey: ["approvals", status],
    queryFn: () => api<ApprovalListItem[]>(`/approvals?status_filter=${status}`),
  });
  return (
    <>
      <PageHeader
        title="Approvals"
        description="Requests you raised, and requests waiting for your decision. You can never approve your own request."
      />
      <div className="mb-3 flex gap-1 border-b border-zinc-200" role="tablist">
        {TABS.map(([key, label]) => (
          <button
            key={key}
            role="tab"
            aria-selected={status === key}
            onClick={() => setStatus(key)}
            className={cx(
              "-mb-px border-b-2 px-3 py-2 text-[13px] font-medium",
              status === key
                ? "border-brand-600 text-zinc-900"
                : "border-transparent text-zinc-500 hover:text-zinc-800",
            )}
          >
            {label}
          </button>
        ))}
      </div>
      <Card>
        {isLoading && <Spinner />}
        {error && (
          <div className="p-4">
            <Alert tone="error">{(error as Error).message}</Alert>
          </div>
        )}
        {data && data.length === 0 && <EmptyState title={`No ${status} requests`} />}
        {data && data.length > 0 && (
          <div className="overflow-x-auto">
            <table className={tbl.table}>
              <thead className={tbl.thead}>
                <tr>
                  <th className={tbl.th}>Request</th>
                  <th className={tbl.th}>Requested by</th>
                  <th className={tbl.th}>Summary</th>
                  <th className={`${tbl.th} text-right`}>Actions</th>
                  <th className={tbl.th}>Created</th>
                  <th className={tbl.th}>Status</th>
                </tr>
              </thead>
              <tbody>
                {data.map((a) => (
                  <tr
                    key={a.approval_id}
                    className={tbl.trHover}
                    onClick={() => navigate(`/approvals/${a.approval_id}`)}
                  >
                    <td className={tbl.td}>
                      <a
                        href={`#/approvals/${a.approval_id}`}
                        className="font-mono text-[12px] font-medium text-brand-700 hover:underline"
                      >
                        {a.approval_id}
                      </a>
                    </td>
                    <td className={`${tbl.td} whitespace-nowrap`}>
                      <Mono>{a.requester_id}</Mono>
                      {a.is_mine && <span className="ml-1.5 text-[11px] text-zinc-500">(you)</span>}
                    </td>
                    <td className={`${tbl.td} w-full max-w-0`}>
                      <div className="truncate text-zinc-600" title={a.summary ?? ""}>
                        {a.summary}
                      </div>
                    </td>
                    <td className={tbl.num}>{a.action_count}</td>
                    <td className={`${tbl.td} whitespace-nowrap text-zinc-600`}>{fmtDate(a.created_at)}</td>
                    <td className={`${tbl.td} whitespace-nowrap`}>
                      {a.status === "pending" && a.can_decide ? (
                        <span className="text-xs font-medium text-brand-700">Needs your decision</span>
                      ) : (
                        <StatusBadge status={a.status} />
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}

export function ApprovalDetailPage({ id }: { id: string }) {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({
    queryKey: ["approval", id],
    queryFn: () => api<Approval>(`/approvals/${id}`),
  });
  const decide = useMutation({
    mutationFn: (p: DecisionPayload) =>
      api<DecisionResult>(`/approvals/${id}/decision`, { method: "POST", body: JSON.stringify(p) }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["approval", id] });
      qc.invalidateQueries({ queryKey: ["approvals"] });
    },
  });

  const back = (
    <a
      href="#/approvals"
      className="mb-3 inline-flex items-center gap-1 text-xs font-medium text-zinc-500 hover:text-zinc-900"
    >
      <IconArrowLeft size={14} /> Approvals
    </a>
  );
  if (isLoading)
    return (
      <>
        {back}
        <Spinner />
      </>
    );
  if (error)
    return (
      <>
        {back}
        <Alert tone="error">{(error as Error).message}</Alert>
      </>
    );
  if (!data) return null;

  const tools = [...new Set(data.actions.map((a) => TOOL_LABEL[a.tool] ?? a.tool))].join(", ");
  const result = decide.data;
  return (
    <>
      {back}
      <PageHeader
        title={`Request ${data.approval_id}`}
        description={
          <>
            {data.actions.length} action{data.actions.length === 1 ? "" : "s"} ({tools}) requested by{" "}
            <Mono>{data.requester_id}</Mono> ({ROLE_LABEL[data.requester_role] ?? data.requester_role}) on{" "}
            {fmtDate(data.created_at)}
          </>
        }
        actions={
          <>
            <StatusBadge status={data.status} />
            <a href={`#/runs/${data.run_id}`} className="text-xs font-medium text-brand-700 hover:underline">
              View run
            </a>
          </>
        }
      />
      {data.summary && (
        <Card className="mb-4 px-4 py-3">
          <div className="text-[11px] font-medium uppercase tracking-wide text-zinc-500">Original request</div>
          <p className="mt-1 text-zinc-800">{data.summary}</p>
        </Card>
      )}
      {data.status !== "pending" && data.decided_by && (
        <div className="mb-4">
          <Alert
            tone={data.status === "approved" ? "success" : "info"}
            title={`${data.status === "approved" ? "Approved" : "Rejected"} by ${data.decided_by}`}
          >
            {fmtDate(data.decided_at)}
            {data.decision_comment ? ` · “${data.decision_comment}”` : ""}
          </Alert>
        </div>
      )}
      {result && (
        <div className="mb-4">
          <Alert
            tone={result.results.every((r) => r.ok) ? "success" : "warning"}
            title={
              result.status === "rejected"
                ? "Request rejected. Nothing was changed."
                : `${result.results.filter((r) => r.ok).length} of ${result.results.length} approved actions executed`
            }
          >
            {result.results.some((r) => !r.ok) &&
              result.results
                .filter((r) => !r.ok)
                .map((r) => `${r.quote_id} ${TOOL_LABEL[r.tool] ?? r.tool}: ${r.error}`)
                .join("; ")}
          </Alert>
        </div>
      )}
      {decide.error && (
        <div className="mb-4">
          <Alert tone="error" title="Decision not recorded">
            {(decide.error as Error).message}
          </Alert>
        </div>
      )}
      <ApprovalReview
        key={`${data.approval_id}:${data.status}:${data.eligibility ? "eligible" : "view"}`}
        approval={data}
        onDecide={(p) => decide.mutate(p)}
        busy={decide.isPending}
      />
    </>
  );
}
