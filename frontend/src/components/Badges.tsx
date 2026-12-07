import type { PlanStatus, PoStatus } from "../api";

const PLAN: Record<PlanStatus, { label: string; color: string }> = {
  critical: { label: "Critical", color: "var(--critical)" },
  reorder: { label: "Reorder", color: "var(--serious)" },
  overstock: { label: "Overstock", color: "var(--warning)" },
  healthy: { label: "Healthy", color: "var(--good)" },
};

export function StatusBadge({ status }: { status: PlanStatus }) {
  const s = PLAN[status];
  return (
    <span className="badge">
      <span className="dot" style={{ background: s.color }} />
      {s.label}
    </span>
  );
}

const PO: Record<PoStatus, string> = {
  draft: "#9c9c9c",
  approved: "#257de0",
  sent: "#6a4ce2",
  received: "#0aac23",
  rejected: "#dc3c3d",
  cancelled: "#666666",
};

export function PoStatusBadge({ status }: { status: PoStatus }) {
  return (
    <span className="badge">
      <span className="dot" style={{ background: PO[status] }} />
      {status[0].toUpperCase() + status.slice(1)}
    </span>
  );
}

export function SourceBadge({ source }: { source: "agent" | "user" }) {
  return source === "agent" ? <span className="badge agent">Agent drafted</span> : <span className="badge">Manual</span>;
}
