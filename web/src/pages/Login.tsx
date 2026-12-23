import { useState, type FormEvent } from "react";
import { useAuth } from "../auth";

const DEMO_USERS = [
  ["u_mgr_emea", "Regional manager (EMEA)"],
  ["u_fin_1", "Finance approver"],
  ["u_rep_emea_1", "Sales rep (EMEA)"],
  ["u_aud_1", "Auditor"],
  ["u_admin", "Admin"],
];

export function LoginPage() {
  const { login } = useAuth();
  const [username, setUsername] = useState("u_mgr_emea");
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
      setError(err instanceof Error ? err.message : "login failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto mt-24 max-w-sm rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <h1 className="text-2xl font-bold">Mandate</h1>
      <p className="mb-4 text-sm text-slate-600">Secure agent for the legacy quoting system (synthetic data).</p>
      <form onSubmit={submit} className="space-y-3">
        <label className="block text-sm">
          User id or email
          <input className="mt-1 w-full rounded border p-2" value={username} onChange={(e) => setUsername(e.target.value)} />
        </label>
        <label className="block text-sm">
          Password
          <input
            type="password"
            className="mt-1 w-full rounded border p-2"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </label>
        {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}
        <button disabled={busy} className="w-full rounded bg-indigo-600 py-2 font-semibold text-white disabled:opacity-50">
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
      <div className="mt-4 text-xs text-slate-500">
        Demo users (password = DEMO_PASSWORD from .env):
        <ul className="mt-1 space-y-0.5">
          {DEMO_USERS.map(([id, label]) => (
            <li key={id}>
              <button type="button" className="font-mono text-indigo-700 underline" onClick={() => setUsername(id)}>
                {id}
              </button>{" "}
              {label}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
