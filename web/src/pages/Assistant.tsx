import { useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { IconCheck, IconX } from "../components/icons";
import { FindingsTable, QuotesTable } from "../components/Results";
import { Alert, Button, Card, CardHeader, Mono, PageHeader, Stat, Textarea, cx } from "../components/ui";
import { streamChat } from "../lib/api";
import { STEP_LABEL, TOOL_LABEL, fmtDuration } from "../lib/format";
import type { Report } from "../lib/types";
import type { SseEvent } from "../sse";

const SUGGESTIONS = [
  "Find all pending quotes above $50,000 that have been waiting for approval for more than five days. Why are they delayed? Prepare follow-ups.",
  "What does the discount policy say about discounts above 10%?",
  "Who must approve a quote above $100,000 according to the approval matrix?",
];

type Step = { kind: "step" | "tool" | "model"; name: string; latency: number | null; detail: string; denied: boolean };

function toStep(e: SseEvent): Step | null {
  const d = e.data ?? {};
  const inner = d.data ?? {};
  if (e.event === "node") {
    const parts = Object.entries(inner).map(([k, v]) => `${k.replace(/_/g, " ")}: ${String(v)}`);
    return {
      kind: "step",
      name: STEP_LABEL[d.name] ?? d.name,
      latency: d.latency_ms,
      detail: parts.join(" · "),
      denied: false,
    };
  }
  if (e.event === "tool") {
    const denied = inner.decision === "denied";
    return {
      kind: "tool",
      name: TOOL_LABEL[d.name] ?? d.name,
      latency: d.latency_ms,
      detail: denied ? `Blocked: ${inner.reason}` : inner.status === "ok" ? "Allowed" : `Allowed · ${inner.status}`,
      denied,
    };
  }
  if (e.event === "llm") {
    return {
      kind: "model",
      name: `Model: ${d.name}`,
      latency: d.latency_ms,
      detail: `${inner.input_tokens} in / ${inner.output_tokens} out tokens${inner.estimated ? " (est.)" : ""}`,
      denied: false,
    };
  }
  return null;
}

type Outcome = {
  runId: string | null;
  answer: string | null;
  report: Report | null;
  approval: { id: string; count: number } | null;
};

export function AssistantPage() {
  const [message, setMessage] = useState("");
  const [steps, setSteps] = useState<Step[]>([]);
  const [outcome, setOutcome] = useState<Outcome>({ runId: null, answer: null, report: null, approval: null });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [lastQuestion, setLastQuestion] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);

  async function run(text: string) {
    if (!text.trim() || busy) return;
    setSteps([]);
    setOutcome({ runId: null, answer: null, report: null, approval: null });
    setError(null);
    setBusy(true);
    setLastQuestion(text);
    abort.current = new AbortController();
    try {
      await streamChat(
        text,
        (ev) => {
          const data = ev.data?.data ?? {};
          if (ev.event === "run") setOutcome((o) => ({ ...o, runId: ev.data.run_id }));
          else if (ev.event === "final") setOutcome((o) => ({ ...o, answer: data.answer, report: data }));
          else if (ev.event === "approval_required")
            setOutcome((o) => ({
              ...o,
              answer: data.answer,
              report: data,
              approval: { id: data.approval_id, count: data.actions.length },
            }));
          else if (ev.event === "error") setError(data.message);
          else {
            const s = toStep(ev);
            if (s) setSteps((prev) => [...prev, s]);
          }
        },
        abort.current.signal,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Request failed");
    } finally {
      setBusy(false);
    }
  }

  const submit = (e: FormEvent) => {
    e.preventDefault();
    run(message);
  };
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) run(message);
  };

  const { report, answer, approval, runId } = outcome;
  const blocked = steps.filter((s) => s.denied).length;

  return (
    <>
      <PageHeader
        title="Assistant"
        description="Ask about quotes, approval delays and policies. Changes are only drafted; another authorised person approves them."
      />
      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_300px]">
        <div className="min-w-0 space-y-4">
          <Card>
            <form onSubmit={submit} className="p-4">
              <Textarea
                aria-label="message"
                rows={3}
                placeholder="e.g. Which pending quotes above $50,000 are stuck, and why?"
                value={message}
                onChange={(e) => setMessage(e.target.value)}
                onKeyDown={onKey}
              />
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <Button type="submit" variant="primary" disabled={busy || !message.trim()}>
                  {busy ? "Working…" : "Run"}
                </Button>
                <span className="text-[11px] text-zinc-400">Ctrl + Enter</span>
                <div className="ml-auto flex flex-wrap gap-1.5">
                  {SUGGESTIONS.map((s, i) => (
                    <button
                      key={s}
                      type="button"
                      className="rounded-md border border-zinc-200 px-2 py-1 text-xs text-zinc-600 hover:border-zinc-300 hover:bg-zinc-50"
                      onClick={() => setMessage(s)}
                      title={s}
                    >
                      {["Stuck quotes", "Discount policy", "Approval matrix"][i]}
                    </button>
                  ))}
                </div>
              </div>
            </form>
          </Card>

          {error && (
            <Alert tone="error" title="The request could not be completed">
              {error}
            </Alert>
          )}

          {approval && (
            <Alert
              tone="warning"
              title={`${approval.count} proposed action${approval.count === 1 ? "" : "s"} awaiting approval`}
              actions={
                <a href={`#/approvals/${approval.id}`}>
                  <Button variant="primary">Review request</Button>
                </a>
              }
            >
              Nothing has been sent or changed. A different, authorised person must approve request{" "}
              <Mono>{approval.id}</Mono>.
            </Alert>
          )}

          {report && (report.total_matches ?? 0) > 0 && (
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              <Stat label="Quotes matched" value={report.total_matches ?? 0} />
              <Stat label="Delay reasons" value={report.findings?.filter((f) => f.reason !== "unknown").length ?? 0} />
              <Stat label="Actions drafted" value={approval?.count ?? 0} />
              <Stat
                label="Blocked by policy"
                value={blocked + (report.blocked_proposals ?? 0)}
                hint="tool calls + drafts"
              />
            </div>
          )}

          {report?.findings && report.findings.length > 0 && <FindingsTable findings={report.findings} />}

          {answer && (
            <Card>
              <CardHeader
                title="Response"
                description={lastQuestion ?? undefined}
                actions={
                  runId && (
                    <a href={`#/runs/${runId}`} className="text-xs font-medium text-brand-700 hover:underline">
                      Run details
                    </a>
                  )
                }
              />
              <pre className="whitespace-pre-wrap px-4 py-3 font-sans text-[13px] leading-6 text-zinc-800">
                {answer}
              </pre>
            </Card>
          )}

          {report?.quotes && report.quotes.length > 0 && (
            <QuotesTable quotes={report.quotes} total={report.total_matches ?? report.quotes.length} />
          )}

          {!busy && !answer && !error && (
            <Card>
              <div className="px-6 py-10 text-center">
                <div className="text-[13px] font-medium text-zinc-700">Start with a question</div>
                <p className="mx-auto mt-1 max-w-md text-xs text-zinc-500">
                  The assistant only sees quotes and documents your role allows. Every step it takes appears on the
                  right and in the audit log.
                </p>
              </div>
            </Card>
          )}
        </div>

        <aside className="min-w-0">
          <Card className="lg:sticky lg:top-6">
            <CardHeader
              title="Activity"
              description={busy ? "Running…" : steps.length ? `${steps.length} events` : "No run yet"}
            />
            <ol className="max-h-[70vh] overflow-y-auto px-4 py-3">
              {steps.map((s, i) => (
                <li key={i} className="relative flex gap-3 pb-3 last:pb-0">
                  <span
                    className={cx(
                      "mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full",
                      s.denied
                        ? "bg-red-100 text-red-700"
                        : s.kind === "step"
                          ? "bg-brand-100 text-brand-700"
                          : "bg-zinc-100 text-zinc-500",
                    )}
                  >
                    {s.denied ? <IconX size={10} /> : <IconCheck size={10} />}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-baseline justify-between gap-2">
                      <span
                        className={cx(
                          "truncate text-xs",
                          s.kind === "step" ? "font-semibold text-zinc-900" : "text-zinc-700",
                        )}
                      >
                        {s.name}
                      </span>
                      <span className="shrink-0 text-[11px] tabular-nums text-zinc-400">{fmtDuration(s.latency)}</span>
                    </div>
                    {s.detail && (
                      <div className={cx("break-words text-[11px]", s.denied ? "text-red-700" : "text-zinc-500")}>
                        {s.detail}
                      </div>
                    )}
                  </div>
                </li>
              ))}
              {busy && <li className="text-[11px] text-zinc-400">Waiting for the next step…</li>}
            </ol>
          </Card>
        </aside>
      </div>
    </>
  );
}
