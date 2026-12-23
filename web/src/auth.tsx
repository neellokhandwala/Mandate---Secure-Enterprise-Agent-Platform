import { useQueryClient } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { clearSession, getStoredUser, login as apiLogin } from "./api";
import type { User } from "./types";

type AuthState = { user: User | null; login: (u: string, p: string) => Promise<void>; logout: () => void };

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [user, setUser] = useState<User | null>(getStoredUser());
  useEffect(() => {
    const onLogout = () => {
      queryClient.clear();
      setUser(null);
    };
    window.addEventListener("mandate:logout", onLogout);
    return () => window.removeEventListener("mandate:logout", onLogout);
  }, [queryClient]);
  const value: AuthState = {
    user,
    login: async (u, p) => {
      const next = await apiLogin(u, p);
      queryClient.clear(); // never show one user's cached data to the next user
      setUser(next);
    },
    logout: () => {
      clearSession();
      queryClient.clear();
      setUser(null);
    },
  };
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}
