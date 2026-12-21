"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { Problem, StateBadge } from "@/components/ui";
import { api, type WorkItem } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { money, TYPE, when } from "@/lib/labels";

/** Spec §7.1: the tenant's Work Items, newest first: state, type, created, cost. */
export default function WorkItems() {
  const { session } = useAuth();
  const [items, setItems] = useState<WorkItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!session) return;
    api.workItems(session.token).then(setItems).catch((e: Error) => setError(e.message));
  }, [session]);

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Mis pedidos</h1>
        <Link href="/intake" className="rounded-lg bg-zinc-900 px-4 py-2 text-sm text-white hover:bg-zinc-700">
          Nuevo pedido
        </Link>
      </div>
      <Problem message={error} />
      {items === null && !error && <p className="text-zinc-500">Cargando…</p>}
      {items?.length === 0 && <p className="text-zinc-500">Todavía no hay pedidos.</p>}
      {items && items.length > 0 && (
        <table className="w-full overflow-hidden rounded-xl border border-zinc-200 bg-white text-sm">
          <thead className="bg-zinc-100 text-left text-zinc-600">
            <tr>
              <th className="px-4 py-2">Pedido</th>
              <th className="px-4 py-2">Tipo</th>
              <th className="px-4 py-2">Estado</th>
              <th className="px-4 py-2">Creado</th>
              <th className="px-4 py-2 text-right">Costo</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr key={item.id} className="border-t border-zinc-100 hover:bg-zinc-50">
                <td className="px-4 py-2">
                  <Link href={`/workitems/${item.id}`} className="font-medium hover:underline">
                    {item.spec.title}
                  </Link>
                </td>
                <td className="px-4 py-2 text-zinc-600">{TYPE[item.spec.type]}</td>
                <td className="px-4 py-2">
                  <StateBadge state={item.state} />
                </td>
                <td className="px-4 py-2 text-zinc-600">{when(item.created_at)}</td>
                <td className="px-4 py-2 text-right text-zinc-600">{money(item.spent_usd)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
