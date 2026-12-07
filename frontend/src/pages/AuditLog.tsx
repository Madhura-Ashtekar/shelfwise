import type { AuditEntry } from "../api";
import { dateTime } from "../format";
import { useApi } from "../useApi";

export function AuditLogPage() {
  const { data, error } = useApi<AuditEntry[]>("/api/audit-log?limit=200");
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Audit log</h1>
          <div className="muted">Append-only record of every sign-in, agent action and order decision.</div>
        </div>
      </div>
      {error && <div className="error">{error}</div>}
      <div className="card">
        <table>
          <thead>
            <tr><th>When</th><th>Actor</th><th>Action</th><th>Details</th></tr>
          </thead>
          <tbody>
            {data?.map((e) => (
              <tr key={e.id}>
                <td className="muted" style={{ whiteSpace: "nowrap" }}>{dateTime(e.created_at)}</td>
                <td>
                  {e.actor_type === "agent" ? <span className="badge agent">agent</span> : e.actor_label}
                </td>
                <td className="mono">{e.action}</td>
                <td className="mono muted">{JSON.stringify(e.details)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
