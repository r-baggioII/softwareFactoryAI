// What the client reads: states, types and audit actions in plain Spanish.

import type { AuditEvent, WorkItem } from "@/lib/api";

export const STATE: Record<WorkItem["state"], { label: string; tone: string }> = {
  draft: { label: "Borrador", tone: "bg-zinc-100 text-zinc-700" },
  spec_confirmed: { label: "Confirmado", tone: "bg-sky-100 text-sky-800" },
  awaiting_scope_approval: { label: "Esperando aprobación", tone: "bg-amber-100 text-amber-800" },
  developing: { label: "En desarrollo", tone: "bg-indigo-100 text-indigo-800" },
  needs_input: { label: "Necesita tu respuesta", tone: "bg-amber-100 text-amber-800" },
  qa: { label: "En pruebas", tone: "bg-violet-100 text-violet-800" },
  pr_ready: { label: "Listo para revisión", tone: "bg-emerald-100 text-emerald-800" },
  changes_requested: { label: "Con cambios pedidos", tone: "bg-amber-100 text-amber-800" },
  merged: { label: "Integrado", tone: "bg-emerald-100 text-emerald-800" },
  accepted: { label: "Aceptado", tone: "bg-emerald-100 text-emerald-800" },
  done: { label: "Terminado", tone: "bg-emerald-200 text-emerald-900" },
  escalated: { label: "Lo revisa una persona", tone: "bg-orange-100 text-orange-800" },
  cancelled: { label: "Cancelado", tone: "bg-zinc-200 text-zinc-600" },
  failed: { label: "Falló", tone: "bg-red-100 text-red-800" },
};

export const TERMINAL: WorkItem["state"][] = ["done", "cancelled"];

export const TYPE: Record<WorkItem["spec"]["type"], string> = {
  bug: "Problema",
  change: "Cambio",
  feature: "Nueva función",
};

const ACTIONS: Record<string, string> = {
  "workitem.created": "Pedido creado",
  "workitem.triaged": "Clasificado",
  "developer.run_finished": "El desarrollador terminó una versión",
  "pr.opened": "Se abrió el pull request",
  "preview.deployed": "Vista previa lista",
  "preview.removed": "Vista previa retirada",
  "qa.run_finished": "QA terminó de probar",
  "pr.marked_ready": "Listo para revisión humana",
  "scope.approved": "Alcance aprobado",
  "workitem.cancel_requested": "Se pidió cancelar",
  "demo.fault_injected": "Demo: se inyectó un error a propósito",
};

/** One line for the timeline; null for events the client does not need to see. */
export function describe(event: AuditEvent): string | null {
  const payload = event.payload as Record<string, unknown>;
  if (event.action === "workitem.state_changed") {
    const to = payload.to as WorkItem["state"] | undefined;
    return to ? `Pasó a: ${STATE[to]?.label ?? to}` : null;
  }
  if (event.action === "qa.run_finished") {
    const verdict = payload.verdict;
    return verdict === "pass" ? "QA aprobó" : verdict === "fail" ? "QA encontró problemas" : ACTIONS[event.action];
  }
  if (event.action === "mcp.call" || event.action.startsWith("intake.")) return null;
  return ACTIONS[event.action] ?? event.action;
}

export function money(value: string | number | undefined | null): string {
  const n = Number(value ?? 0);
  return `US$ ${n.toFixed(n < 1 ? 4 : 2)}`;
}

export function when(iso: string): string {
  return new Date(iso).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" });
}
