import { Navigate, Route, Routes } from "react-router-dom";
import { Activity, AlertOctagon, Boxes, DollarSign, FileCode2, LayoutDashboard, Rocket, ScrollText, Settings, Ship, Users, AppWindow } from "lucide-react";
import Layout, { type NavItem } from "./components/Layout";
import { Loading } from "./components/ui";
import { useAuth } from "./lib/auth";
import Login from "./pages/Login";
import Overview from "./pages/Overview";
import Inventory from "./pages/Inventory";
import Applications from "./pages/Applications";
import Deployments from "./pages/Deployments";
import DeploymentDetail from "./pages/DeploymentDetail";
import Kubernetes from "./pages/Kubernetes";
import Terraform from "./pages/Terraform";
import Monitoring from "./pages/Monitoring";
import Logs from "./pages/Logs";
import Incidents from "./pages/Incidents";
import IncidentDetail from "./pages/IncidentDetail";
import Costs from "./pages/Costs";
import Team from "./pages/Team";
import SettingsPage from "./pages/Settings";

const NAV: NavItem[] = [
  { to: "/", label: "Overview", icon: LayoutDashboard },
  { to: "/inventory", label: "Infrastructure", icon: Boxes },
  { to: "/applications", label: "Applications", icon: AppWindow, roles: ["devops", "developer"] },
  { to: "/deployments", label: "Deployments", icon: Rocket, roles: ["devops", "developer"] },
  { to: "/kubernetes", label: "Kubernetes", icon: Ship },
  { to: "/terraform", label: "Terraform", icon: FileCode2, roles: ["devops", "developer"] },
  { to: "/monitoring", label: "Monitoring", icon: Activity },
  { to: "/logs", label: "Logs", icon: ScrollText, roles: ["devops", "developer"] },
  { to: "/incidents", label: "Incidents", icon: AlertOctagon },
  { to: "/costs", label: "Costs", icon: DollarSign },
  { to: "/team", label: "Team & access", icon: Users },
  { to: "/settings", label: "Settings", icon: Settings },
];

export default function App() {
  const { me, loading } = useAuth();
  if (loading) return <div className="p-8"><Loading /></div>;
  if (!me)
    return (
      <Login brand="CloudOps" tagline="Infrastructure, deployments & observability"
        demoAccounts={[
          { label: "Super Admin", email: "admin@cloudops.local", password: "Admin@12345" },
          { label: "DevOps", email: "devops@cloudops.local", password: "Devops@12345" },
          { label: "Developer", email: "dev@cloudops.local", password: "Developer@12345" },
          { label: "Viewer", email: "viewer@cloudops.local", password: "Viewer@12345" },
        ]} />
    );
  return (
    <Routes>
      <Route element={<Layout brand="CloudOps" tagline="Cloud operations platform" nav={NAV} />}>
        <Route index element={<Overview />} />
        <Route path="inventory" element={<Inventory />} />
        <Route path="applications" element={<Applications />} />
        <Route path="deployments" element={<Deployments />} />
        <Route path="deployments/:id" element={<DeploymentDetail />} />
        <Route path="kubernetes" element={<Kubernetes />} />
        <Route path="terraform" element={<Terraform />} />
        <Route path="monitoring" element={<Monitoring />} />
        <Route path="logs" element={<Logs />} />
        <Route path="incidents" element={<Incidents />} />
        <Route path="incidents/:id" element={<IncidentDetail />} />
        <Route path="costs" element={<Costs />} />
        <Route path="team" element={<Team />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="*" element={<Navigate to="/" />} />
      </Route>
    </Routes>
  );
}

