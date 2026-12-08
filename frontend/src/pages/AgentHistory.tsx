import { useState } from "react";
import { useNavigate } from "react-router-dom";
import type { AgentHistory, HistoryRun, VersionSummary } from "../api";
import { dateTime } from "../format";
import { useApi } from "../useApi";

const pct = (v: number | null) => (v === null ? "–" : `${Math.round(v * 100)}%`);
const usd = (v: number | null) =>
  v === null ? "free tier" : v === 0 ? "–" : v < 0.01 ? `$${v.toFixed(4)}` : `$${v.toFixed(2)}`;
const secs = (v: number | null) => (v === null ? "–" : `${Math.round(v)} s`);

export function AgentHistoryPage() {
  const { data, error } = useApi<AgentHistory>("/api/agent/history");
  const [version, setVersion] = useState<string | null>(null);
  const navigate = useNavigate();

  const runs = data?.runs.filter((r) => version === null || r.version === version) ?? [];
  const latestLlm = data?.runs.find((r) => r.mode === "llm")?.version;

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Run history</h1>
          <div className="muted">
            Every planning run with the model and prompt version it used, what it cost, and what planners did with
            its drafts. The eval column is the same version's score on the offline test suite, so a version that
            scored well before release can be checked against how planners judge it in use.
          </div>
        </div>
      </div>
      {error && <div className="error">{error}</div>}

      <div className="card">
        <h2>By version</h2>
        {data && data.versions.length === 0 && <p className="muted">No runs yet.</p>}
        {data && data.versions.length > 0 && (
          <div style={{ overflowX: "auto" }}>
            <table>
              <thead>
                <tr>
                  <th>Model · prompt</th>
                  <th className="num">Runs</th>
                  <th className="num" title="Pass rate on the offline eval suite, mean over cases">Eval score</th>
                  <th className="num" title="Drafts approved without changing any quantity">Approved as proposed</th>
                  <th className="num" title="Drafts approved after a planner changed quantities">Approved after edits</th>
                  <th className="num">Rejected</th>
                  <th className="num" title="Average change planners made to the agent's quantities on approved drafts">
                    Avg qty change
                  </th>
                  <th className="num">Planner rating</th>
                  <th className="num">Median time</th>
                  <th className="num">Cost per run</th>
                  <th>Last used</th>
                </tr>
              </thead>
              <tbody>
                {data.versions.map((v) => (
                  <VersionRow key={v.version} v={v} current={v.version === latestLlm}
                              selected={v.version === version}
                              onSelect={() => setVersion(v.version === version ? null : v.version)} />
                ))}
              </tbody>
            </table>
          </div>
        )}
        <p className="muted small">
          Approval shares count decided drafts only; pending drafts are left out. Cost uses paid-tier list prices at
          the time of the run. Click a version to filter the runs below.
        </p>
      </div>

      <div className="card">
        <h2>Runs{version && <> · {version}</>}</h2>
        {version && (
          <div className="tabs">
            <button onClick={() => setVersion(null)}>Show all versions</button>
          </div>
        )}
        <div style={{ overflowX: "auto" }}>
          <table>
            <thead>
              <tr>
                <th>Started</th>
                <th>Model · prompt</th>
                <th>Status</th>
                <th>Drafts and decisions</th>
                <th className="num">Tokens in / out</th>
                <th className="num">Cost</th>
                <th className="num">Time</th>
                <th className="num">Rating</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((r) => (
                <RunRow key={r.id} r={r} onOpen={() => navigate(`/agent?run=${r.id}`)} />
              ))}
              {data && runs.length === 0 && (
                <tr>
                  <td colSpan={8} className="muted">No runs.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}

function VersionRow(props: { v: VersionSummary; current: boolean; selected: boolean; onSelect: () => void }) {
  const { v } = props;
  return (
    <tr className="clickable" onClick={props.onSelect} style={{ fontWeight: props.selected ? 650 : 400 }}>
      <td>
        {v.version} {props.current && <span className="badge agent">current</span>}
        <div className="muted small">since {dateTime(v.first_run)}</div>
      </td>
      <td className="num">
        {v.runs}
        {v.failed > 0 && <div className="muted small">{v.failed} failed</div>}
      </td>
      <td className="num">
        {v.eval ? (
          <span title={`95% CI ${pct(v.eval.ci[0])}–${pct(v.eval.ci[1])}, ${v.eval.runs} runs on ${v.eval.cases} of ${v.eval.all_cases} cases (${v.eval.date})`}>
            {pct(v.eval.pass_rate)}
          </span>
        ) : (
          <span className="muted">not evaluated</span>
        )}
      </td>
      <td className="num">{pct(v.accepted_share)}</td>
      <td className="num">{pct(v.edited_share)}</td>
      <td className="num">{pct(v.rejected_share)}</td>
      <td className="num">{v.avg_quantity_change === null ? "–" : `±${pct(v.avg_quantity_change)}`}</td>
      <td className="num">
        {v.thumbs_up + v.thumbs_down === 0 ? (
          <span className="muted">no ratings</span>
        ) : (
          <>
            {pct(v.approval_rating)} positive
            <div className="muted small">
              {v.thumbs_up} up · {v.thumbs_down} down
            </div>
          </>
        )}
      </td>
      <td className="num">{secs(v.median_seconds)}</td>
      <td className="num">{v.mode === "rule_based" ? "–" : usd(v.avg_cost_usd)}</td>
      <td>{dateTime(v.last_run)}</td>
    </tr>
  );
}

function RunRow({ r, onOpen }: { r: HistoryRun; onOpen: () => void }) {
  const o = r.outcomes;
  const parts = [
    o.accepted && `${o.accepted} approved`,
    o.edited && `${o.edited} edited`,
    o.rejected && `${o.rejected} rejected`,
    o.pending && `${o.pending} awaiting review`,
  ].filter(Boolean);
  return (
    <tr className="clickable" onClick={onOpen}>
      <td>
        {dateTime(r.started_at)}
        <div className="muted small">{r.triggered_by_email}</div>
      </td>
      <td>{r.version}</td>
      <td>
        <span className="badge">{r.status}</span>
      </td>
      <td>
        {r.drafts === 0 ? <span className="muted">no drafts</span> : `${r.drafts}: ${parts.join(", ")}`}
      </td>
      <td className="num">
        {r.mode === "llm" ? `${r.input_tokens.toLocaleString()} / ${r.output_tokens.toLocaleString()}` : "–"}
      </td>
      <td className="num">{r.mode === "llm" ? usd(r.cost_usd) : "–"}</td>
      <td className="num">{secs(r.seconds)}</td>
      <td className="num">
        {r.thumbs_up > 0 && <span aria-label={`${r.thumbs_up} thumbs up`}>👍 {r.thumbs_up} </span>}
        {r.thumbs_down > 0 && <span aria-label={`${r.thumbs_down} thumbs down`}>👎 {r.thumbs_down}</span>}
        {r.thumbs_up + r.thumbs_down === 0 && <span className="muted">–</span>}
      </td>
    </tr>
  );
}
