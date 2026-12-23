export type User = { user_id: string; name: string; role: string; region: string };

export type Source = { doc_id: string; title: string; snippet: string };

export type Action = {
  action_id: string;
  tool: string;
  args: Record<string, string>;
  quote_id: string;
  rationale: string;
  sources: Source[];
  status: string;
  edited?: boolean;
};

export type Approval = {
  approval_id: string;
  run_id: string;
  requester_id: string;
  requester_role: string;
  status: string;
  summary: string | null;
  actions: Action[];
  created_at: string;
  decided_by: string | null;
  decided_at: string | null;
  decision_comment?: string | null;
  eligibility: Record<string, { allowed: boolean; reason: string }> | null;
  is_mine: boolean;
};

export type ApprovalListItem = {
  approval_id: string;
  run_id: string;
  requester_id: string;
  status: string;
  summary: string | null;
  created_at: string;
  action_count: number;
  is_mine: boolean;
  can_decide: boolean;
};

export type Run = {
  run_id: string;
  user_id: string;
  request: string;
  intent: string | null;
  status: string;
  answer: string | null;
  approval_id: string | null;
  llm_provider: string;
  llm_model: string;
  prompt_version: string;
  tool_calls: number;
  input_tokens: number;
  output_tokens: number;
  est_cost_usd: string;
  latency_ms: number | null;
  trace_id: string | null;
  error: string | null;
  created_at: string;
};

export type RunEvent = { id: number; ts: string; kind: string; name: string; latency_ms: number | null; data: any };

export type AuditEntry = {
  id: number;
  ts: string;
  source: string;
  event: string;
  actor_id: string;
  actor_role: string;
  run_id: string | null;
  trace_id: string | null;
  tool: string | null;
  args_json: string;
  decision: string;
  result_status: string;
  detail: string | null;
};

export type DecisionResult = { run_id: string; status: string; answer: string | null; results: any[] };

export const BUSINESS_ROLES = ["sales_rep", "regional_manager", "finance_approver"];
export const APPROVER_ROLES = ["regional_manager", "finance_approver"];
