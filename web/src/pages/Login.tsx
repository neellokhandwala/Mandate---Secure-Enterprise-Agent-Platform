import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Alert, Button, Field, Input, Mono, cx } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import type { Meta } from "../lib/types";

const DEMO_ACCOUNTS: [string, string][] = [
  ["u_mgr_emea", "Regional manager · EMEA"],
  ["u_fin_1", "Finance approver"],
  ["u_rep_emea_1", "Sales rep · EMEA"],
  ["u_aud_1", "Auditor"],
  ["u_admin", "Administrator"],
];

export function LoginPage() {
  const { login } = useAuth();
  const { data: meta } = useQuery({ queryKey: ["meta"], queryFn: () => api<Meta>("/meta"), staleTime: Infinity });
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(username, password);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-full items-center justify-center bg-zinc-50 px-4 py-12">
      <div className="w-full max-w-[380px]">
        <div className="mb-6 flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-md bg-brand-700 text-sm font-bold text-white">
            M
          </div>
          <div className="leading-tight">
            <div className="text-[15px] font-semibold tracking-tight">Mandate</div>
            <div className="text-xs text-zinc-500">Quote operations</div>
          </div>
        </div>
        <div className="rounded-lg border border-zinc-200 bg-white p-6 shadow-xs">
          <h1 className="text-base font-semibold">Sign in</h1>
          <p className="mt-0.5 text-[13px] text-zinc-500">Use your company account.</p>
          <form onSubmit={submit} className="mt-5 space-y-4">
            <Field label="User ID or email">
              <Input autoComplete="username" required value={username} onChange={(e) => setUsername(e.target.value)} />
            </Field>
            <Field label="Password">
              <Input
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </Field>
            {error && <Alert tone="error">{error}</Alert>}
            <Button type="submit" variant="primary" disabled={busy} className="w-full">
              {busy ? "Signing in…" : "Sign in"}
            </Button>
          </form>
        </div>

        {meta?.demo_mode && (
          <div className="mt-4 rounded-lg border border-zinc-200 bg-white">
            <div className="border-b border-zinc-200 px-4 py-2 text-xs font-medium text-zinc-600">
              Demo accounts <span className="font-normal text-zinc-500">· password is DEMO_PASSWORD from .env</span>
            </div>
            <ul className="divide-y divide-zinc-100">
              {DEMO_ACCOUNTS.map(([id, label]) => (
                <li key={id}>
                  <button
                    type="button"
                    onClick={() => setUsername(id)}
                    className={cx(
                      "flex w-full items-center justify-between px-4 py-1.5 text-left hover:bg-zinc-50",
                      username === id && "bg-brand-50",
                    )}
                  >
                    <Mono className="text-zinc-800">{id}</Mono>
                    <span className="text-xs text-zinc-500">{label}</span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
        <p className="mt-6 text-center text-[11px] text-zinc-400">All data in this environment is synthetic.</p>
      </div>
    </div>
  );
}
