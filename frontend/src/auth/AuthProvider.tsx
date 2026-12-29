import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, type PropsWithChildren, useContext, useEffect } from "react";

import { api, ApiError } from "@/api/client";
import type { components } from "@/api/generated";
import type { AuthenticatedUser } from "@/api/types";
import { advanceSessionScope } from "@/auth/sessionScope";

export const authQueryKey = ["auth", "me"] as const;
export const accountChangeKey = "autolava:account-change";

function announceAccount(id: number | null) {
  // Only a cross-tab notification. This value never grants access to a session.
  try {
    localStorage.setItem(accountChangeKey, id === null ? "logout" : String(id));
  } catch {
    // Cookie and response-owner checks still work with storage disabled.
  }
}

type LoginInput = components["schemas"]["LoginBody"];

interface AuthContextValue {
  user: AuthenticatedUser | null;
  isLoading: boolean;
  error: Error | null;
  login(input: LoginInput): Promise<AuthenticatedUser>;
  logout(): Promise<void>;
  isLoggingIn: boolean;
  isLoggingOut: boolean;
  logoutError: Error | null;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: PropsWithChildren) {
  const queryClient = useQueryClient();
  const userQuery = (query: { queryKey: readonly unknown[] }) => query.queryKey[0] !== "auth";
  async function removeUserQueries() {
    await queryClient.cancelQueries({ predicate: userQuery });
    queryClient.removeQueries({ predicate: userQuery });
  }
  const me = useQuery({
    queryKey: authQueryKey,
    queryFn: async () => {
      try {
        const current = queryClient.getQueryData<AuthenticatedUser | null>(authQueryKey);
        const fresh = await api<AuthenticatedUser>("/auth/me");
        if (current && current.id !== fresh.id) {
          window.dispatchEvent(new Event("autolava:session-revoked"));
          return null;
        }
        return fresh;
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return null;
        throw error;
      }
    },
    retry: false,
  });
  const loginMutation = useMutation({
    onMutate: async () => {
      advanceSessionScope();
      await Promise.all([
        queryClient.cancelQueries({ queryKey: authQueryKey, exact: true }),
        queryClient.cancelQueries({ predicate: userQuery }),
      ]);
    },
    mutationFn: (input: LoginInput) =>
      api<AuthenticatedUser>("/auth/login", { method: "POST", body: JSON.stringify(input) }),
    onSuccess: async (user) => {
      announceAccount(user.id);
      await removeUserQueries();
      queryClient.setQueryData(authQueryKey, user);
    },
  });
  const logoutMutation = useMutation({
    onMutate: async () => {
      advanceSessionScope();
      await queryClient.cancelQueries({ predicate: userQuery });
    },
    mutationFn: () => api<void>("/auth/logout", { method: "POST" }),
    onSuccess: async () => {
      announceAccount(null);
      await removeUserQueries();
      queryClient.setQueryData(authQueryKey, null);
    },
  });

  useEffect(() => {
    const revoked = () => {
      advanceSessionScope();
      void queryClient.cancelQueries({ queryKey: authQueryKey, exact: true });
      queryClient.setQueryData(authQueryKey, null);
      void queryClient.cancelQueries({ predicate: userQuery }).then(() => {
        queryClient.removeQueries({ predicate: userQuery });
      });
    };
    const elsewhere = (event: StorageEvent) => {
      if (event.key !== accountChangeKey || !event.newValue) return;
      const current = queryClient.getQueryData<AuthenticatedUser | null>(authQueryKey);
      if (current && event.newValue !== String(current.id)) revoked();
    };
    window.addEventListener("autolava:session-revoked", revoked);
    window.addEventListener("storage", elsewhere);
    return () => {
      window.removeEventListener("autolava:session-revoked", revoked);
      window.removeEventListener("storage", elsewhere);
    };
  }, [queryClient]);

  return (
    <AuthContext.Provider
      value={{
        user: me.data ?? null,
        isLoading: me.isLoading,
        error: me.error,
        login: loginMutation.mutateAsync,
        logout: logoutMutation.mutateAsync,
        isLoggingIn: loginMutation.isPending,
        isLoggingOut: logoutMutation.isPending,
        logoutError: logoutMutation.error,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used within AuthProvider");
  return value;
}
