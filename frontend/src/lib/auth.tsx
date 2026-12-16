import { createContext, ReactNode, useCallback, useContext, useEffect, useState } from "react";
import { api, tokens } from "./api";

export type User = { id: number; email: string; full_name: string; role: string; workspace_id?: number | null; [k: string]: any };

type Ctx = {
  user: User | null;
  ready: boolean;
  login: (email: string, password: string) => Promise<void>;
  logout: () => void;
  refreshMe: () => Promise<void>;
  hasRole: (...roles: string[]) => boolean;
};

const AuthCtx = createContext<Ctx | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [ready, setReady] = useState(false);

  const refreshMe = useCallback(async () => {
    if (!tokens.access) { setUser(null); return; }
    try { setUser(await api<User>("/auth/me")); } catch { setUser(null); }
  }, []);

  useEffect(() => { refreshMe().finally(() => setReady(true)); }, [refreshMe]);

  const login = async (email: string, password: string) => {
    const r = await api<{ access_token: string; refresh_token: string }>("/auth/login", { method: "POST", json: { email, password } });
    tokens.save(r.access_token, r.refresh_token);
    await refreshMe();
  };
  const logout = () => {
    api("/auth/logout", { method: "POST", json: { refresh_token: tokens.refresh } }).catch(() => {});
    tokens.clear();
    setUser(null);
  };
  const hasRole = (...roles: string[]) => !!user && roles.includes(user.role);

  return <AuthCtx.Provider value={{ user, ready, login, logout, refreshMe, hasRole }}>{children}</AuthCtx.Provider>;
}

export function useAuth() {
  const c = useContext(AuthCtx);
  if (!c) throw new Error("useAuth outside AuthProvider");
  return c;
}
