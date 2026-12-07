import { Link, useParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { ProductDetail } from "../api";
import { PoStatusBadge, StatusBadge } from "../components/Badges";
import { num, poNumber, shortDate } from "../format";
import { useApi } from "../useApi";

const SERIES = [
  { key: "shopify", label: "Shopify", color: "var(--shopify)" },
  { key: "amazon", label: "Amazon", color: "var(--amazon)" },
  { key: "wholesale", label: "Wholesale", color: "var(--wholesale)" },
  { key: "forecast", label: "Forecast", color: "#c4c9d0" },
] as const;

export function ProductPage() {
  const { id } = useParams();
  const { data, error } = useApi<ProductDetail>(`/api/products/${id}`);
  if (error) return <div className="error">{error}</div>;
  if (!data) return <p className="muted">Loading…</p>;
  const p = data.product;

  const chart = [
    ...data.weekly_sales.map((w) => ({ week: shortDate(w.week_start), ...w })),
    ...data.weekly_forecast.map((w) => ({ week: shortDate(w.week_start), forecast: w.forecast })),
  ];
  const today = shortDate(data.weekly_forecast[0].week_start);

  return (
    <>
      <div className="page-head">
        <div>
          <div className="muted mono">{p.sku}</div>
          <h1>{p.name}</h1>
          <div className="muted">
            {p.category} · {p.supplier_name} · {p.lead_time_days}-day lead time · case pack {p.case_pack} · MOQ {p.moq}
          </div>
        </div>
        <StatusBadge status={p.status} />
      </div>

      <div className="tiles">
        <Metric label="On hand" value={num(p.on_hand)}
                hint={Object.entries(p.on_hand_by_location).map(([k, v]) => `${k}: ${num(v)}`).join(" · ")} />
        <Metric label="On order" value={num(p.on_order)} />
        <Metric label="Avg daily demand" value={num(p.avg_daily_demand)} hint={`${p.trend_pct > 0 ? "+" : ""}${p.trend_pct}% trend`} />
        <Metric label="Days of cover" value={p.days_of_cover ?? "180+"} hint={p.stockout_date ? `stock-out ${shortDate(p.stockout_date)}` : undefined} />
        <Metric label="Safety stock" value={num(p.safety_stock)} hint="95% service level" />
        <Metric label="Reorder point" value={num(p.reorder_point)} hint={`position ${num(p.inventory_position)}`} />
        <Metric label="Recommended order" value={p.recommended_qty ? num(p.recommended_qty) : "–"} />
      </div>

      <div className="grid-2">
        <div className="card">
          <h2>Weekly units by channel, with 8-week forecast</h2>
          <div className="chart-legend">
            {SERIES.map((s) => (
              <span key={s.key}><i style={{ background: s.color }} />{s.label}</span>
            ))}
          </div>
          <ResponsiveContainer width="100%" height={300}>
            <BarChart data={chart} barCategoryGap={3}>
              <CartesianGrid vertical={false} stroke="#eef0f3" />
              <XAxis dataKey="week" tick={{ fontSize: 11, fill: "#666" }} interval={2} tickLine={false} axisLine={{ stroke: "#d0d4da" }} />
              <YAxis tick={{ fontSize: 11, fill: "#666" }} tickLine={false} axisLine={false} width={44} />
              <Tooltip cursor={{ fill: "rgba(0,0,0,0.04)" }} />
              <ReferenceLine x={today} stroke="#666" strokeDasharray="3 3" label={{ value: "today", fontSize: 11, fill: "#666", position: "insideTopLeft" }} />
              {SERIES.map((s) => (
                <Bar key={s.key} dataKey={s.key} name={s.label} stackId="units" fill={s.color} stroke="#fff" strokeWidth={1} />
              ))}
            </BarChart>
          </ResponsiveContainer>
        </div>

        <div>
          <div className="card">
            <h2>Channel mix</h2>
            <table>
              <thead>
                <tr><th>Channel</th><th className="num">Last 28 d</th><th className="num">Prior 28 d</th><th className="num">Change</th></tr>
              </thead>
              <tbody>
                {data.channel_mix.map((c) => (
                  <tr key={c.channel}>
                    <td style={{ textTransform: "capitalize" }}>{c.channel}</td>
                    <td className="num">{num(c.last_28_days)}</td>
                    <td className="num">{num(c.prior_28_days)}</td>
                    <td className="num">{c.change_pct === null ? "–" : `${c.change_pct > 0 ? "+" : ""}${c.change_pct}%`}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="card">
            <h2>Open orders</h2>
            {data.open_orders.length === 0 && <p className="muted">None.</p>}
            {data.open_orders.map((o) => (
              <div key={o.id} style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }}>
                <Link to={`/purchase-orders/${o.id}`}>{poNumber(o.po_number)}</Link>
                <span>{num(o.quantity)} units <PoStatusBadge status={o.status as never} /></span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </>
  );
}

function Metric({ label, value, hint }: { label: string; value: string | number; hint?: string }) {
  return (
    <div className="tile">
      <div className="label">{label}</div>
      <div className="value">{value}</div>
      {hint && <div className="muted small">{hint}</div>}
    </div>
  );
}
