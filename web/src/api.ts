import { createSseParser, type SseEvent } from "./sse";
import type { User } from "./types";

export const API_URL: string = import.meta.env.VITE_API_URL ?? "http://localhost:8000";
const TOKEN_KEY = "mandate.token";
const USER_KEY = "mandate.user";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export function getToken(): string | null {
  return sessionStorage.getItem(TOKEN_KEY);
}

export function getStoredUser(): User | null {
  const raw = sessionStorage.getItem(USER_KEY);
  return raw ? (JSON.parse(raw) as User) : null;
}

export function clearSession() {
  sessionStorage.removeItem(TOKEN_KEY);
  sessionStorage.removeItem(USER_KEY);
}

async function errorFrom(res: Response): Promise<ApiError> {
  let detail = res.statusText;
  try {
    const body = await res.json();
    detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
  } catch {
    /* non-JSON error */
  }
  return new ApiError(res.status, detail);
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  const res = await fetch(`${API_URL}${path}`, { ...init, headers });
  if (res.status === 401) {
    clearSession();
    window.dispatchEvent(new Event("mandate:logout")); // expired/revoked token -> back to the login page
  }
  if (!res.ok) throw await errorFrom(res);
  return (await res.json()) as T;
}

export async function login(username: string, password: string): Promise<User> {
  const body = new URLSearchParams({ username, password });
  const res = await fetch(`${API_URL}/auth/token`, { method: "POST", body });
  if (!res.ok) throw await errorFrom(res);
  const data = await res.json();
  sessionStorage.setItem(TOKEN_KEY, data.access_token);
  sessionStorage.setItem(USER_KEY, JSON.stringify(data.user));
  return data.user as User;
}

/** POST /chat and stream Server-Sent Events until the run finishes or pauses for approval. */
export async function streamChat(message: string, onEvent: (e: SseEvent) => void, signal?: AbortSignal) {
  const res = await fetch(`${API_URL}/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${getToken() ?? ""}` },
    body: JSON.stringify({ message }),
    signal,
  });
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
