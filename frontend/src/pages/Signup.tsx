import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth, type SignupForm } from "../auth";

const EMPTY: SignupForm = { company_name: "", full_name: "", email: "", password: "" };

export function SignupPage() {
  const { signup } = useAuth();
  const navigate = useNavigate();
  const [form, setForm] = useState<SignupForm>(EMPTY);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const set = (key: keyof SignupForm) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setForm({ ...form, [key]: e.target.value });

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await signup(form);
      navigate("/", { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-up failed");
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
          Create your own workspace. It comes with a sample catalog and six months of sales history, visible only
          to you.
        </p>
        {error && <div className="error" role="alert">{error}</div>}
        <div className="field">
          <label htmlFor="company">Company name</label>
          <input id="company" value={form.company_name} onChange={set("company_name")} required minLength={2}
                 maxLength={80} autoComplete="organization" />
        </div>
        <div className="field">
          <label htmlFor="name">Your name</label>
          <input id="name" value={form.full_name} onChange={set("full_name")} required maxLength={80}
                 autoComplete="name" />
        </div>
        <div className="field">
          <label htmlFor="email">Email</label>
          <input id="email" type="email" value={form.email} onChange={set("email")} required autoComplete="email" />
        </div>
        <div className="field">
          <label htmlFor="password">Password</label>
          <input id="password" type="password" value={form.password} onChange={set("password")} required
                 minLength={10} maxLength={256} autoComplete="new-password" aria-describedby="pw-hint" />
          <div id="pw-hint" className="muted small" style={{ marginTop: 4 }}>At least 10 characters.</div>
        </div>
        <button className="primary" style={{ width: "100%" }} disabled={busy}>
          {busy ? "Setting up your workspace…" : "Create workspace"}
        </button>
        <p className="small" style={{ textAlign: "center", margin: "14px 0 0" }}>
          Already have an account? <Link to="/">Sign in</Link>
        </p>
      </form>
    </div>
  );
}
