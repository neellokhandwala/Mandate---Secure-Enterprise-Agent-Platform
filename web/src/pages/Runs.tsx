import { useQuery } from "@tanstack/react-query";
import { FindingsTable, QuotesTable } from "../components/Results";
import { IconArrowLeft } from "../components/icons";
import {
  Alert,
  Badge,
  Card,
  CardHeader,
  EmptyState,
  Mono,
  PageHeader,
  Spinner,
  Stat,
  StatusBadge,
  tbl,
} from "../components/ui";
import { api } from "../lib/api";
import { STEP_LABEL, TOOL_LABEL, fmtCost, fmtDate, fmtDuration, fmtNumber, titleCase } from "../lib/format";
import { navigate } from "../lib/router";
import type { Approval, Report, Run, RunEvent } from "../lib/types";

export function RunsPage() {
  const { data, isLoading, error } = useQuery({ queryKey: ["runs"], queryFn: () => api<Run[]>("/runs") });
  return (
    <>
      <PageHeader
        title="Run history"
        description="Your recent requests with their status, token usage, estimated cost and latency."
      />
      <Card>
        {isLoading && <Spinner />}
        {error && (
          <div className="p-4">
            <Alert tone="error">{(error as Error).message}</Alert>
          </div>
        )}
        {data && data.length === 0 && (
          <EmptyState title="No runs yet" description="Ask the assistant a question to start." />
        )}
        {data && data.length > 0 && (
          <div className="overflow-x-auto">
            <table className={tbl.table}>
              <thead className={tbl.thead}>
                <tr>
                  <th className={tbl.th}>Started</th>
                  <th className={tbl.th}>Request</th>
                  <th className={tbl.th}>Status</th>
                  <th className={`${tbl.th} text-right`}>Tool calls</th>
                  <th className={`${tbl.th} text-right`}>Tokens</th>
                  <th className={`${tbl.th} text-right`}>Est. cost</th>
                  <th className={`${tbl.th} text-right`}>Latency</th>
                </tr>
              </thead>
              <tbody>
                {data.map((r) => (
                  <tr key={r.run_id} className={tbl.trHover} onClick={() => navigate(`/runs/${r.run_id}`)}>
                    <td className={`${tbl.td} whitespace-nowrap text-zinc-600`}>{fmtDate(r.created_at)}</td>
                    <td className={`${tbl.td} w-full max-w-0`}>
                      <div className="truncate" title={r.request}>
                        {r.request}
                      </div>
                      <Mono className="text-[11px] text-zinc-400">{r.run_id}</Mono>
                    </td>
                    <td className={`${tbl.td} whitespace-nowrap`}>
                      <StatusBadge status={r.status} />
                    </td>
                    <td className={tbl.num}>{r.tool_calls}</td>
                    <td className={tbl.num}>{fmtNumber(r.input_tokens + r.output_tokens)}</td>
                    <td className={tbl.num}>{fmtCost(r.est_cost_usd)}</td>
                    <td className={tbl.num}>{fmtDuration(r.latency_ms)}</td>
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

function eventLabel(e: RunEvent): string {
  if (e.kind === "node") return STEP_LABEL[e.name] ?? e.name;
  if (e.kind === "tool") return TOOL_LABEL[e.name] ?? e.name;
  if (e.kind === "llm") return `Model · ${e.name}`;
  return titleCase(e.name);
}

function eventDetail(e: RunEvent): string {
  const d = e.data ?? {};
  if (e.kind === "tool") return d.decision === "denied" ? `Blocked: ${d.reason}` : `${d.decision} · ${d.status ?? ""}`;
  if (e.kind === "llm")
    return `${d.input_tokens} in / ${d.output_tokens} out${d.estimated ? " (est.)" : ""} · ${d.model}`;
  return Object.entries(d)
    .map(([k, v]) => `${k.replace(/_/g, " ")}: ${typeof v === "object" ? JSON.stringify(v) : String(v)}`)
    .join(" · ");
}

export function RunDetailPage({ id }: { id: string }) {
  const { data, isLoading, error } = useQuery({
    queryKey: ["run", id],
    queryFn: () => api<{ run: Run; events: RunEvent[]; approval: Approval | null }>(`/runs/${id}`),
  });
  const back = (
    <a
      href="#/runs"
      className="mb-3 inline-flex items-center gap-1 text-xs font-medium text-zinc-500 hover:text-zinc-900"
    >
      <IconArrowLeft size={14} /> Run history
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
  const { run, events, approval } = data;
  const report = [...events].reverse().find((e) => e.kind === "report")?.data as Report | undefined;
  const timeline = events.filter((e) => e.kind !== "report");

  return (
    <>
      {back}
      <PageHeader
        title="Run details"
        description={<Mono>{run.run_id}</Mono>}
        actions={<StatusBadge status={run.status} />}
      />
      <Card className="mb-4 px-4 py-3">
        <div className="text-[11px] font-medium uppercase tracking-wide text-zinc-500">Request</div>
        <p className="mt-1 text-zinc-800">{run.request}</p>
      </Card>
      <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Latency" value={fmtDuration(run.latency_ms)} hint={`${run.tool_calls} tool calls`} />
        <Stat
          label="Tokens"
          value={fmtNumber(run.input_tokens + run.output_tokens)}
          hint={`${fmtNumber(run.input_tokens)} in · ${fmtNumber(run.output_tokens)} out`}
        />
        <Stat label="Estimated cost" value={fmtCost(run.est_cost_usd)} hint="placeholder prices" />
        <Stat label="Model" value={run.llm_model} hint={`${run.llm_provider} · prompt ${run.prompt_version}`} />
      </div>
      {run.error && (
        <div className="mb-4">
          <Alert tone="error">{run.error}</Alert>
        </div>
      )}
      {approval && (
        <div className="mb-4">
          <Alert
            tone={approval.status === "pending" ? "warning" : approval.status === "approved" ? "success" : "info"}
            title={`Approval request ${approval.approval_id}: ${approval.status}`}
            actions={
              <a
                className="text-xs font-medium text-brand-700 hover:underline"
                href={`#/approvals/${approval.approval_id}`}
              >
                Open
              </a>
            }
          >
            {approval.decided_by
              ? `Decided by ${approval.decided_by} on ${fmtDate(approval.decided_at)}.`
              : "Waiting for a decision."}
          </Alert>
        </div>
      )}
      <div className="space-y-4">
        {report?.findings && report.findings.length > 0 && <FindingsTable findings={report.findings} />}
        {run.answer && (
          <Card>
            <CardHeader title="Response" />
            <pre className="whitespace-pre-wrap px-4 py-3 font-sans text-[13px] leading-6 text-zinc-800">
              {run.answer}
            </pre>
          </Card>
        )}
        {report?.quotes && report.quotes.length > 0 && (
          <QuotesTable quotes={report.quotes} total={report.total_matches ?? report.quotes.length} />
        )}
        <Card>
          <CardHeader title="Timeline" description={`Trace ${run.trace_id ?? "–"}`} />
          <table className={tbl.table}>
            <thead className={tbl.thead}>
              <tr>
                <th className={tbl.th}>Step</th>
                <th className={tbl.th}>Type</th>
                <th className={tbl.th}>Detail</th>
                <th className={`${tbl.th} text-right`}>Duration</th>
              </tr>
            </thead>
            <tbody>
              {timeline.map((e) => (
                <tr key={e.id} className={`${tbl.tr} ${e.data?.decision === "denied" ? "bg-red-50/60" : ""}`}>
                  <td className={`${tbl.td} whitespace-nowrap font-medium`}>{eventLabel(e)}</td>
                  <td className={tbl.td}>
                    <Badge tone={e.kind === "node" ? "blue" : e.data?.decision === "denied" ? "red" : "neutral"}>
                      {e.kind}
                    </Badge>
                  </td>
                  <td className={`${tbl.td} max-w-xl break-words text-xs text-zinc-600`}>{eventDetail(e)}</td>
                  <td className={tbl.num}>{fmtDuration(e.latency_ms)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      </div>
    </>
  );
}
