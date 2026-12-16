import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, session } from "./api";

export type Workspace = { id: number; name: string; slug?: string; role: string };
export type Me = { id: number; email: string; full_name: string; is_super_admin?: boolean; role?: string; workspaces?: Workspace[] };

type AuthCtx = {
  me: Me | null;
  loading: boolean;
  role: string;
  login: (email: string, password: string) => Promise<void>;
  logout: () => void;
  switchWorkspace: (id: number) => void;
  can: (...roles: string[]) => boolean;
};

const Ctx = createContext<AuthCtx | null>(null);

export function AuthProvider({ children, superRole = "admin" }: { children: ReactNode; superRole?: string }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    if (!session.token) {
      setMe(null);
      setLoading(false);
      return;
    }
    try {
      const m = await api<Me>("/api/auth/me");
      if (m.workspaces?.length && !m.workspaces.some((w) => String(w.id) === session.workspace)) {
        session.workspace = String(m.workspaces[0].id);
      }
      setMe(m);
    } catch {
      setMe(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
    const onLogout = () => setMe(null);
    window.addEventListener("auth:logout", onLogout);
    return () => window.removeEventListener("auth:logout", onLogout);
  }, [load]);

  const login = async (email: string, password: string) => {
    const r = await api<{ access_token: string }>("/api/auth/login", { body: { email, password } });
    session.token = r.access_token;
    setLoading(true);
    await load();
  };
  const logout = () => {
    session.token = null;
    setMe(null);
  };
  const switchWorkspace = (id: number) => {
    session.workspace = String(id);
    window.location.reload();
  };
  const role = me?.is_super_admin
    ? superRole
    : me?.workspaces?.find((w) => String(w.id) === session.workspace)?.role ?? me?.role ?? "viewer";
  const can = (...roles: string[]) => role === superRole || roles.includes(role);

  return <Ctx.Provider value={{ me, loading, role, login, logout, switchWorkspace, can }}>{children}</Ctx.Provider>;
}

export function useAuth() {
  const c = useContext(Ctx);
  if (!c) throw new Error("useAuth outside provider");
  return c;
}
