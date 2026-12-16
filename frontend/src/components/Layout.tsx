import { NavLink, Outlet } from "react-router-dom";
import { LogOut } from "lucide-react";
import type { ComponentType } from "react";
import { useAuth } from "../lib/auth";
import { session } from "../lib/api";

export type NavItem = { to: string; label: string; icon: ComponentType<{ size?: number }>; roles?: string[] };

export default function Layout({ brand, tagline, nav, banner }: { brand: string; tagline: string; nav: NavItem[]; banner?: string }) {
  const { me, role, logout, switchWorkspace, can } = useAuth();
  return (
    <div className="flex h-full">
      <aside className="flex w-60 shrink-0 flex-col border-r border-slate-800 bg-slate-950">
        <div className="px-5 py-5">
          <div className="text-lg font-bold tracking-tight text-white">{brand}</div>
          <div className="text-xs text-slate-500">{tagline}</div>
        </div>
        <nav className="flex-1 space-y-0.5 overflow-y-auto px-3">
          {nav.filter((n) => !n.roles || can(...n.roles)).map((n) => (
            <NavLink key={n.to} to={n.to} end={n.to === "/"}
              className={({ isActive }) => `flex items-center gap-2.5 rounded-md px-3 py-2 text-sm ${isActive ? "bg-sky-500/15 text-sky-300" : "text-slate-400 hover:bg-slate-900 hover:text-slate-200"}`}>
              <n.icon size={16} /> {n.label}
            </NavLink>
          ))}
        </nav>
        <div className="border-t border-slate-800 p-4 text-xs">
          {me?.workspaces && me.workspaces.length > 1 && (
            <select className="input mb-2 py-1 text-xs" value={session.workspace ?? ""} onChange={(e) => switchWorkspace(Number(e.target.value))}>
              {me.workspaces.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
            </select>
          )}
          <div className="truncate text-slate-300">{me?.email}</div>
          <div className="mb-2 text-slate-500">role: <span className="font-mono">{role}</span></div>
          <button onClick={logout} className="flex items-center gap-1 text-slate-400 hover:text-white"><LogOut size={14} /> Sign out</button>
        </div>
      </aside>
      <main className="flex-1 overflow-y-auto">
        {banner && <div className="border-b border-amber-500/30 bg-amber-500/10 px-6 py-2 text-xs text-amber-200">{banner}</div>}
        <div className="mx-auto max-w-7xl p-6"><Outlet /></div>
      </main>
    </div>
  );
}
