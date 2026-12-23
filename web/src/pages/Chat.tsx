import { useRef, useState, type FormEvent } from "react";
import { streamChat } from "../api";
import type { SseEvent } from "../sse";

const DEMO_PROMPT =
  "Find all pending quotes above $50,000 that have been waiting for approval for more than five days. Why are they delayed? Prepare follow-ups.";

type Step = { kind: string; name: string; latency: number | null; detail: string; denied: boolean };

function toStep(e: SseEvent): Step | null {
  const d = e.data ?? {};
  const inner = d.data ?? {};
  if (e.event === "node") return { kind: "step", name: d.name, latency: d.latency_ms, detail: summarize(inner), denied: false };
  if (e.event === "tool")
    return {
      kind: "tool",
      name: d.name,
      latency: d.latency_ms,
      detail: inner.decision === "denied" ? `denied: ${inner.reason}` : `${inner.decision} · ${inner.status}`,
      denied: inner.decision === "denied",
    };
  if (e.event === "llm")
    return {
      kind: "llm",
      name: d.name,
      latency: d.latency_ms,
      detail: `${inner.input_tokens} in / ${inner.output_tokens} out tokens${inner.estimated ? " (estimated)" : ""}`,
      denied: false,
    };
  return null;
}

function summarize(o: Record<string, unknown>): string {
  return Object.entries(o)
    .map(([k, v]) => `${k}=${String(v)}`)
    .join(" ");
}

export function ChatPage() {
  const [message, setMessage] = useState("");
  const [steps, setSteps] = useState<Step[]>([]);
  const [answer, setAnswer] = useState<string | null>(null);
  const [approval, setApproval] = useState<{ id: string; count: number } | null>(null);
  const [runId, setRunId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const abort = useRef<AbortController | null>(null);

  async function send(e: FormEvent) {
    e.preventDefault();
    if (!message.trim()) return;
    setSteps([]);
    setAnswer(null);
    setApproval(null);
    setError(null);
    setRunId(null);
    setBusy(true);
    abort.current = new AbortController();
    try {
      await streamChat(
        message,
        (ev) => {
          if (ev.event === "run") setRunId(ev.data.run_id);
          else if (ev.event === "final") setAnswer(ev.data.data.answer);
          else if (ev.event === "approval_required") {
            setApproval({ id: ev.data.data.approval_id, count: ev.data.data.actions.length });
            if (ev.data.data.answer) setAnswer(ev.data.data.answer);
          } else if (ev.event === "error") setError(ev.data.data.message);
          else {
            const s = toStep(ev);
            if (s) setSteps((prev) => [...prev, s]);
          }
        },
        abort.current.signal,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid gap-6 lg:grid-cols-3">
      <div className="space-y-4 lg:col-span-2">
        <form onSubmit={send} className="space-y-2">
          <textarea
            aria-label="message"
            className="w-full rounded-lg border p-3"
            rows={3}
            placeholder="Ask about quotes, delays, policies…"
            value={message}
            onChange={(e) => setMessage(e.target.value)}
          />
          <div className="flex gap-2">
            <button disabled={busy} className="rounded bg-indigo-600 px-4 py-2 font-semibold text-white disabled:opacity-50">
              {busy ? "Working…" : "Ask"}
            </button>
            <button type="button" className="rounded border px-3 py-2 text-sm" onClick={() => setMessage(DEMO_PROMPT)}>
              Use demo prompt
            </button>
          </div>
        </form>
        {error && <p role="alert" className="rounded bg-rose-50 p-3 text-rose-800">{error}</p>}
        {approval && (
          <div className="rounded-lg border border-amber-300 bg-amber-50 p-4">
            <p className="font-semibold">Paused for human approval</p>
            <p className="text-sm">
              {approval.count} proposed action(s) need approval by a different, authorised person. Nothing has been sent yet.
            </p>
            <a className="text-sm text-indigo-700 underline" href={`#/approvals/${approval.id}`}>
              Open approval {approval.id}
            </a>
          </div>
        )}
        {answer && <pre className="whitespace-pre-wrap rounded-lg border bg-white p-4 font-sans text-sm">{answer}</pre>}
        {runId && (
          <a className="text-sm text-indigo-700 underline" href={`#/runs/${runId}`}>
            Run details (steps, tokens, cost)
          </a>
        )}
      </div>
      <aside>
        <h2 className="mb-2 text-sm font-semibold uppercase text-slate-500">Live steps</h2>
        <ol className="space-y-1 text-xs">
          {steps.map((s, i) => (
            <li key={i} className={`rounded border p-2 ${s.denied ? "border-rose-300 bg-rose-50" : "bg-white"}`}>
              <span className="font-mono">{s.kind}</span> <strong>{s.name}</strong>
              {s.latency !== null && <span className="text-slate-500"> · {s.latency} ms</span>}
              <div className="text-slate-600">{s.detail}</div>
            </li>
          ))}
        </ol>
      </aside>
    </div>
  );
}
