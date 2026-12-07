import { Link, useNavigate } from "react-router-dom";
import type { Dashboard } from "../api";
import { StatusBadge } from "../components/Badges";
import { money, num } from "../format";
import { useApi } from "../useApi";

export function DashboardPage() {
  const { data, error } = useApi<Dashboard>("/api/dashboard");
  const navigate = useNavigate();
  if (error) return <div className="error">{error}</div>;
  if (!data) return <p className="muted">Loading…</p>;
  const c = data.status_counts;

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Inventory health</h1>
          <div className="muted">Forecast, reorder points and recommended orders across Shopify, Amazon and wholesale.</div>
        </div>
        {data.drafts_awaiting_review > 0 && (
          <Link className="btn" to="/purchase-orders?status=draft">
            {data.drafts_awaiting_review} draft order(s) to review →
          </Link>
        )}
      </div>

      <div className="tiles">
        <Tile label="Critical: will stock out" value={c.critical} />
        <Tile label="Below reorder point" value={c.reorder} />
        <Tile label="Overstock" value={c.overstock} />
        <Tile label="Healthy" value={c.healthy} />
        <Tile label="Inventory value" value={money(data.inventory_value)} />
        <Tile label="On order (approved + sent)" value={money(data.open_po_value)} />
      </div>

      <div className="card">
        <h2>Products by urgency</h2>
        <table>
          <thead>
            <tr>
              <th>Status</th>
              <th>SKU</th>
              <th>Product</th>
              <th>Supplier</th>
              <th className="num">On hand</th>
              <th className="num">On order</th>
              <th className="num">Avg / day</th>
              <th className="num">Trend</th>
              <th className="num">Days of cover</th>
              <th className="num">Lead time</th>
              <th className="num">Recommended</th>
            </tr>
          </thead>
          <tbody>
            {data.products.map((p) => (
              <tr key={p.id} className="clickable" onClick={() => navigate(`/products/${p.id}`)}>
                <td><StatusBadge status={p.status} /></td>
                <td className="mono">{p.sku}</td>
                <td>{p.name}</td>
                <td className="muted">{p.supplier_name}</td>
                <td className="num">{num(p.on_hand)}</td>
                <td className="num">{p.on_order ? num(p.on_order) : "–"}</td>
                <td className="num">{num(p.avg_daily_demand)}</td>
                <td className="num">{p.trend_pct > 0 ? "+" : ""}{p.trend_pct}%</td>
                <td className="num" style={{ fontWeight: p.days_of_cover !== null && p.days_of_cover < p.lead_time_days ? 700 : 400 }}>
                  {p.days_of_cover ?? "180+"}
                </td>
                <td className="num">{p.lead_time_days} d</td>
                <td className="num">{p.recommended_qty ? num(p.recommended_qty) : "–"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function Tile({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="tile">
      <div className="label">{label}</div>
      <div className="value">{value}</div>
    </div>
  );
}
