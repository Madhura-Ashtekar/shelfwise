import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AuthProvider, useAuth } from "./auth";
import { Layout } from "./components/Layout";
import { AgentPage } from "./pages/Agent";
import { AgentHistoryPage } from "./pages/AgentHistory";
import { AuditLogPage } from "./pages/AuditLog";
import { DashboardPage } from "./pages/Dashboard";
import { LoginPage } from "./pages/Login";
import { ProductPage } from "./pages/Product";
import { PurchaseOrderPage } from "./pages/PurchaseOrder";
import { PurchaseOrdersPage } from "./pages/PurchaseOrders";
import { SignupPage } from "./pages/Signup";
import "./styles.css";

function App() {
  const { user, loading } = useAuth();
  if (loading) return null;
  if (!user)
    return (
      <Routes>
        <Route path="signup" element={<SignupPage />} />
        <Route path="*" element={<LoginPage />} />
      </Routes>
    );
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<DashboardPage />} />
        <Route path="products/:id" element={<ProductPage />} />
        <Route path="purchase-orders" element={<PurchaseOrdersPage />} />
        <Route path="purchase-orders/:id" element={<PurchaseOrderPage />} />
        <Route path="agent" element={<AgentPage />} />
        <Route path="agent/history" element={<AgentHistoryPage />} />
        <Route path="audit-log" element={<AuditLogPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
      <Route path="signup" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <App />
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>,
);
