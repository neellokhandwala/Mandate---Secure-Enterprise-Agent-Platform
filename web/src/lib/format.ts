const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
const usdPrecise = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 4,
  maximumFractionDigits: 6,
});
const dateTime = new Intl.DateTimeFormat("en-GB", {
  day: "2-digit",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
});
const number = new Intl.NumberFormat("en-US");

export const fmtUsd = (v?: number | null) => (v == null ? "–" : usd.format(v));
export const fmtCost = (v?: number | string | null) => (v == null ? "–" : usdPrecise.format(Number(v)));
export const fmtNumber = (v?: number | null) => (v == null ? "–" : number.format(v));
export const fmtDate = (v?: string | null) => (v ? dateTime.format(new Date(v)) : "–");

export function fmtDuration(ms?: number | null): string {
  if (ms == null) return "–";
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)} s`;
}

export const ROLE_LABEL: Record<string, string> = {
  sales_rep: "Sales rep",
  regional_manager: "Regional manager",
  finance_approver: "Finance approver",
  auditor: "Auditor",
  admin: "Administrator",
};

export const TOOL_LABEL: Record<string, string> = {
  send_followup_email: "Email",
  add_quote_note: "Quote note",
  reassign_approver: "Reassign approver",
  update_quote_status: "Status change",
  search_quotes: "Search quotes",
  get_quote: "Get quote",
  get_customer: "Get customer",
  get_approval_status: "Approval status",
  get_approval_matrix: "Approval matrix",
  search_documents: "Search documents",
};

export const STEP_LABEL: Record<string, string> = {
  classify_intent: "Understand request",
  plan: "Plan",
  gather_data: "Gather data",
  analyze: "Analyse",
  draft_actions: "Draft actions",
  approval_gate: "Approval gate",
  execute_actions: "Execute approved actions",
  summarize: "Summarise",
};

export const titleCase = (s: string) => s.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
