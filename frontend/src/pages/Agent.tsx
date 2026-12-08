import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, type AgentRun, type TraceEntry } from "../api";
import { useAuth } from "../auth";
import { Markdown } from "../components/Markdown";
import { dateTime } from "../format";
import { useApi } from "../useApi";

export function AgentPage() {
  const { can } = useAuth();
  const { data: runs, reload } = useApi<AgentRun[]>("/api/agent/runs");
  const [selected, setSelected] = useState<string | null>(null);
  const [run, setRun] = useState<AgentRun | null>(null);
  const [error, setError] = useState<string | null>(null);

  const current = selected ?? runs?.[0]?.id ?? null;

  // Poll the selected run while it is still working.
  useEffect(() => {
    if (!current) return;
    let stop = false;
    let timer: number | undefined;
    const load = async () => {
      const r = await api<AgentRun>(`/api/agent/runs/${current}`);
      if (stop) return;
      setRun(r);
      if (r.status === "running") timer = window.setTimeout(load, 1500);
      else void reload();
    };
    void load();
    return () => {
      stop = true;
      window.clearTimeout(timer);
    };
  }, [current, reload]);

  async function start() {
    setError(null);
    try {
      const r = await api<{ id: string }>("/api/agent/runs", { method: "POST" });
      setSelected(r.id);
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not start run");
    }
  }

  async function stopRun() {
    if (!run) return;
    setError(null);
    try {
      await api(`/api/agent/runs/${run.id}/stop`, { method: "POST" });
      setRun(await api<AgentRun>(`/api/agent/runs/${run.id}`));
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not stop run");
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Planning agent</h1>
          <div className="muted">
            Reviews products at risk and drafts purchase orders with its reasoning. It can only create drafts; a
            planner approves every order.
          </div>
        </div>
        {can("planner") && (
          <div style={{ display: "flex", gap: 8 }}>
            {run?.status === "running" && (
              <button className="danger" onClick={() => void stopRun()}>
                Stop run
              </button>
            )}
            <button className="primary" onClick={() => void start()} disabled={run?.status === "running"}>
              {run?.status === "running" ? "Running…" : "Run planning review"}
            </button>
          </div>
        )}
      </div>
      {error && <div className="error">{error}</div>}

      <div className="grid-2">
        <div className="card">
          {!run && <p className="muted">No runs yet.</p>}
          {run && (
            <>
              <h2>
                Run from {dateTime(run.started_at)}{" "}
                <span className="badge">{run.status}</span>{" "}
                <span className="badge">{run.mode === "llm" ? run.model : "rule-based"}</span>
              </h2>
              {run.summary && (
                <div className="notice">
                  <strong>Summary</strong>
                  <Markdown text={run.summary} />
                  {run.drafts_created > 0 && <Link to="/purchase-orders?status=draft">Review drafts →</Link>}
                </div>
              )}
              {run.error && <div className="error">{run.error}</div>}
              <div className="trace">
                {(run.trace ?? []).map((t, i) => <Step key={i} entry={t} />)}
                {run.status === "running" && <p className="muted">Working…</p>}
              </div>
            </>
          )}
        </div>
        <div className="card">
          <h2>Recent runs</h2>
          <table>
            <tbody>
              {runs?.map((r) => (
                <tr key={r.id} className="clickable" onClick={() => setSelected(r.id)}
                    style={{ fontWeight: r.id === current ? 650 : 400 }}>
                  <td>{dateTime(r.started_at)}<div className="muted small">{r.triggered_by_email}</div></td>
                  <td>{r.status}</td>
                  <td className="num">{r.drafts_created} drafts</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}

function Step({ entry }: { entry: TraceEntry }) {
  if (entry.type === "assistant") {
    return (
      <div className="step assistant">
        <strong>Agent</strong>
        <Markdown text={entry.text ?? ""} />
      </div>
    );
  }
  return (
    <div className={`step ${entry.is_error ? "error" : ""}`}>
      <strong className="mono">{entry.tool}</strong>
      {entry.is_error && <span className="badge" style={{ marginLeft: 8 }}>rejected by validation</span>}
      <details>
        <summary className="small muted">input</summary>
        <pre>{JSON.stringify(entry.input, null, 2)}</pre>
      </details>
      <details open={entry.is_error}>
        <summary className="small muted">result</summary>
        <pre>{prettify(entry.result)}</pre>
      </details>
    </div>
  );
}

function prettify(s?: string) {
  if (!s) return "";
  try {
    return JSON.stringify(JSON.parse(s), null, 2);
  } catch {
    return s;
  }
}
