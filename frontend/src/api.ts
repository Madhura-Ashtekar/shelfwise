// Thin fetch wrapper: same-origin cookies, CSRF header on writes, typed errors.

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

function csrfToken(): string {
  const match = document.cookie.match(/(?:^|; )sw_csrf=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

let onUnauthorized: () => void = () => {};
export function setUnauthorizedHandler(fn: () => void) {
  onUnauthorized = fn;
}

export async function api<T>(path: string, options: { method?: string; body?: unknown } = {}): Promise<T> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = {};
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET") headers["X-CSRF-Token"] = csrfToken();

  const res = await fetch(path, {
    method,
    headers,
    credentials: "same-origin",
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
  });
  if (res.status === 401 && !path.startsWith("/api/auth/")) onUnauthorized();
  if (!res.ok) {
    let message = res.statusText;
    try {
      const data = await res.json();
      message = typeof data.detail === "string" ? data.detail : "Invalid request";
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, message);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

// ---- Types shared with the API ----

export type Role = "admin" | "planner" | "viewer";
export type PlanStatus = "critical" | "reorder" | "healthy" | "overstock";

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: Role;
  tenant_id: string;
  tenant_name: string;
}

export interface ProductSummary {
  id: string;
  sku: string;
  name: string;
  category: string;
  supplier_name: string;
  lead_time_days: number;
  unit_cost: number;
  case_pack: number;
  moq: number;
  on_hand: number;
  on_hand_by_location: Record<string, number>;
  on_order: number;
  avg_daily_demand: number;
  trend_pct: number;
  safety_stock: number;
  reorder_point: number;
  inventory_position: number;
  days_of_cover: number | null;
  stockout_date: string | null;
  status: PlanStatus;
  recommended_qty: number;
}

export interface Dashboard {
  status_counts: Record<PlanStatus, number>;
  inventory_value: number;
  open_po_value: number;
  drafts_awaiting_review: number;
  products: ProductSummary[];
}

export interface ProductDetail {
  product: ProductSummary;
  weekly_sales: { week_start: string; shopify: number; amazon: number; wholesale: number }[];
  weekly_forecast: { week_start: string; forecast: number }[];
  channel_mix: { channel: string; last_28_days: number; prior_28_days: number; change_pct: number | null }[];
  open_orders: { id: string; po_number: number; status: string; quantity: number }[];
}

export type PoStatus = "draft" | "approved" | "rejected" | "sent" | "received" | "cancelled";

export interface PurchaseOrderSummary {
  id: string;
  po_number: number;
  status: PoStatus;
  source: "agent" | "user";
  supplier_name: string;
  lead_time_days: number;
  line_count: number;
  total_value: number;
  created_at: string;
  version: number;
}

export interface PurchaseOrderLine {
  id: string;
  product_id: string;
  sku: string;
  name: string;
  quantity: number;
  proposed_quantity: number | null; // what the agent proposed, for agent drafts
  unit_cost: number;
  case_pack: number;
  moq: number;
  line_value: number;
}

export interface PurchaseOrder extends PurchaseOrderSummary {
  rationale: string;
  created_by_email: string | null;
  decided_by_email: string | null;
  decision_note: string | null;
  approved_at: string | null;
  sent_at: string | null;
  received_at: string | null;
  lines: PurchaseOrderLine[];
}

export interface TraceEntry {
  type: "tool_call" | "assistant";
  tool?: string;
  input?: unknown;
  result?: string;
  is_error?: boolean;
  text?: string;
}

export interface AgentRun {
  id: string;
  status: "running" | "succeeded" | "failed";
  mode: "llm" | "rule_based";
  model: string | null;
  summary: string | null;
  error: string | null;
  drafts_created: number;
  started_at: string;
  finished_at: string | null;
  triggered_by_email: string | null;
  prompt_version: string | null;
  llm_calls: number;
  input_tokens: number;
  output_tokens: number;
  thinking_tokens: number;
  trace?: TraceEntry[];
  drafts?: RunDraft[];
  feedback?: RunFeedback[];
}

export type DraftOutcome = "accepted" | "edited" | "rejected" | "pending";

export interface RunDraft {
  id: string;
  po_number: number;
  supplier_name: string;
  status: PoStatus;
  outcome: DraftOutcome;
  decision_note: string | null;
  lines: { sku: string; proposed: number; final: number }[];
}

export interface RunFeedback {
  user_id: string;
  user_email: string;
  rating: "up" | "down";
  reasons: string[];
  comment: string;
  updated_at: string;
}

export interface HistoryRun {
  id: string;
  started_at: string;
  triggered_by_email: string | null;
  status: AgentRun["status"];
  mode: AgentRun["mode"];
  model: string | null;
  prompt_version: string | null;
  version: string;
  seconds: number | null;
  llm_calls: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number | null;
  drafts: number;
  outcomes: Record<DraftOutcome, number>;
  thumbs_up: number;
  thumbs_down: number;
}

export interface EvalScore {
  pass_rate: number;
  ci: [number, number];
  cases: number;
  all_cases: number;
  runs: number;
  date: string;
}

export interface VersionSummary {
  version: string;
  mode: AgentRun["mode"];
  model: string | null;
  prompt_version: string | null;
  runs: number;
  failed: number;
  first_run: string;
  last_run: string;
  median_seconds: number | null;
  avg_cost_usd: number | null;
  drafts: number;
  decided: number;
  accepted_share: number | null;
  edited_share: number | null;
  rejected_share: number | null;
  avg_quantity_change: number | null;
  thumbs_up: number;
  thumbs_down: number;
  approval_rating: number | null;
  eval: EvalScore | null;
}

export interface AgentHistory {
  versions: VersionSummary[];
  runs: HistoryRun[];
}

// Reasons a planner can give for a thumbs down (the API accepts exactly these codes).
export const FEEDBACK_REASONS: Record<string, string> = {
  wrong_quantity: "Wrong quantities",
  unneeded_order: "Ordered something not needed",
  missed_product: "Missed a product",
  missed_context: "Missed supplier context",
  unclear_rationale: "Rationale unclear",
  false_alarm: "Flagged something harmless",
  too_slow: "Too slow",
};

export interface AuditEntry {
  id: string;
  actor_type: "user" | "agent" | "system";
  actor_label: string;
  action: string;
  entity_type: string;
  entity_id: string | null;
  details: Record<string, unknown>;
  created_at: string;
}
