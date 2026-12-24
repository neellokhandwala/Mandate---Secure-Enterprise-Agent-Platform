import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { currentUser, login as apiLogin, logout as apiLogout } from "./api";
import type { User } from "./types";

type AuthState = {
  user: User | null;
  loading: boolean;
  login: (u: string, p: string) => Promise<void>;
  logout: () => Promise<void>;
};

const AuthContext = createContext<AuthState | null>(null);

/** Session lives in an httpOnly cookie; the browser never sees the token. */
export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);

  const reset = useCallback(() => {
    queryClient.clear(); // never show one user's cached data to the next user
    setUser(null);
  }, [queryClient]);

  useEffect(() => {
    currentUser().then((u) => {
      setUser(u);
      setLoading(false);
    });
    window.addEventListener("mandate:session-ended", reset);
    return () => window.removeEventListener("mandate:session-ended", reset);
  }, [reset]);

  const value: AuthState = {
    user,
    loading,
    login: async (u, p) => {
      const next = await apiLogin(u, p);
      queryClient.clear();
      setUser(next);
    },
    logout: async () => {
      await apiLogout();
      reset();
    },
  };
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}
