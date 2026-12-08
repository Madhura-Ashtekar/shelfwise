import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, type PurchaseOrder } from "../api";
import { useAuth } from "../auth";
import { PoStatusBadge, SourceBadge } from "../components/Badges";
import { dateTime, money, num, poNumber, price } from "../format";
import { useApi } from "../useApi";

const ACTIONS: Record<string, { action: string; label: string; style?: string }[]> = {
  draft: [
    { action: "approve", label: "Approve", style: "primary" },
    { action: "reject", label: "Reject", style: "danger" },
  ],
  approved: [
    { action: "send", label: "Mark as sent to supplier", style: "primary" },
    { action: "cancel", label: "Cancel", style: "danger" },
  ],
  sent: [{ action: "receive", label: "Mark as received", style: "primary" }],
};

export function PurchaseOrderPage() {
  const { id } = useParams();
  const { can } = useAuth();
  const { data: po, error: loadError, setData, reload } = useApi<PurchaseOrder>(`/api/purchase-orders/${id}`);
  const [qty, setQty] = useState<Record<string, number>>({});
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (po) setQty(Object.fromEntries(po.lines.map((l) => [l.id, l.quantity])));
  }, [po]);

  if (loadError) return <div className="error">{loadError}</div>;
  if (!po) return <p className="muted">Loading…</p>;

  const editable = po.status === "draft" && can("planner");
  const dirty = po.lines.some((l) => qty[l.id] !== l.quantity);

  async function run(fn: () => Promise<PurchaseOrder>) {
    setBusy(true);
    setError(null);
    try {
      setData(await fn());
      setNote("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Request failed");
    } finally {
      setBusy(false);
    }
  }

  const saveLines = () =>
    run(() =>
      api<PurchaseOrder>(`/api/purchase-orders/${po.id}/lines`, {
        method: "PATCH",
        body: { version: po.version, lines: po.lines.map((l) => ({ line_id: l.id, quantity: qty[l.id] })) },
      }),
    );

  const transition = (action: string) =>
    run(() =>
      api<PurchaseOrder>(`/api/purchase-orders/${po.id}/transition`, {
        method: "POST",
        body: { action, version: po.version, note: note || null },
      }),
    );

  return (
    <>
      <div className="page-head">
        <div>
          <Link to="/purchase-orders" className="small">← Purchase orders</Link>
          <h1>{poNumber(po.po_number)} · {po.supplier_name}</h1>
          <div className="muted">
            Created {dateTime(po.created_at)}
            {po.created_by_email ? ` by ${po.created_by_email}` : " by the planning agent"} · supplier lead time{" "}
            {po.lead_time_days} days
          </div>
        </div>
        <div className="actions">
          <SourceBadge source={po.source} />
          <PoStatusBadge status={po.status} />
        </div>
      </div>

      {error && (
        <div className="error" role="alert">
          {error}{" "}
          <button onClick={() => { setError(null); void reload(); }}>Reload</button>
        </div>
      )}

      {po.rationale && (
        <div className="card">
          <h2>{po.source === "agent" ? "Why the agent proposed this" : "Notes"}</h2>
          <div className="rationale">{po.rationale}</div>
        </div>
      )}

      <div className="card">
        <h2>Lines</h2>
        <table>
          <thead>
            <tr>
              <th>SKU</th><th>Product</th><th className="num">Case pack</th><th className="num">MOQ</th>
              <th className="num">Quantity</th><th className="num">Unit cost</th><th className="num">Value</th>
            </tr>
          </thead>
          <tbody>
            {po.lines.map((l) => (
              <tr key={l.id}>
                <td className="mono"><Link to={`/products/${l.product_id}`}>{l.sku}</Link></td>
                <td>{l.name}</td>
                <td className="num">{l.case_pack}</td>
                <td className="num">{l.moq}</td>
                <td className="num">
                  {editable ? (
                    <input className="qty" type="number" min={1} step={l.case_pack} value={qty[l.id] ?? l.quantity}
                           aria-label={`Quantity for ${l.sku}`}
                           onChange={(e) => setQty({ ...qty, [l.id]: Number(e.target.value) })} />
                  ) : (
                    num(l.quantity)
                  )}
                  {l.proposed_quantity !== null && l.proposed_quantity !== l.quantity && (
                    <div className="muted small">agent proposed {num(l.proposed_quantity)}</div>
                  )}
                </td>
                <td className="num">{price(l.unit_cost)}</td>
                <td className="num">{money((qty[l.id] ?? l.quantity) * l.unit_cost)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div style={{ textAlign: "right", fontWeight: 650, marginTop: 10 }}>Total {money(po.total_value)}</div>
        {editable && dirty && (
          <div className="actions" style={{ marginTop: 10 }}>
            <button className="primary" disabled={busy} onClick={() => void saveLines()}>Save quantities</button>
            <button disabled={busy} onClick={() => setQty(Object.fromEntries(po.lines.map((l) => [l.id, l.quantity])))}>
              Discard
            </button>
          </div>
        )}
      </div>

      {can("planner") && ACTIONS[po.status] && (
        <div className="card">
          <h2>Decision</h2>
          {po.status === "draft" && (
            <div className="field">
              <label htmlFor="note">Note (optional)</label>
              <input id="note" value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)}
                     placeholder="e.g. Reduced oat drink quantity, promo ends next week" />
            </div>
          )}
          <div className="actions">
            {ACTIONS[po.status].map((a) => (
              <button key={a.action} className={a.style} disabled={busy || dirty} onClick={() => void transition(a.action)}>
                {a.label}
              </button>
            ))}
          </div>
          {dirty && <p className="muted small">Save or discard quantity changes first.</p>}
        </div>
      )}

      {po.decided_by_email && (
        <p className="muted">
          Decision by {po.decided_by_email}
          {po.decision_note ? `: “${po.decision_note}”` : ""}
        </p>
      )}
    </>
  );
}
