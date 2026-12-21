# 19. M4 plan, and how a conversation becomes a Spec

Date: 2026-12-21 · Status: accepted

## Context

**What M4 asks for** (spec §19): a portal with Keycloak, a dashboard with live updates, and a
Voice Agent that turns a client's call into a confirmed Spec. It is done when a recorded call
becomes a confirmed Spec, and then a PR.

**The problem.** A client says something like "I'd like to change how this screen looks",
and the rest of the factory needs a valid `Spec` (spec §8). The spec has the Voice Agent fill
every field itself, through `submit_spec_draft(spec)`.

**What the owner decided:**

- Keep it simple.
- The agent only asks until it understands, then writes the request in a few plain
  paragraphs.
- The Spec is built from those paragraphs.
- Validation is deterministic. Whether a Spec is what the client meant is subjective, and the
  client judges that.
- The whole intake uses one LLM, a LiteLLM tier.

## Decision

### The intake has two steps, one model

The intake is the new package `agents/intake` (`sfai-intake`). The model is the
`SFAI_INTAKE_TIER` tier, `medium` by default: Qwen4 on the owner's GPU, free, with only 3B
active parameters, so it answers fast. `small` is Gemini's free tier, whose quota is too
small for conversations.

1. **Conversation.**
   - The agent talks with the client, one question at a time, in the client's language.
   - When it understands the request, it writes it in one to three paragraphs.
   - Each turn it answers in JSON: `{reply, summary, confirmed, language}`.
2. **Spec writer.** One call with structured output turns the summary into the Spec's
   other fields: type, title, criteria, steps, out of scope, area.
   - `description` is the summary, word for word.
   - `language` comes from the conversation.
   - Criterion ids (`AC1`…) are assigned by the platform.

### Validation is deterministic only

- **The `Spec` schema** (it exists already):
  - A known type.
  - A title of 1 to 200 characters and a description that isn't empty.
  - At least one criterion, each with a `then`, and unique ids.
  - Reproduction steps for a bug.
- **A few extra checks:**
  - At most 8 criteria.
  - Each `then` at most 300 characters.
  - A title of at most 120 characters.
- **If it fails:**
  - The writer retries once, with the errors.
  - If it fails again, the conversation agent is told what is missing ("a bug needs the
    steps to see it", "how will the client know it is done") and asks the client.
  - Nothing checks quality with an LLM.

### The client confirms what will be judged

QA judges against the acceptance criteria, so the client must see them.

- When the Spec is valid, the platform reads it back. That reply is built from the Spec
  itself, not by the model, so what the client confirms is exactly what is stored:

  > "This is what I understood: <summary>. We will consider it done when: 1) … 2) …
  > Is that right?"

- A "yes" (`confirmed: true` on a proposed Spec) creates the Work Item and confirms it, and
  the M3 flow takes over.
- A correction sends the conversation on, and a new summary leads to a new Spec.
- This "yes" is the client's Spec confirmation (spec §13, gate 1). The portal shows the
  Spec too, but the client does not have to confirm it twice.

### The API keeps the conversation

- **Table `intake_sessions`:**
  - tenant, user, repository, state (`talking`, `proposed`, `confirmed`)
  - the messages, the summary, the proposed Spec
  - the Work Item, once confirmed
  - a trace id, which the Work Item reuses, so the conversation is in the Work Item's trace
- **Endpoints:**
  - `POST /intake/sessions` (a repository of the token's tenant)
  - `POST /intake/sessions/{id}/messages`
  - `GET /intake/sessions/{id}`
- **One brain for every channel.** The portal's chat and the voice agent are only channels:
  both send the client's words to the same endpoints.
- **Audit and traces:** `intake.started`, `intake.spec_proposed`, then the usual Work Item
  events. Every model call is a span.
- **Credentials:** the API calls LiteLLM with its master key for now. A key limited to the
  intake tier comes with agentgateway in M5.

### The parts of M4

1. **Intake in text:** the package, the API sessions, a terminal client (`sfai-intake chat`),
   and real conversations on Qwen4.
2. **Simulated-client eval.** An LLM plays a client with a hidden intent, one of the 24
   `whiteboard-v1` Specs. We compare the resulting Spec with the original: criteria covered,
   nothing invented, number of turns.
3. **Keycloak:** the API validates real tokens; tenants and roles. Dev tokens stay for tests.
4. **Portal** (Next.js): sign in, the Work Items list and detail, the intake chat, live
   updates over SSE.
5. **Voice:** LiveKit, with a worker that turns speech to text, sends it to the intake
   endpoints and speaks the reply. Speech-to-text and text-to-speech models are decided
   with the owner then.
6. **Demo:** a recorded call → a confirmed Spec → a PR.

**Not in M4:** questions from the Developer to the client (`needs_input`), and the
`customer-context` MCP server. Each can come later as its own part.

## Consequences

- The conversation agent never sees the Spec's schema, and the writer never talks to anyone.
  Each one is tested with a fake model, and the pair through the simulated-client eval.
- What a client confirms is a summary in their words plus criteria in plain words, never
  JSON.
- The writer can still misread a summary, but the client sees the criteria before saying yes.
- With one tier, the intake's quality is Qwen4's. Changing the model is one setting, and the
  eval shows the difference.
- **A known gap:** "this screen" is resolved only by asking. Grounding in the product's
  vocabulary (`customer-context`, `docs`) is future work.
