import type { WorkItem } from "@/lib/api";
import { STATE } from "@/lib/labels";

export function StateBadge({ state }: { state: WorkItem["state"] }) {
  const s = STATE[state];
  return <span className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${s.tone}`}>{s.label}</span>;
}

export function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="rounded-xl border border-zinc-200 bg-white p-5">
      <h2 className="mb-3 text-sm font-semibold uppercase tracking-wide text-zinc-500">{title}</h2>
      {children}
    </section>
  );
}

export function Problem({ message }: { message: string | null }) {
  if (!message) return null;
  return <p className="rounded-lg bg-red-50 p-3 text-sm text-red-800">{message}</p>;
}
