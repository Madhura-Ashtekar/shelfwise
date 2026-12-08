import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../auth";

// Public demo data only: these accounts exist to be tried.
const DEMO_PASSWORD = "shelfwise-demo";

const DEMO_USERS = [
  ["planner@alpineoats.test", "Planner · Alpine Oats"],
  ["admin@alpineoats.test", "Admin · Alpine Oats"],
  ["viewer@alpineoats.test", "Viewer (read-only) · Alpine Oats"],
  ["admin@nordicskin.test", "Admin · Nordic Skin (other tenant)"],
];

export function LoginPage() {
  const { login } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email, password);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-wrap">
      <form className="login-card" onSubmit={submit}>
        <h1>
          Shelf<span style={{ color: "var(--accent)" }}>Wise</span>
        </h1>
        <p className="muted" style={{ marginTop: 0 }}>
          Inventory planning for omni-channel consumer brands
        </p>
        {error && <div className="error" role="alert">{error}</div>}
        <div className="field">
          <label htmlFor="email">Email</label>
          <input id="email" type="email" autoComplete="username" value={email}
                 onChange={(e) => setEmail(e.target.value)} required />
        </div>
        <div className="field">
          <label htmlFor="password">Password</label>
          <input id="password" type="password" autoComplete="current-password" value={password}
                 onChange={(e) => setPassword(e.target.value)} required />
        </div>
        <button className="primary" style={{ width: "100%" }} disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
        <p className="small" style={{ textAlign: "center", margin: "14px 0 0" }}>
          New here? <Link to="/signup">Create a free workspace</Link>
        </p>
        <div className="demo-users" style={{ marginTop: 18 }}>
          <div className="muted small">Or try a shared demo account (click to fill in):</div>
          {DEMO_USERS.map(([address, label]) => (
            <button type="button" key={address} onClick={() => { setEmail(address); setPassword(DEMO_PASSWORD); }}>
              <span className="mono">{address}</span>
              <div className="muted small">{label}</div>
            </button>
          ))}
        </div>
      </form>
    </div>
  );
}
