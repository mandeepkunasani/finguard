import "./lib/backend";
import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { Activity, Bell, Briefcase, Cpu, Database, Gauge, LayoutDashboard, Search, Settings, ShieldCheck, SlidersHorizontal } from "lucide-react";
import "./index.css";
import { AuthProvider } from "./lib/auth";
import { Shell, NavGroup } from "./components/Shell";
import { LoginPage } from "./components/LoginPage";
import Overview from "./pages/Overview";
import Alerts from "./pages/Alerts";
import TransactionDetail from "./pages/TransactionDetail";
import SearchPage from "./pages/SearchPage";
import Cases from "./pages/Cases";
import CaseDetail from "./pages/CaseDetail";
import Rules from "./pages/Rules";
import Models from "./pages/Models";
import Ingestion from "./pages/Ingestion";
import Admin from "./pages/Admin";
import SystemPage from "./pages/SystemPage";

const groups: NavGroup[] = [
  { items: [{ to: "/", label: "Overview", icon: <LayoutDashboard /> }] },
  {
    title: "Investigation",
    items: [
      { to: "/alerts", label: "Alert queue", icon: <Bell /> },
      { to: "/cases", label: "Cases", icon: <Briefcase /> },
      { to: "/search", label: "Search", icon: <Search /> },
    ],
  },
  {
    title: "Detection",
    items: [
      { to: "/rules", label: "Rules & scoring", icon: <SlidersHorizontal /> },
      { to: "/models", label: "ML models", icon: <Cpu />, roles: ["admin", "risk_manager", "analyst", "auditor"] },
      { to: "/ingestion", label: "Ingestion", icon: <Database />, roles: ["admin", "analyst", "risk_manager"] },
    ],
  },
  {
    title: "Platform",
    items: [
      { to: "/system", label: "System health", icon: <Activity /> },
      { to: "/admin", label: "Admin & audit", icon: <Settings />, roles: ["admin", "auditor"] },
    ],
  },
];

const demo = [
  { email: "admin@finguard.local", password: "Admin@12345", role: "Admin" },
  { email: "analyst@finguard.local", password: "Analyst@12345", role: "Fraud analyst" },
  { email: "risk@finguard.local", password: "Risk@12345", role: "Risk manager" },
  { email: "auditor@finguard.local", password: "Auditor@12345", role: "Read-only auditor" },
];

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <Routes>
          <Route path="/login" element={<LoginPage appName="FinGuard" tagline="Fraud detection & risk intelligence" logo={<ShieldCheck className="h-5 w-5" />} demoAccounts={demo} />} />
          <Route element={<Shell appName="FinGuard" tagline="Risk intelligence" logo={<ShieldCheck className="h-4 w-4" />} groups={groups} footer={<>Educational decision-support system. Not a certified banking system. <Gauge className="inline h-3 w-3" /></>} />}>
            <Route index element={<Overview />} />
            <Route path="alerts" element={<Alerts />} />
            <Route path="transactions/:id" element={<TransactionDetail />} />
            <Route path="search" element={<SearchPage />} />
            <Route path="cases" element={<Cases />} />
            <Route path="cases/:id" element={<CaseDetail />} />
            <Route path="rules" element={<Rules />} />
            <Route path="models" element={<Models />} />
            <Route path="ingestion" element={<Ingestion />} />
            <Route path="system" element={<SystemPage />} />
            <Route path="admin" element={<Admin />} />
          </Route>
        </Routes>
      </AuthProvider>
    </BrowserRouter>
  </React.StrictMode>
);
