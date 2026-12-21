"use client";

// Sign-in with Keycloak (ADR 20, 21): authorization code with PKCE, no client secret. The
// session lives in sessionStorage, so it ends with the tab; Keycloak's refresh token keeps
// the access token fresh while the tab is open.

import { User, UserManager, WebStorageStateStore } from "oidc-client-ts";
import { createContext, useContext, useEffect, useMemo, useState } from "react";

import { config } from "@/lib/config";

export type Role = "client_requester" | "client_admin" | "factory_dev";

export interface Session {
  token: string;
  name: string;
  roles: Role[];
  tenantId: string;
}

interface AuthState {
  session: Session | null;
  ready: boolean;
  login: (returnTo?: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

let manager: UserManager | null = null;

export function userManager(): UserManager {
  if (manager === null) {
    manager = new UserManager({
      authority: config.keycloakIssuer,
      client_id: config.keycloakClientId,
      redirect_uri: `${window.location.origin}/callback`,
      post_logout_redirect_uri: window.location.origin,
      response_type: "code",
      scope: "openid profile email",
      automaticSilentRenew: true,
      userStore: new WebStorageStateStore({ store: window.sessionStorage }),
    });
  }
  return manager;
}

function toSession(user: User | null): Session | null {
  if (user === null || user.expired) return null;
  const claims = user.profile as Record<string, unknown>;
  // The roles and the tenant are in the access token; the ID token carries them too.
  return {
    token: user.access_token,
    name: String(claims.given_name ?? claims.preferred_username ?? "usuario"),
    roles: Array.isArray(claims.roles) ? (claims.roles as Role[]) : [],
    tenantId: String(claims.tenant_id ?? ""),
  };
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [session, setSession] = useState<Session | null>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    const um = userManager();
    const update = (user: User | null) => setSession(toSession(user));
    um.getUser().then((user) => {
      update(user);
      setReady(true);
    });
    um.events.addUserLoaded(update);
    um.events.addUserUnloaded(() => setSession(null));
    um.events.addAccessTokenExpired(() => setSession(null));
    return () => {
      um.events.removeUserLoaded(update);
    };
  }, []);

  const value = useMemo<AuthState>(
    () => ({
      session,
      ready,
      login: (returnTo = window.location.pathname) =>
        userManager().signinRedirect({ state: { returnTo } }),
      logout: () => userManager().signoutRedirect(),
    }),
    [session, ready],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const auth = useContext(AuthContext);
  if (auth === null) throw new Error("useAuth outside AuthProvider");
  return auth;
}

export function isFactoryDev(session: Session | null): boolean {
  return session?.roles.includes("factory_dev") ?? false;
}
