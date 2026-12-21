"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { userManager } from "@/lib/auth";

/** Keycloak sends the browser back here with a code; PKCE turns it into tokens. */
export default function Callback() {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const done = useRef(false);
  useEffect(() => {
    if (done.current) return; // React runs effects twice in development
    done.current = true;
    userManager()
      .signinRedirectCallback()
      .then((user) => {
        const state = user.state as { returnTo?: string } | undefined;
        const back = state?.returnTo && state.returnTo !== "/callback" ? state.returnTo : "/";
        window.location.replace(back); // a full load, so the session is read again
      })
      .catch((e: unknown) => setError(String(e)));
  }, [router]);
  return <p className="p-8 text-zinc-600">{error ? `No se pudo entrar: ${error}` : "Entrando…"}</p>;
}
