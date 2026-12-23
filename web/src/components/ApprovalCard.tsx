import { useMemo, useState } from "react";
import type { Action, Approval } from "../types";

export type DecisionPayload = {
  decision: "approve" | "reject";
  comment?: string;
  actions: { action_id: string; decision: "approve" | "reject"; edits?: Record<string, string> }[];
};

const TOOL_LABEL: Record<string, string> = {
  send_followup_email: "Send email",
  add_quote_note: "Add note",
  reassign_approver: "Reassign approver",
  update_quote_status: "Update status",
};
const EDITABLE: Record<string, string[]> = {
  send_followup_email: ["to", "subject", "body"],
  add_quote_note: ["note"],
  reassign_approver: ["new_approver_id"],
  update_quote_status: ["status"],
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
  const fields = EDITABLE[action.tool] ?? [];
  return (
    <li className="rounded-lg border border-slate-200 bg-white p-3" data-testid={`action-${action.action_id}`}>
      <div className="flex items-start gap-3">
        <input
          type="checkbox"
          aria-label={`approve ${action.action_id}`}
          className="mt-1"
          checked={checked}
          disabled={disabled}
          onChange={(e) => onToggle(e.target.checked)}
        />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded bg-indigo-100 px-2 py-0.5 text-xs font-semibold text-indigo-800">
              {TOOL_LABEL[action.tool] ?? action.tool}
            </span>
            {action.args.to && <span className="text-sm">to <strong>{edits.to ?? action.args.to}</strong></span>}
            {action.args.new_approver_id && (
              <span className="text-sm">new approver <strong>{edits.new_approver_id ?? action.args.new_approver_id}</strong></span>
            )}
            {action.args.status && <span className="text-sm">status <strong>{action.args.status}</strong></span>}
            {action.edited && <span className="text-xs text-amber-700">edited</span>}
            {!disabled && fields.length > 0 && (
              <button type="button" className="ml-auto text-xs text-indigo-700 underline" onClick={() => setEditing(!editing)}>
                {editing ? "done" : "edit"}
              </button>
            )}
          </div>
          {editing ? (
            <div className="mt-2 space-y-2">
              {fields.map((f) => (
                <label key={f} className="block text-xs text-slate-600">
                  {f}
                  {f === "body" || f === "note" ? (
                    <textarea
                      aria-label={`edit ${f}`}
                      className="mt-1 w-full rounded border p-1 text-sm"
                      rows={4}
                      value={edits[f] ?? action.args[f] ?? ""}
                      onChange={(e) => onEdit(f, e.target.value)}
                    />
                  ) : (
                    <input
                      aria-label={`edit ${f}`}
                      className="mt-1 w-full rounded border p-1 text-sm"
                      value={edits[f] ?? action.args[f] ?? ""}
                      onChange={(e) => onEdit(f, e.target.value)}
                    />
                  )}
                </label>
              ))}
            </div>
          ) : (
            <div className="mt-1 text-sm text-slate-700">
              {action.args.subject && <div className="font-medium">{edits.subject ?? action.args.subject}</div>}
              {(action.args.body || action.args.note) && (
                <p className="whitespace-pre-wrap text-slate-600">{edits.body ?? edits.note ?? action.args.body ?? action.args.note}</p>
              )}
            </div>
          )}
          <p className="mt-1 text-xs text-slate-500">Why: {action.rationale}</p>
          {action.sources.length > 0 && (
            <details className="mt-1 text-xs" open>
              <summary className="cursor-pointer text-slate-600">Source documents ({action.sources.length})</summary>
              <ul className="mt-1 space-y-1">
                {action.sources.map((s) => (
                  <li key={s.doc_id} className="rounded bg-slate-50 p-2">
                    <span className="font-mono text-slate-700">{s.doc_id}</span> {s.title}
                    <div className="text-slate-500">{s.snippet}</div>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
      </div>
    </li>
  );
}

export function ApprovalCard({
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
    Object.fromEntries(approval.actions.map((a) => [a.action_id, eligible(a.quote_id)])),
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
    <section className="space-y-4">
      <header className="rounded-lg border border-slate-200 bg-white p-4">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-lg font-semibold">Approval {approval.approval_id}</h2>
          <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs uppercase">{approval.status}</span>
        </div>
        <p className="mt-1 text-sm text-slate-600">
          Requested by <strong>{approval.requester_id}</strong> ({approval.requester_role}) · {approval.actions.length} action(s)
        </p>
        {approval.summary && <p className="mt-2 text-sm italic text-slate-700">“{approval.summary}”</p>}
        {approval.is_mine && approval.status === "pending" && (
          <p className="mt-2 rounded bg-amber-50 p-2 text-sm text-amber-800">
            You requested these actions. A different, authorised person must approve them (separation of duties).
          </p>
        )}
      </header>

      {byQuote.map(([qid, actions]) => (
        <div key={qid} className="space-y-2">
          <div className="flex items-center gap-2">
            <h3 className="font-mono text-sm font-semibold">{qid}</h3>
            {approval.eligibility && (
              <span className={`text-xs ${eligible(qid) ? "text-emerald-700" : "text-rose-700"}`}>
                {eligible(qid) ? "you may approve" : `not eligible: ${approval.eligibility[qid]?.reason ?? "unknown"}`}
              </span>
            )}
          </div>
          <ul className="space-y-2">
            {actions.map((a) => (
              <ActionRow
                key={a.action_id}
                action={a}
                checked={!!selected[a.action_id]}
                disabled={!canDecide || !eligible(qid)}
                onToggle={(v) => setSelected({ ...selected, [a.action_id]: v })}
                edits={edits[a.action_id] ?? {}}
                onEdit={(f, v) => setEdits({ ...edits, [a.action_id]: { ...(edits[a.action_id] ?? {}), [f]: v } })}
              />
            ))}
          </ul>
        </div>
      ))}

      {canDecide && (
        <footer className="sticky bottom-0 flex flex-wrap items-center gap-3 rounded-lg border border-slate-200 bg-white p-3">
          <input
            aria-label="comment"
            className="flex-1 rounded border p-2 text-sm"
            placeholder="Comment (optional)"
            value={comment}
            onChange={(e) => setComment(e.target.value)}
          />
          <button
            type="button"
            disabled={busy}
            onClick={() => onDecide({ decision: "reject", comment: comment || undefined, actions: [] })}
            className="rounded border border-rose-300 px-3 py-2 text-sm text-rose-700 disabled:opacity-50"
          >
            Reject all
          </button>
          <button
            type="button"
            disabled={busy || count === 0}
            onClick={approve}
            className="rounded bg-emerald-600 px-3 py-2 text-sm font-semibold text-white disabled:opacity-50"
          >
            Approve {count} selected
          </button>
        </footer>
      )}
    </section>
  );
}
