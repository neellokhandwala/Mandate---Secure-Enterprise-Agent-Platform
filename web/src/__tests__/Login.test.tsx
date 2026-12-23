import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../auth";
import { MetaBanner } from "../components/MetaBanner";
import { LoginPage } from "../pages/Login";

afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

describe("LoginPage", () => {
  it("shows the server's error on bad credentials and stores nothing", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: "invalid username or password" }), { status: 401 })));
    render(
      <QueryClientProvider client={new QueryClient()}>
        <AuthProvider>
          <LoginPage />
        </AuthProvider>
      </QueryClientProvider>,
    );
    await userEvent.type(screen.getByLabelText("Password"), "wrong");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("invalid username or password");
    expect(sessionStorage.getItem("mandate.token")).toBeNull();
  });
});

describe("MetaBanner", () => {
  it("clearly tells the user when the fake LLM is in use", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ llm_provider: "fake", llm_model: "fake-scripted", fake_llm: true, notice: "Running with the deterministic fake LLM (no API key configured)." })),
      ),
    );
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MetaBanner />
      </QueryClientProvider>,
    );
    expect(await screen.findByRole("status")).toHaveTextContent(/fake LLM/);
  });
});
