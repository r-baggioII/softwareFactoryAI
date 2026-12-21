"use client";

import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { Card, Problem, StateBadge } from "@/components/ui";
import {
  api,
  type AgentRunSummary,
  type AuditEvent,
  watchWorkItem,
  type WorkItem,
  type WorkItemNote,
} from "@/lib/api";
import { isFactoryDev, useAuth } from "@/lib/auth";
import { config } from "@/lib/config";
import { describe, money, TERMINAL, TYPE, when } from "@/lib/labels";

/**
 * Spec §7.1: a Work Item's state and timeline, its Spec, the PR and the preview, QA's
 * evidence, the agents' notes and the cost; the trace for the factory's people. It follows
 * the Work Item live (SSE).
 */
export default function WorkItemPage() {
  const { id } = useParams<{ id: string }>();
  const { session } = useAuth();
  const [item, setItem] = useState<WorkItem | null>(null);
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [runs, setRuns] = useState<AgentRunSummary[]>([]);
  const [notes, setNotes] = useState<WorkItemNote[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const token = session?.token;

  const reloadDetails = useCallback(() => {
    if (!token) return;
    api.runs(token, id).then(setRuns).catch(() => undefined);
    api.notes(token, id).then(setNotes).catch(() => undefined);
  }, [token, id]);

  useEffect(() => {
    if (!token) return;
    api.workItem(token, id).then(setItem).catch((e: Error) => setError(e.message));
    reloadDetails();
    // The stream starts with the Work Item and every audit event so far, then sends changes.
    return watchWorkItem(token, id, (event) => {
      if (event.kind === "workitem") setItem(event.item);
      else {
        setEvents((all) => (all.some((e) => e.id === event.event.id) ? all : [...all, event.event]));
        reloadDetails();
      }
    });
  }, [token, id, reloadDetails]);

  const act = async (action: () => Promise<WorkItem>) => {
    setBusy(true);
    setError(null);
    try {
      setItem(await action());
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (error && !item) return <Problem message={error} />;
  if (!item || !token) return <p className="text-zinc-500">Cargando…</p>;
  const spec = item.spec;
  const factory = isFactoryDev(session);
  const timeline = events
    .map((e) => ({ e, text: describe(e) }))
    .filter((x): x is { e: AuditEvent; text: string } => x.text !== null);

  return (
    <div className="space-y-5">
      <div>
        <p className="text-sm text-zinc-500">
          {TYPE[spec.type]} · {item.repo}
        </p>
        <div className="mt-1 flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold">{spec.title}</h1>
          <StateBadge state={item.state} />
        </div>
        <p className="mt-1 text-sm text-zinc-600">
          Costo: {money(item.spent_usd)} de {money(item.budget_usd)} · Versiones: {item.iterations ?? 0}
        </p>
      </div>

      <div className="flex flex-wrap gap-2">
        {item.state === "draft" && (
          <button disabled={busy} onClick={() => act(() => api.confirm(token, id))}
            className="rounded-lg bg-zinc-900 px-4 py-2 text-sm text-white disabled:opacity-50">
            Confirmar y enviar
          </button>
        )}
        {factory && item.state === "awaiting_scope_approval" && (
          <button disabled={busy} onClick={() => act(() => api.approveScope(token, id))}
            className="rounded-lg bg-emerald-700 px-4 py-2 text-sm text-white disabled:opacity-50">
            Aprobar alcance
          </button>
        )}
        {!TERMINAL.includes(item.state) && (
          <button disabled={busy}
            onClick={() => window.confirm("¿Cancelar este pedido?") && act(() => api.cancel(token, id, "pedido desde el portal"))}
            className="rounded-lg border border-zinc-300 px-4 py-2 text-sm disabled:opacity-50">
            Cancelar
          </button>
        )}
        {item.pr_url && (
          <a href={item.pr_url} target="_blank" rel="noreferrer" className="rounded-lg border border-zinc-300 px-4 py-2 text-sm">
            Ver el pull request
          </a>
        )}
        {item.preview_url && (
          <a href={item.preview_url} target="_blank" rel="noreferrer" className="rounded-lg border border-zinc-300 px-4 py-2 text-sm">
            Abrir la vista previa
          </a>
        )}
        {factory && (
          <a href={`${config.langfuseUrl}/project/sfai/traces/${item.trace_id}`} target="_blank" rel="noreferrer"
            className="rounded-lg border border-zinc-300 px-4 py-2 text-sm">
            Traza
          </a>
        )}
      </div>
      <Problem message={error} />

      <div className="grid gap-5 md:grid-cols-3">
        <div className="space-y-5 md:col-span-2">
          <Card title="El pedido">
            <p className="whitespace-pre-line text-zinc-800">{spec.description}</p>
            <h3 className="mt-4 font-medium">Va a estar terminado cuando</h3>
            <ul className="mt-1 list-disc space-y-1 pl-5 text-zinc-800">
              {spec.acceptance_criteria.map((c) => (
                <li key={c.id}>
                  {[c.given, c.when].filter(Boolean).join(", ")}
                  {c.given || c.when ? ": " : ""}
                  {c.then}
                </li>
              ))}
            </ul>
            {(spec.reproduction_steps?.length ?? 0) > 0 && (
              <>
                <h3 className="mt-4 font-medium">Cómo se ve el problema</h3>
                <ol className="mt-1 list-decimal space-y-1 pl-5">
                  {spec.reproduction_steps?.map((s) => <li key={s}>{s}</li>)}
                </ol>
              </>
            )}
            {(spec.out_of_scope?.length ?? 0) > 0 && (
              <>
                <h3 className="mt-4 font-medium">Fuera de alcance</h3>
                <ul className="mt-1 list-disc pl-5">{spec.out_of_scope?.map((s) => <li key={s}>{s}</li>)}</ul>
              </>
            )}
          </Card>

          <Card title="Lo que hicieron los agentes">
            {runs.length === 0 && <p className="text-zinc-500">Todavía nada.</p>}
            <ul className="space-y-4">
              {runs.map((r) => (
                <li key={r.id}>
                  <p className="font-medium">
                    {r.agent === "developer" ? "Desarrollador" : "QA"} · versión {r.iteration}
                    {r.verdict && (
                      <span className={r.verdict === "pass" ? "ml-2 text-emerald-700" : "ml-2 text-red-700"}>
                        {r.verdict === "pass" ? "aprobó" : "encontró problemas"}
                      </span>
                    )}
                    {!r.finished_at && <span className="ml-2 text-zinc-500">trabajando…</span>}
                  </p>
                  {r.tests && (
                    <p className="text-sm text-zinc-600">
                      Pruebas: {r.tests.passed} bien, {r.tests.failed} mal
                    </p>
                  )}
                  {r.summary && <p className="mt-1 whitespace-pre-line text-sm text-zinc-700">{r.summary}</p>}
                  {(r.criteria ?? []).length > 0 && (
                    <ul className="mt-2 space-y-1 text-sm">
                      {(r.criteria ?? []).map((c) => (
                        <li key={c.id}>
                          <span className={c.status === "pass" ? "text-emerald-700" : "text-red-700"}>
                            {c.status === "pass" ? "✓" : "✗"} {c.id}
                          </span>{" "}
                          <span className="text-zinc-600">{c.evidence}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                </li>
              ))}
            </ul>
          </Card>

          {notes.length > 0 && (
            <Card title="Notas de los agentes">
              <ul className="space-y-2 text-sm">
                {notes.map((n) => (
                  <li key={n.id}>
                    <span className="text-zinc-500">{when(n.created_at)}</span> {n.text}
                  </li>
                ))}
              </ul>
            </Card>
          )}
        </div>

        <Card title="Historial">
          <ol className="space-y-2 text-sm">
            {timeline.map(({ e, text }) => (
              <li key={e.id}>
                <span className="block text-zinc-500">{when(e.created_at)}</span>
                {text}
              </li>
            ))}
          </ol>
        </Card>
      </div>
    </div>
  );
}
