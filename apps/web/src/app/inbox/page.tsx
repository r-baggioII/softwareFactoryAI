"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { Problem, StateBadge } from "@/components/ui";
import { api, type WorkItem } from "@/lib/api";
import { isFactoryDev, useAuth } from "@/lib/auth";
import { when } from "@/lib/labels";

// Spec §7.1, factory inbox: what waits on a factory developer.
const WAITING: Partial<Record<WorkItem["state"], string>> = {
  awaiting_scope_approval: "Aprobar el alcance de una función grande",
  escalated: "Los agentes no pudieron terminar: hay que tomarlo",
  failed: "Falló: revisar la traza",
  pr_ready: "Revisar el pull request y decidir",
};

export default function Inbox() {
  const { session } = useAuth();
  const [items, setItems] = useState<WorkItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const factory = isFactoryDev(session);
  useEffect(() => {
    if (!session || !factory) return;
    api.workItems(session.token)
      .then((all) => setItems(all.filter((i) => i.state in WAITING)))
      .catch((e: Error) => setError(e.message));
  }, [session, factory]);

  if (!factory) return <Problem message="Esta bandeja es para el equipo de la fábrica." />;
  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-semibold">Bandeja</h1>
      <Problem message={error} />
      {items?.length === 0 && <p className="text-zinc-500">No hay nada esperando.</p>}
      <ul className="space-y-2">
        {items?.map((item) => (
          <li key={item.id} className="rounded-xl border border-zinc-200 bg-white p-4">
            <div className="flex flex-wrap items-center gap-3">
              <Link href={`/workitems/${item.id}`} className="font-medium hover:underline">
                {item.spec.title}
              </Link>
              <StateBadge state={item.state} />
              <span className="ml-auto text-sm text-zinc-500">{when(item.updated_at)}</span>
            </div>
            <p className="mt-1 text-sm text-zinc-600">{WAITING[item.state]}</p>
          </li>
        ))}
      </ul>
    </div>
  );
}
