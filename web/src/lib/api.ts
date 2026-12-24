import { createSseParser, type SseEvent } from "../sse";
import type { User } from "./types";

/** Same-origin API prefix: proxied by Vite in development and by nginx in the container image. */
export const API_BASE: string = import.meta.env.VITE_API_BASE ?? "/api";
const CSRF = { "X-Mandate-CSRF": "1" };

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function errorFrom(res: Response): Promise<ApiError> {
  let detail = res.statusText || `HTTP ${res.status}`;
  try {
    const body = await res.json();
    if (typeof body.detail === "string") detail = body.detail;
    else if (Array.isArray(body.detail)) detail = body.detail.map((d: { msg?: string }) => d.msg).join("; ");
  } catch {
    /* non-JSON error body */
  }
  return new ApiError(res.status, detail);
}

function signalSessionEnded() {
  window.dispatchEvent(new Event("mandate:session-ended"));
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const method = (init.method ?? "GET").toUpperCase();
  if (method !== "GET") Object.entries(CSRF).forEach(([k, v]) => headers.set(k, v));
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  const res = await fetch(`${API_BASE}${path}`, { ...init, headers, credentials: "same-origin" });
  if (res.status === 401 && !path.startsWith("/auth/")) signalSessionEnded();
  if (!res.ok) throw await errorFrom(res);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export async function login(username: string, password: string): Promise<User> {
  const data = await api<{ user: User }>("/auth/login", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
  return data.user;
}

export async function logout(): Promise<void> {
  await api<void>("/auth/logout", { method: "POST" }).catch(() => undefined);
}

export async function currentUser(): Promise<User | null> {
  try {
    return await api<User>("/auth/me");
  } catch {
    return null;
  }
}

/** POST /chat and stream Server-Sent Events until the run finishes or pauses for approval. */
export async function streamChat(message: string, onEvent: (e: SseEvent) => void, signal?: AbortSignal) {
  const res = await fetch(`${API_BASE}/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...CSRF },
    credentials: "same-origin",
    body: JSON.stringify({ message }),
    signal,
  });
  if (res.status === 401) signalSessionEnded();
  if (!res.ok || !res.body) throw await errorFrom(res);
  const parser = createSseParser(onEvent);
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    parser.feed(decoder.decode(value, { stream: true }));
  }
}
