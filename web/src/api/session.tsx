import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, getToken, setToken } from "./client";
import type { Session } from "./types";

interface Ctx {
  session: Session | null;
  isAdmin: boolean;
  /** Controls that change shared state (simulator, configuration, engine lifecycle). */
  login: (token: string) => Promise<string | null>;
  logout: () => void;
  canSim: boolean;
}
const SessionContext = createContext<Ctx>({ session: null, isAdmin: false, canSim: false, login: async () => "unavailable", logout: () => {} });
export const useSession = () => useContext(SessionContext);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(null);
  const refresh = useCallback(() => { api.session().then(setSession).catch(() => setSession(null)); }, []);
  useEffect(() => { refresh(); const id = setInterval(refresh, 30000); return () => clearInterval(id); }, [refresh]);
  const login = useCallback(async (token: string) => {
    setToken(token.trim());
    try { await api.login(token.trim()); refresh(); return null; }
    catch (e) { setToken(null); refresh(); return e instanceof Error ? e.message : "Sign-in failed"; }
  }, [refresh]);
  const logout = useCallback(() => { setToken(null); refresh(); }, [refresh]);
  const value = useMemo<Ctx>(() => ({ session, isAdmin: session?.role === "admin", canSim: !!session?.sim_controls, login, logout }), [session, login, logout]);
  void getToken;
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
