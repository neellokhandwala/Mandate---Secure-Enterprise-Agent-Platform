import { useInfiniteQuery, useMutation } from "@tanstack/react-query";
import { Fragment, useState } from "react";
import { IconAudit, IconChevron } from "../components/icons";
import {
  Alert,
  Badge,
  Button,
  Card,
  EmptyState,
  Input,
  Mono,
  PageHeader,
  Select,
  Spinner,
  cx,
  tbl,
} from "../components/ui";
import { api } from "../lib/api";
import { ROLE_LABEL, fmtDate, titleCase } from "../lib/format";
import type { AuditEntry } from "../lib/types";

type Verify = { ok: boolean; checked: number; first_bad_id: number | null; reason: string | null };
type Page = { entries: AuditEntry[]; next_before_id: number | null };

const EVENTS = [
  "",
  "login",
  "run_started",
  "tool_call",
  "proposal_rejected",
  "approval_requested",
  "approval_decision",
  "user_created",
  "user_updated",
  "password_reset",
];

export function AuditPage() {
  const [filters, setFilters] = useState({ event: "", decision: "", actor_id: "", run_id: "" });
  const [open, setOpen] = useState<number | null>(null);
  const qs = new URLSearchParams(Object.entries(filters).filter(([, v]) => v.trim()) as [string, string][]);
  const query = useInfiniteQuery({
    queryKey: ["audit", qs.toString()],
    initialPageParam: null as number | null,
    queryFn: ({ pageParam }) => {
      const p = new URLSearchParams(qs);
      p.set("limit", "100");
      if (pageParam) p.set("before_id", String(pageParam));
      return api<Page>(`/audit?${p.toString()}`);
    },
    getNextPageParam: (last) => last.next_before_id,
  });
  const verify = useMutation({ mutationFn: () => api<Verify>("/audit/verify") });
  const rows = query.data?.pages.flatMap((p) => p.entries) ?? [];
  const set = (k: keyof typeof filters) => (v: string) => setFilters({ ...filters, [k]: v });

  return (
    <>
      <PageHeader
        title="Audit log"
        description="Append-only and hash-chained. Every row stores the hash of the row before it."
        actions={
          <Button variant="primary" onClick={() => verify.mutate()} disabled={verify.isPending}>
            <IconAudit size={14} /> {verify.isPending ? "Verifying…" : "Verify integrity"}
          </Button>
        }
      />
      {verify.data && (
        <div className="mb-4">
          {verify.data.ok ? (
            <Alert tone="success" title="Chain intact">
              {verify.data.checked.toLocaleString()} rows verified from the first entry to the latest.
            </Alert>
          ) : (
            <Alert tone="error" title={`Tampering detected at row ${verify.data.first_bad_id}`}>
              {verify.data.reason}
            </Alert>
          )}
        </div>
      )}
      {verify.error && (
        <div className="mb-4">
          <Alert tone="error">{(verify.error as Error).message}</Alert>
        </div>
      )}

      <Card>
        <div className="grid gap-2 border-b border-zinc-200 px-4 py-3 md:grid-cols-4">
          <Select aria-label="event" value={filters.event} onChange={(e) => set("event")(e.target.value)}>
            {EVENTS.map((e) => (
              <option key={e} value={e}>
                {e ? titleCase(e) : "All events"}
              </option>
            ))}
          </Select>
          <Select aria-label="decision" value={filters.decision} onChange={(e) => set("decision")(e.target.value)}>
            <option value="">All decisions</option>
            <option value="allowed">Allowed</option>
            <option value="denied">Denied</option>
            <option value="n/a">Not applicable</option>
          </Select>
          <Input
            aria-label="actor"
            placeholder="Actor (e.g. u_mgr_emea)"
            value={filters.actor_id}
            onChange={(e) => set("actor_id")(e.target.value)}
          />
          <Input
            aria-label="run"
            placeholder="Run ID"
            value={filters.run_id}
            onChange={(e) => set("run_id")(e.target.value)}
          />
        </div>
        {query.isLoading && <Spinner />}
        {query.error && (
          <div className="p-4">
            <Alert tone="error">{(query.error as Error).message}</Alert>
          </div>
        )}
        {!query.isLoading && rows.length === 0 && <EmptyState title="No matching entries" />}
        {rows.length > 0 && (
          <div className="overflow-x-auto">
            <table className={tbl.table}>
              <thead className={tbl.thead}>
                <tr>
                  <th className={tbl.th} />
                  <th className={`${tbl.th} text-right`}>#</th>
                  <th className={tbl.th}>Time</th>
                  <th className={tbl.th}>Event</th>
                  <th className={tbl.th}>Actor</th>
                  <th className={tbl.th}>Tool</th>
                  <th className={tbl.th}>Decision</th>
                  <th className={tbl.th}>Result</th>
                  <th className={tbl.th}>Source</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((e) => (
                  <Fragment key={e.id}>
                    <tr
                      className={cx(tbl.trHover, e.decision === "denied" && "bg-red-50/50")}
                      onClick={() => setOpen(open === e.id ? null : e.id)}
                    >
                      <td className={`${tbl.td} w-6 text-zinc-400`}>
                        <IconChevron size={12} className={cx("transition-transform", open === e.id && "rotate-90")} />
                      </td>
                      <td className={`${tbl.num} text-zinc-500`}>{e.id}</td>
                      <td className={`${tbl.td} whitespace-nowrap text-zinc-600`}>{fmtDate(e.ts)}</td>
                      <td className={`${tbl.td} whitespace-nowrap`}>{titleCase(e.event)}</td>
                      <td className={tbl.td}>
                        <Mono>{e.actor_id}</Mono>
                        <div className="text-[11px] text-zinc-500">{ROLE_LABEL[e.actor_role] ?? e.actor_role}</div>
                      </td>
                      <td className={tbl.td}>
                        {e.tool ? <Mono>{e.tool}</Mono> : <span className="text-zinc-400">–</span>}
                      </td>
                      <td className={tbl.td}>
                        <Badge tone={e.decision === "denied" ? "red" : e.decision === "allowed" ? "green" : "neutral"}>
                          {e.decision}
                        </Badge>
                      </td>
                      <td className={`${tbl.td} text-zinc-600`}>{e.result_status}</td>
                      <td className={`${tbl.td} whitespace-nowrap text-zinc-500`}>{e.source}</td>
                    </tr>
                    {open === e.id && (
                      <tr className="border-b border-zinc-100 bg-zinc-50">
                        <td />
                        <td colSpan={8} className="px-3 py-3">
                          <dl className="grid gap-x-6 gap-y-2 text-xs md:grid-cols-[120px_1fr]">
                            {e.detail && (
                              <>
                                <dt className="text-zinc-500">Detail</dt>
                                <dd>{e.detail}</dd>
                              </>
                            )}
                            <dt className="text-zinc-500">Arguments</dt>
                            <dd>
                              <pre className="whitespace-pre-wrap break-all font-mono text-[11px]">{e.args_json}</pre>
                            </dd>
                            <dt className="text-zinc-500">Run / trace</dt>
                            <dd>
                              <Mono>{e.run_id ?? "–"}</Mono> · <Mono>{e.trace_id ?? "–"}</Mono>
                            </dd>
                            <dt className="text-zinc-500">Previous hash</dt>
                            <dd>
                              <Mono className="break-all text-[11px]">{e.prev_hash}</Mono>
                            </dd>
                            <dt className="text-zinc-500">Row hash</dt>
                            <dd>
                              <Mono className="break-all text-[11px]">{e.row_hash}</Mono>
                            </dd>
                          </dl>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {query.hasNextPage && (
          <div className="border-t border-zinc-200 px-4 py-2.5 text-center">
            <Button size="sm" onClick={() => query.fetchNextPage()} disabled={query.isFetchingNextPage}>
              {query.isFetchingNextPage ? "Loading…" : "Load older entries"}
            </Button>
          </div>
        )}
      </Card>
    </>
  );
}
