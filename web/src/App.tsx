import { useEffect, useState } from "react";
import { useAuth } from "./auth";
import { MetaBanner } from "./components/MetaBanner";
import { ApprovalDetailPage, ApprovalsPage } from "./pages/Approvals";
import { AuditPage } from "./pages/Audit";
import { ChatPage } from "./pages/Chat";
import { LoginPage } from "./pages/Login";
import { RunDetailPage, RunsPage } from "./pages/Runs";
import { BUSINESS_ROLES } from "./types";

function useHashRoute(): string {
  const [hash, setHash] = useState(window.location.hash || "#/");
  useEffect(() => {
    const on = () => setHash(window.location.hash || "#/");
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return hash.slice(1);
}

export function App() {
  const { user, logout } = useAuth();
  const route = useHashRoute();
  if (!user) return <LoginPage />;

  const business = BUSINESS_ROLES.includes(user.role);
  const canAudit = user.role === "auditor" || user.role === "admin";
  const nav = [
    ...(business ? [["#/chat", "Chat"], ["#/approvals", "Approvals"], ["#/runs", "Runs"]] : []),
    ...(canAudit ? [["#/audit", "Audit log"]] : []),
  ];
  const [, section, id] = route.split("/");
  let page;
  if (section === "approvals" && id && business) page = <ApprovalDetailPage id={id} />;
  else if (section === "approvals" && business) page = <ApprovalsPage />;
  else if (section === "runs" && id && business) page = <RunDetailPage id={id} />;
  else if (section === "runs" && business) page = <RunsPage />;
  else if (section === "audit" && canAudit) page = <AuditPage />;
  else page = business ? <ChatPage /> : <AuditPage />;

  return (
    <div className="min-h-screen">
      <MetaBanner />
      <nav className="flex items-center gap-4 border-b bg-white px-6 py-3">
        <span className="font-bold">Mandate</span>
        {nav.map(([href, label]) => (
          <a key={href} href={href} className={`text-sm ${route.startsWith(href.slice(1)) ? "font-semibold text-indigo-700" : ""}`}>
            {label}
          </a>
        ))}
        <span className="ml-auto text-sm text-slate-600">
          {user.name} · {user.role} · {user.region}
        </span>
        <button className="text-sm text-slate-500 underline" onClick={logout}>
          Sign out
        </button>
      </nav>
      <main className="mx-auto max-w-6xl p-6">{page}</main>
    </div>
  );
}
