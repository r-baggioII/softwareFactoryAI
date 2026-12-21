"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { isFactoryDev, useAuth } from "@/lib/auth";

/** Header and sign-in gate: every page but the callback needs a session. */
export function Shell({ children }: { children: React.ReactNode }) {
  const { session, ready, login, logout } = useAuth();
  const path = usePathname();
  if (path === "/callback") return <>{children}</>;
  if (!ready) return <p className="p-8 text-zinc-500">Cargando…</p>;
  if (session === null) {
    return (
      <main className="mx-auto mt-24 max-w-md rounded-xl border border-zinc-200 p-8 text-center">
        <h1 className="text-2xl font-semibold">Software Factory AI</h1>
        <p className="mt-2 text-zinc-600">Pedí cambios en tu aplicación y seguilos acá.</p>
        <button
          onClick={() => login(path)}
          className="mt-6 rounded-lg bg-zinc-900 px-5 py-2 text-white hover:bg-zinc-700"
        >
          Entrar
        </button>
      </main>
    );
  }
  const links = [
    { href: "/workitems", label: "Mis pedidos" },
    { href: "/intake", label: "Nuevo pedido" },
    { href: "/call", label: "Hablar" },
    ...(isFactoryDev(session) ? [{ href: "/inbox", label: "Bandeja" }] : []),
  ];
  return (
    <>
      <header className="border-b border-zinc-200 bg-white">
        <nav className="mx-auto flex max-w-5xl items-center gap-6 px-6 py-3">
          <Link href="/workitems" className="font-semibold">
            Software Factory AI
          </Link>
          {links.map((l) => (
            <Link
              key={l.href}
              href={l.href}
              className={path.startsWith(l.href) ? "text-zinc-900 underline" : "text-zinc-600"}
            >
              {l.label}
            </Link>
          ))}
          <span className="ml-auto text-sm text-zinc-600">{session.name}</span>
          <button onClick={() => logout()} className="text-sm text-zinc-600 hover:underline">
            Salir
          </button>
        </nav>
      </header>
      <main className="mx-auto w-full max-w-5xl px-6 py-8">{children}</main>
    </>
  );
}
