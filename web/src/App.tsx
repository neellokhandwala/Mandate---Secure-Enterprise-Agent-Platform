import { AppShell, NAV } from "./components/AppShell";
import { Spinner } from "./components/ui";
import { useAuth } from "./lib/auth";
import { useRoute } from "./lib/router";
import { BUSINESS_ROLES } from "./lib/types";
import { ApprovalDetailPage, ApprovalsPage } from "./pages/Approvals";
import { AssistantPage } from "./pages/Assistant";
import { AuditPage } from "./pages/Audit";
import { LoginPage } from "./pages/Login";
import { RunDetailPage, RunsPage } from "./pages/Runs";
import { UsersPage } from "./pages/Users";

export function App() {
  const { user, loading } = useAuth();
  const [section, id] = useRoute();
  if (loading) return <Spinner label="Loading session" />;
  if (!user) return <LoginPage />;

  const business = BUSINESS_ROLES.includes(user.role);
  const isAdmin = user.role === "admin";
  const canAudit = isAdmin || user.role === "auditor";
  const items = [
    ...(business ? [NAV.assistant, NAV.approvals, NAV.runs] : []),
    ...(isAdmin ? [NAV.users] : []),
    ...(canAudit ? [NAV.audit] : []),
  ];
  const allowed = new Set(items.map((i) => i.key));
  const active = section && allowed.has(section) ? section : items[0].key;

  let page;
  if (active === "approvals") page = id ? <ApprovalDetailPage id={id} /> : <ApprovalsPage />;
  else if (active === "runs") page = id ? <RunDetailPage id={id} /> : <RunsPage />;
  else if (active === "audit") page = <AuditPage />;
  else if (active === "users") page = <UsersPage />;
  else page = <AssistantPage />;

  return (
    <AppShell items={items} active={active}>
      {page}
    </AppShell>
  );
}
