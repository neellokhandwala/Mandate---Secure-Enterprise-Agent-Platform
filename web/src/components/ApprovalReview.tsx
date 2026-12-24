import { useMemo, useState } from "react";
import { TOOL_LABEL } from "../lib/format";
import type { Action, Approval } from "../lib/types";
import { IconDoc, IconLock } from "./icons";
import { Alert, Badge, Button, Card, Input, Mono, Textarea, cx } from "./ui";

export type DecisionPayload = {
  decision: "approve" | "reject";
  comment?: string;
  actions: { action_id: string; decision: "approve" | "reject"; edits?: Record<string, string> }[];
};

const EDITABLE: Record<string, string[]> = {
  send_followup_email: ["to", "subject", "body"],
  add_quote_note: ["note"],
  reassign_approver: ["new_approver_id"],
  update_quote_status: ["status"],
};
const FIELD_LABEL: Record<string, string> = {
  to: "Recipient",
  subject: "Subject",
  body: "Message",
  note: "Note",
  new_approver_id: "New approver",
  status: "Status",
};

function ActionRow(props: {
  action: Action;
  checked: boolean;
  disabled: boolean;
  onToggle: (v: boolean) => void;
  edits: Record<string, string>;
  onEdit: (field: string, value: string) => void;
}) {
  const { action, checked, disabled, onToggle, edits, onEdit } = props;
  const [editing, setEditing] = useState(false);
  const value = (f: string) => edits[f] ?? action.args[f] ?? "";
  const fields = EDITABLE[action.tool] ?? [];
  const edited = Object.keys(edits).length > 0 || action.edited;
  const body = action.args.body !== undefined ? value("body") : action.args.note !== undefined ? value("note") : null;

  return (
    <li
      className={cx("flex gap-3 px-4 py-3", checked && !disabled && "bg-brand-50/40")}
      data-testid={`action-${action.action_id}`}
    >
      <input
        type="checkbox"
        aria-label={`approve ${action.action_id}`}
        className="mt-1 h-4 w-4 shrink-0 accent-brand-600"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onToggle(e.target.checked)}
      />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone="violet">{TOOL_LABEL[action.tool] ?? action.tool}</Badge>
          {action.args.to && (
            <span className="text-[13px] text-zinc-600">
              to <span className="font-medium text-zinc-900">{value("to")}</span>
            </span>
          )}
          {action.args.new_approver_id && (
            <span className="text-[13px] text-zinc-600">
              to <Mono className="font-medium text-zinc-900">{value("new_approver_id")}</Mono>
            </span>
          )}
          {action.args.status && (
            <span className="text-[13px] text-zinc-600">
              set to <span className="font-medium text-zinc-900">{value("status")}</span>
            </span>
          )}
          {edited && <Badge tone="amber">Edited</Badge>}
          {!disabled && fields.length > 0 && (
            <Button size="sm" variant="ghost" className="ml-auto" onClick={() => setEditing(!editing)}>
              {editing ? "Done" : "Edit"}
            </Button>
          )}
        </div>

        {editing ? (
          <div className="mt-2 grid gap-2">
            {fields.map((f) => (
              <label key={f} className="block">
                <span className="mb-0.5 block text-[11px] font-medium text-zinc-600">{FIELD_LABEL[f] ?? f}</span>
                {f === "body" || f === "note" ? (
                  <Textarea
                    aria-label={`edit ${f}`}
                    rows={5}
                    value={value(f)}
                    onChange={(e) => onEdit(f, e.target.value)}
                  />
                ) : (
                  <Input aria-label={`edit ${f}`} value={value(f)} onChange={(e) => onEdit(f, e.target.value)} />
                )}
              </label>
            ))}
            <p className="text-[11px] text-zinc-500">
              Edited actions are validated again on the server before they run.
            </p>
          </div>
        ) : (
          <div className="mt-1.5 space-y-1">
            {action.args.subject && <div className="font-medium text-zinc-900">{value("subject")}</div>}
            {body && <p className="whitespace-pre-wrap text-zinc-600">{body}</p>}
          </div>
        )}

        <div className="mt-2 text-xs text-zinc-500">
          <span className="font-medium text-zinc-600">Rationale:</span> {action.rationale || "—"}
        </div>
        {action.sources.length > 0 && (
          <details className="group mt-1.5 text-xs">
            <summary className="flex cursor-pointer list-none items-center gap-1 text-zinc-600 hover:text-zinc-900">
              <IconDoc size={13} />
              {action.sources.length} source document{action.sources.length === 1 ? "" : "s"}:{" "}
              {action.sources.map((s) => s.doc_id).join(", ")}
            </summary>
            <ul className="mt-1.5 space-y-1.5">
              {action.sources.map((s) => (
                <li key={s.doc_id} className="rounded-md border border-zinc-200 bg-zinc-50 px-3 py-2">
                  <div className="flex items-center gap-2">
                    <Mono className="font-medium text-zinc-800">{s.doc_id}</Mono>
                    <span className="text-zinc-700">{s.title}</span>
                  </div>
                  <p className="mt-1 whitespace-pre-wrap text-zinc-600">{s.snippet}</p>
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>
    </li>
  );
}

export function ApprovalReview({
  approval,
  onDecide,
  busy = false,
}: {
  approval: Approval;
  onDecide: (p: DecisionPayload) => void;
  busy?: boolean;
}) {
  const eligible = (qid: string) => approval.eligibility?.[qid]?.allowed ?? false;
  const canDecide = approval.status === "pending" && !approval.is_mine && approval.eligibility !== null;
  const [selected, setSelected] = useState<Record<string, boolean>>(() =>
    Object.fromEntries(approval.actions.map((a) => [a.action_id, canDecide && eligible(a.quote_id)])),
  );
  const [edits, setEdits] = useState<Record<string, Record<string, string>>>({});
  const [comment, setComment] = useState("");

  const byQuote = useMemo(() => {
    const m = new Map<string, Action[]>();
    for (const a of approval.actions) m.set(a.quote_id, [...(m.get(a.quote_id) ?? []), a]);
    return [...m.entries()];
  }, [approval.actions]);
  const count = Object.values(selected).filter(Boolean).length;

  const approve = () =>
    onDecide({
      decision: "approve",
      comment: comment || undefined,
      actions: approval.actions.map((a) => ({
        action_id: a.action_id,
        decision: selected[a.action_id] ? "approve" : "reject",
        ...(edits[a.action_id] && selected[a.action_id] ? { edits: edits[a.action_id] } : {}),
      })),
    });

  return (
    <div className="space-y-4">
      {approval.is_mine && approval.status === "pending" && (
        <Alert tone="info" title="Waiting for another approver">
          You requested these actions. Separation of duties: a different, authorised person must approve them.
        </Alert>
      )}
      {!approval.is_mine && approval.status === "pending" && approval.eligibility === null && (
        <Alert tone="warning" title="View only">
          Your role cannot approve this request.
        </Alert>
      )}

      {byQuote.map(([qid, actions]) => {
        const ok = eligible(qid);
        const allOn = actions.every((a) => selected[a.action_id]);
        return (
          <Card key={qid}>
            <div className="flex items-center gap-3 border-b border-zinc-200 px-4 py-2.5">
              {canDecide && (
                <input
                  type="checkbox"
                  aria-label={`select all for ${qid}`}
                  className="h-4 w-4 accent-brand-600"
                  disabled={!ok}
                  checked={ok && allOn}
                  onChange={(e) =>
                    setSelected({
                      ...selected,
                      ...Object.fromEntries(actions.map((a) => [a.action_id, e.target.checked])),
                    })
                  }
                />
              )}
              <Mono className="text-[13px] font-semibold">{qid}</Mono>
              <span className="text-xs text-zinc-500">
                {actions.length} action{actions.length === 1 ? "" : "s"}
              </span>
              {approval.eligibility && (
                <span className="ml-auto">
                  {ok ? (
                    <Badge tone="green">You may approve</Badge>
                  ) : (
                    <Badge tone="red">
                      <IconLock size={11} /> Not eligible: {approval.eligibility[qid]?.reason ?? "unknown"}
                    </Badge>
                  )}
                </span>
              )}
            </div>
            <ul className="divide-y divide-zinc-100">
              {actions.map((a) => (
                <ActionRow
                  key={a.action_id}
                  action={a}
                  checked={!!selected[a.action_id]}
                  disabled={!canDecide || !ok}
                  onToggle={(v) => setSelected({ ...selected, [a.action_id]: v })}
                  edits={edits[a.action_id] ?? {}}
                  onEdit={(f, v) => setEdits({ ...edits, [a.action_id]: { ...(edits[a.action_id] ?? {}), [f]: v } })}
                />
              ))}
            </ul>
          </Card>
        );
      })}

      {canDecide && (
        <div className="sticky bottom-0 -mx-1 rounded-lg border border-zinc-200 bg-white/95 px-4 py-3 shadow-sm backdrop-blur">
          <div className="flex flex-wrap items-center gap-3">
            <span className="text-[13px] text-zinc-600 tabular-nums">
              <span className="font-semibold text-zinc-900">{count}</span> of {approval.actions.length} selected
            </span>
            <Input
              aria-label="comment"
              className="min-w-[240px] flex-1"
              placeholder="Comment for the audit trail (optional)"
              value={comment}
              onChange={(e) => setComment(e.target.value)}
            />
            <Button
              variant="danger"
              disabled={busy}
              onClick={() => onDecide({ decision: "reject", comment: comment || undefined, actions: [] })}
            >
              Reject all
            </Button>
            <Button variant="primary" disabled={busy || count === 0} onClick={approve}>
              {busy ? "Submitting…" : `Approve ${count} selected`}
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
