import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { ROLE_LABEL } from "../lib/format";
import type { Meta } from "../lib/types";
import { IconApprovals, IconAssistant, IconAudit, IconLogout, IconRuns, IconUsers } from "./icons";
import { cx } from "./ui";

export type NavItem = { key: string; label: string; icon: ReactNode };

export const NAV: Record<string, NavItem> = {
  assistant: { key: "assistant", label: "Assistant", icon: <IconAssistant /> },
  approvals: { key: "approvals", label: "Approvals", icon: <IconApprovals /> },
  runs: { key: "runs", label: "Run history", icon: <IconRuns /> },
  users: { key: "users", label: "Users", icon: <IconUsers /> },
  audit: { key: "audit", label: "Audit log", icon: <IconAudit /> },
};

function Wordmark() {
  return (
    <div className="flex items-center gap-2.5 px-3.5 py-4 lg:px-4">
      <div className="flex h-7 w-7 items-center justify-center rounded-md bg-brand-700 text-[13px] font-bold text-white">
        M
      </div>
      <div className="hidden leading-tight lg:block">
        <div className="text-[14px] font-semibold tracking-tight text-zinc-900">Mandate</div>
        <div className="text-[11px] text-zinc-500">Quote operations</div>
      </div>
    </div>
  );
}

export function AppShell({ items, active, children }: { items: NavItem[]; active: string; children: ReactNode }) {
  const { user, logout } = useAuth();
  const { data: meta } = useQuery({ queryKey: ["meta"], queryFn: () => api<Meta>("/meta"), staleTime: Infinity });
  if (!user) return null;
  const initials = user.name
    .split(" ")
    .map((n) => n[0])
    .join("")
    .slice(0, 2);
  return (
    <div className="flex h-full">
      <aside className="flex w-14 shrink-0 flex-col border-r border-zinc-200 bg-white lg:w-60">
        <Wordmark />
        <nav className="flex-1 space-y-0.5 px-2" aria-label="Main">
          {items.map((it) => (
            <a
              key={it.key}
              href={`#/${it.key}`}
              aria-current={active === it.key ? "page" : undefined}
              title={it.label}
              className={cx(
                "flex items-center justify-center gap-2.5 rounded-md px-2.5 py-2 text-[13px] font-medium lg:justify-start lg:py-1.5",
                active === it.key ? "bg-zinc-100 text-zinc-900" : "text-zinc-600 hover:bg-zinc-50 hover:text-zinc-900",
              )}
            >
              <span className={active === it.key ? "text-brand-700" : "text-zinc-400"}>{it.icon}</span>
              <span className="hidden lg:inline">{it.label}</span>
            </a>
          ))}
        </nav>
        {meta && (
          <div className="mx-3 mb-3 hidden rounded-md border border-zinc-200 bg-zinc-50 px-3 py-2 text-[11px] text-zinc-600 lg:block">
            <div className="flex items-center justify-between">
              <span className="font-medium text-zinc-700">
                {meta.environment === "production" ? "Production" : "Demo environment"}
              </span>
              <span
                className={cx("h-1.5 w-1.5 rounded-full", meta.fake_llm ? "bg-amber-500" : "bg-emerald-500")}
                aria-hidden="true"
              />
            </div>
            <div className="mt-0.5 truncate" title={`${meta.llm_provider}/${meta.llm_model}`}>
              {meta.fake_llm ? "Scripted model (no LLM key)" : `${meta.llm_provider} · ${meta.llm_model}`}
            </div>
          </div>
        )}
        <div className="flex flex-col items-center gap-2 border-t border-zinc-200 px-2 py-3 lg:flex-row lg:gap-2.5 lg:px-3">
          <div
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-zinc-200 text-xs font-semibold text-zinc-700"
            title={`${user.name} · ${ROLE_LABEL[user.role] ?? user.role}`}
          >
            {initials}
          </div>
          <div className="hidden min-w-0 flex-1 leading-tight lg:block">
            <div className="truncate text-[13px] font-medium">{user.name}</div>
            <div className="truncate text-[11px] text-zinc-500">
              {ROLE_LABEL[user.role] ?? user.role} · {user.region}
            </div>
          </div>
          <button
            type="button"
            onClick={() => logout()}
            className="rounded-md p-1.5 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900"
            aria-label="Sign out"
            title="Sign out"
          >
            <IconLogout />
          </button>
        </div>
      </aside>
      <main className="min-w-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-[1200px] px-4 py-5 lg:px-8 lg:py-6">{children}</div>
      </main>
    </div>
  );
}
