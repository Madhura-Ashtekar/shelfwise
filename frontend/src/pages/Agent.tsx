import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, FEEDBACK_REASONS, type AgentRun, type RunDraft, type RunFeedback, type TraceEntry } from "../api";
import { useAuth } from "../auth";
import { Markdown } from "../components/Markdown";
import { dateTime } from "../format";
import { useApi } from "../useApi";

export function AgentPage() {
  const { can } = useAuth();
  const { data: runs, reload } = useApi<AgentRun[]>("/api/agent/runs");
  const [params, setParams] = useSearchParams();
  const selected = params.get("run");
  const setSelected = (id: string) => setParams({ run: id });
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
              {run.llm_calls > 0 && (
                <p className="muted small">
                  Prompt {run.prompt_version} · {run.llm_calls} model calls ·{" "}
                  {run.input_tokens.toLocaleString()} tokens in,{" "}
                  {(run.output_tokens + run.thinking_tokens).toLocaleString()} out
                  {run.finished_at &&
                    ` · ${Math.round((Date.parse(run.finished_at) - Date.parse(run.started_at)) / 1000)} s`}
                </p>
              )}
              {run.summary && (
                <div className="notice">
                  <strong>Summary</strong>
                  <Markdown text={run.summary} />
                  {run.drafts_created > 0 && <Link to="/purchase-orders?status=draft">Review drafts →</Link>}
                </div>
              )}
              {run.error && <div className="error">{run.error}</div>}
              {run.status !== "running" && (
                <>
                  <Decisions drafts={run.drafts ?? []} />
                  <Feedback run={run} onSaved={(feedback) => setRun({ ...run, feedback })} />
                </>
              )}
              <h3>Steps</h3>
              <div className="trace">
                {(run.trace ?? []).map((t, i) => <Step key={i} entry={t} />)}
                {run.status === "running" && <p className="muted">Working…</p>}
              </div>
            </>
          )}
        </div>
        <div className="card">
          <h2>Recent runs</h2>
          <p className="small">
            <Link to="/agent/history">Full history by model and prompt version →</Link>
          </p>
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

const OUTCOME_LABEL: Record<RunDraft["outcome"], string> = {
  accepted: "approved as proposed",
  edited: "approved after edits",
  rejected: "rejected",
  pending: "awaiting review",
};

function Decisions({ drafts }: { drafts: RunDraft[] }) {
  if (drafts.length === 0) return null;
  return (
    <div className="decisions">
      <strong>What planners did with its drafts</strong>
      <table>
        <tbody>
          {drafts.map((d) => (
            <tr key={d.id}>
              <td>
                <Link to={`/purchase-orders/${d.id}`}>PO-{d.po_number}</Link>
                <div className="muted small">{d.supplier_name}</div>
              </td>
              <td>
                <span className={`badge outcome-${d.outcome}`}>{OUTCOME_LABEL[d.outcome]}</span>
                {d.decision_note && <div className="muted small">“{d.decision_note}”</div>}
              </td>
              <td className="small">
                {d.lines
                  .filter((l) => l.proposed !== l.final)
                  .map((l) => (
                    <div key={l.sku}>
                      <span className="mono">{l.sku}</span> {l.proposed.toLocaleString()} →{" "}
                      {l.final.toLocaleString()}
                    </div>
                  ))}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Feedback({ run, onSaved }: { run: AgentRun; onSaved: (f: RunFeedback[]) => void }) {
  const { user, can } = useAuth();
  const all = run.feedback ?? [];
  const mine = all.find((f) => f.user_id === user?.id);
  const others = all.filter((f) => f.user_id !== user?.id);
  const [rating, setRating] = useState<"up" | "down" | null>(mine?.rating ?? null);
  const [reasons, setReasons] = useState<string[]>(mine?.reasons ?? []);
  const [comment, setComment] = useState(mine?.comment ?? "");
  const [state, setState] = useState<"idle" | "saving" | "saved">("idle");
  const [error, setError] = useState<string | null>(null);

  // Show the saved rating again when another run is selected.
  useEffect(() => {
    setRating(mine?.rating ?? null);
    setReasons(mine?.reasons ?? []);
    setComment(mine?.comment ?? "");
    setState("idle");
  }, [run.id]);

  async function save() {
    if (!rating) return;
    setState("saving");
    setError(null);
    try {
      const r = await api<{ feedback: RunFeedback[] }>(`/api/agent/runs/${run.id}/feedback`, {
        method: "PUT",
        body: { rating, reasons: rating === "down" ? reasons : [], comment },
      });
      onSaved(r.feedback);
      setState("saved");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save feedback");
      setState("idle");
    }
  }

  const toggle = (code: string) =>
    setReasons(reasons.includes(code) ? reasons.filter((c) => c !== code) : [...reasons, code]);

  return (
    <div className="feedback">
      {can("planner") && (
        <>
          <strong>Was this run useful?</strong>
          <div className="tabs" style={{ marginTop: 8 }}>
            <button className={rating === "up" ? "on" : ""} aria-pressed={rating === "up"}
                    onClick={() => { setRating("up"); setState("idle"); }}>
              👍 Useful
            </button>
            <button className={rating === "down" ? "on" : ""} aria-pressed={rating === "down"}
                    onClick={() => { setRating("down"); setState("idle"); }}>
              👎 Not useful
            </button>
          </div>
          {rating === "down" && (
            <div className="tabs" aria-label="What went wrong">
              {Object.entries(FEEDBACK_REASONS).map(([code, label]) => (
                <button key={code} className={reasons.includes(code) ? "on" : ""}
                        aria-pressed={reasons.includes(code)}
                        onClick={() => { toggle(code); setState("idle"); }}>
                  {label}
                </button>
              ))}
            </div>
          )}
          {rating && (
            <>
              <div className="field">
                <label htmlFor="feedback-comment">Comment (optional)</label>
                <input id="feedback-comment" value={comment} maxLength={2000}
                       placeholder="e.g. Ignored the Alpenmilch shutdown"
                       onChange={(e) => { setComment(e.target.value); setState("idle"); }} />
              </div>
              <div className="actions">
                <button className="primary" disabled={state === "saving"} onClick={() => void save()}>
                  {mine ? "Update feedback" : "Save feedback"}
                </button>
                {state === "saved" && <span className="muted small" style={{ alignSelf: "center" }}>Saved</span>}
              </div>
            </>
          )}
          {error && <div className="error">{error}</div>}
        </>
      )}
      {others.length > 0 && (
        <div className="small" style={{ marginTop: 10 }}>
          {others.map((f) => (
            <div key={f.user_id}>
              {f.rating === "up" ? "👍" : "👎"} <strong>{f.user_email}</strong>
              {f.reasons.length > 0 && ` · ${f.reasons.map((c) => FEEDBACK_REASONS[c] ?? c).join(", ")}`}
              {f.comment && <span className="muted"> · “{f.comment}”</span>}
            </div>
          ))}
        </div>
      )}
    </div>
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
