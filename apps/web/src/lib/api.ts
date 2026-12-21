// The API, called from the browser with the user's token. Types come from packages/schemas
// (the source of truth); the intake's replies are typed here, as the API defines them.

import type {
  AgentRunSummary,
  AuditEvent,
  Spec,
  WorkItem,
  WorkItemNote,
} from "@sfai/schemas";

import { config } from "@/lib/config";

export type { AgentRunSummary, AuditEvent, Spec, WorkItem, WorkItemNote };

export interface ChatLine {
  role: "client" | "agent";
  text: string;
}

export interface IntakeSession {
  id: string;
  repo: string;
  state: "talking" | "proposed" | "confirmed";
  language: string;
  messages: ChatLine[];
  spec: Spec | null;
  workitem_id: string | null;
  trace_id: string;
}

export interface IntakeReply {
  reply: string;
  session: IntakeSession;
}

export interface VoiceCall {
  url: string;
  token: string;
  room: string;
  session: IntakeSession;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function call<T>(token: string, path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${config.apiUrl}${path}`, {
    ...init,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(init.body ? { "Content-Type": "application/json" } : {}),
    },
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      detail = (await response.json()).detail ?? detail;
    } catch {
      // not JSON: keep the status text
    }
    throw new ApiError(response.status, String(detail));
  }
  return (await response.json()) as T;
}

const post = (body?: unknown): RequestInit => ({
  method: "POST",
  body: body === undefined ? undefined : JSON.stringify(body),
});

export const api = {
  workItems: (t: string) => call<WorkItem[]>(t, "/workitems?limit=100"),
  workItem: (t: string, id: string) => call<WorkItem>(t, `/workitems/${id}`),
  audit: (t: string, id: string) => call<AuditEvent[]>(t, `/workitems/${id}/audit`),
  notes: (t: string, id: string) => call<WorkItemNote[]>(t, `/workitems/${id}/notes`),
  runs: (t: string, id: string) => call<AgentRunSummary[]>(t, `/workitems/${id}/runs`),
  confirm: (t: string, id: string) => call<WorkItem>(t, `/workitems/${id}/confirm`, post()),
  cancel: (t: string, id: string, reason: string) =>
    call<WorkItem>(t, `/workitems/${id}/cancel`, post({ reason })),
  approveScope: (t: string, id: string) =>
    call<WorkItem>(t, `/workitems/${id}/approve-scope`, post()),
  repositories: (t: string) => call<string[]>(t, "/repositories"),
  startIntake: (t: string, repo: string) =>
    call<IntakeReply>(t, "/intake/sessions", post({ repo, language: "es" })),
  intake: (t: string, id: string) => call<IntakeSession>(t, `/intake/sessions/${id}`),
  startCall: (t: string, repo: string) =>
    call<VoiceCall>(t, "/voice/sessions", post({ repo, language: "es" })),
  say: (t: string, id: string, text: string) =>
    call<IntakeReply>(t, `/intake/sessions/${id}/messages`, post({ text })),
};

export type LiveEvent =
  | { kind: "workitem"; item: WorkItem }
  | { kind: "audit"; event: AuditEvent };

/**
 * The Work Item's live updates (SSE). EventSource cannot send a token, so this reads the
 * stream with fetch. The API ends the stream every few minutes; this reconnects.
 */
export function watchWorkItem(
  token: string,
  id: string,
  onEvent: (event: LiveEvent) => void,
): () => void {
  const abort = new AbortController();
  const run = async () => {
    while (!abort.signal.aborted) {
      try {
        const response = await fetch(`${config.apiUrl}/workitems/${id}/events`, {
          headers: { Authorization: `Bearer ${token}` },
          signal: abort.signal,
        });
        if (!response.ok || !response.body) throw new ApiError(response.status, "events");
        const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
        let buffer = "";
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += value;
          const blocks = buffer.split("\n\n");
          buffer = blocks.pop() ?? "";
          for (const block of blocks) {
            const kind = /^event: (\w+)/m.exec(block)?.[1];
            const data = /^data: (.*)$/m.exec(block)?.[1];
            if (!kind || !data) continue;
            if (kind === "workitem") onEvent({ kind, item: JSON.parse(data) as WorkItem });
            if (kind === "audit") onEvent({ kind, event: JSON.parse(data) as AuditEvent });
          }
        }
      } catch (error) {
        if (abort.signal.aborted) return;
        if (error instanceof ApiError && (error.status === 401 || error.status === 404)) return;
      }
      await new Promise((resolve) => setTimeout(resolve, 2000));
    }
  };
  void run();
  return () => abort.abort();
}
