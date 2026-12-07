import { useNavigate, useSearchParams } from "react-router-dom";
import type { PoStatus, PurchaseOrderSummary } from "../api";
import { PoStatusBadge, SourceBadge } from "../components/Badges";
import { dateTime, money, poNumber } from "../format";
import { useApi } from "../useApi";

const FILTERS: (PoStatus | "all")[] = ["all", "draft", "approved", "sent", "received", "rejected", "cancelled"];

export function PurchaseOrdersPage() {
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "all";
  const { data, error } = useApi<PurchaseOrderSummary[]>(
    status === "all" ? "/api/purchase-orders" : `/api/purchase-orders?status=${encodeURIComponent(status)}`,
  );
  const navigate = useNavigate();

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Purchase orders</h1>
          <div className="muted">Agent drafts wait here for a planner to review, edit and approve.</div>
        </div>
      </div>
      <div className="tabs" role="tablist">
        {FILTERS.map((f) => (
          <button key={f} className={f === status ? "on" : ""} onClick={() => setParams(f === "all" ? {} : { status: f })}>
            {f[0].toUpperCase() + f.slice(1)}
          </button>
        ))}
      </div>
      {error && <div className="error">{error}</div>}
      <div className="card">
        <table>
          <thead>
            <tr>
              <th>PO</th><th>Status</th><th>Source</th><th>Supplier</th>
              <th className="num">Lines</th><th className="num">Value</th><th>Created</th>
            </tr>
          </thead>
          <tbody>
            {data?.map((po) => (
              <tr key={po.id} className="clickable" onClick={() => navigate(`/purchase-orders/${po.id}`)}>
                <td className="mono">{poNumber(po.po_number)}</td>
                <td><PoStatusBadge status={po.status} /></td>
                <td><SourceBadge source={po.source} /></td>
                <td>{po.supplier_name}</td>
                <td className="num">{po.line_count}</td>
                <td className="num">{money(po.total_value)}</td>
                <td className="muted">{dateTime(po.created_at)}</td>
              </tr>
            ))}
            {data?.length === 0 && (
              <tr><td colSpan={7} className="muted">No purchase orders. Run the planning agent to draft some.</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </>
  );
}
