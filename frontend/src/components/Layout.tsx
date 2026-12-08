import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "../auth";

export function Layout() {
  const { user, logout, can } = useAuth();
  return (
    <div className="shell">
      <nav className="sidebar" aria-label="Main">
        <div className="brand">
          Shelf<span>Wise</span>
        </div>
        <NavLink to="/" end>
          Dashboard
        </NavLink>
        <NavLink to="/purchase-orders">Purchase orders</NavLink>
        <NavLink to="/agent" end>
          Planning agent
        </NavLink>
        <NavLink to="/agent/history">Run history</NavLink>
        {can("admin") && <NavLink to="/audit-log">Audit log</NavLink>}
        <div className="spacer" />
        <div className="userbox">
          <strong>{user?.tenant_name}</strong>
          {user?.full_name} · {user?.role}
          <div style={{ marginTop: 8 }}>
            <button onClick={() => void logout()}>Sign out</button>
          </div>
        </div>
      </nav>
      <main>
        <Outlet />
      </main>
    </div>
  );
}
