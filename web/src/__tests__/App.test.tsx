import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { AuthProvider } from "../lib/auth";

afterEach(() => vi.unstubAllGlobals());

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

function routes(handlers: Record<string, (init?: RequestInit) => Response>) {
  return vi.fn(async (url: string, init?: RequestInit) => {
    const path = url.replace(/^\/api/, "");
    const handler = handlers[path];
    return handler ? handler(init) : json({ detail: "not found" }, 404);
  });
}

function renderApp() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

const META = {
  llm_provider: "fake",
  llm_model: "fake-scripted",
  fake_llm: true,
  environment: "development",
  demo_mode: true,
};

describe("sign-in", () => {
  it("uses the cookie session endpoint with the CSRF header and shows server errors", async () => {
    const fetchMock = routes({
      "/auth/me": () => json({ detail: "not authenticated" }, 401),
      "/meta": () => json(META),
      "/auth/login": () => json({ detail: "invalid username or password" }, 401),
    });
    vi.stubGlobal("fetch", fetchMock);
    renderApp();
    await userEvent.type(await screen.findByLabelText("User ID or email"), "u_mgr_emea");
    await userEvent.type(screen.getByLabelText("Password"), "wrong");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("invalid username or password");
    const call = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/auth/login"))!;
    const headers = new Headers((call[1] as RequestInit).headers);
    expect(headers.get("X-Mandate-CSRF")).toBe("1");
    expect((call[1] as RequestInit).credentials).toBe("same-origin");
    expect(screen.getByText("Demo accounts", { exact: false })).toBeInTheDocument();
  });

  it("restores an existing session and shows only the navigation the role allows", async () => {
    vi.stubGlobal(
      "fetch",
      routes({
        "/auth/me": () => json({ user_id: "u_aud_1", name: "Reese Lark", role: "auditor", region: "GLOBAL" }),
        "/meta": () => json(META),
        "/audit?limit=100": () => json({ entries: [], next_before_id: null }),
      }),
    );
    renderApp();
    expect(await screen.findByRole("heading", { name: "Audit log" })).toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(nav).toHaveTextContent("Audit log");
    expect(nav).not.toHaveTextContent("Assistant");
    expect(nav).not.toHaveTextContent("Approvals");
    expect(await screen.findByText("Scripted model (no LLM key)")).toBeInTheDocument();
  });
});
