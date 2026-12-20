# 16. The Developer and QA Agents as A2A servers

Date: 2026-12-20 · Status: accepted (M3 slice 5 of ADR 12)

## Context

Spec §7.4 and §10: the Orchestrator is the only A2A client, and the Developer and QA
Agents are A2A servers. Each publishes an Agent Card with its name, skills, input and output
schemas, and auth. Until now (ADR 13, ADR 15) the worker ran both agents in process. The
spec puts agentgateway in front of A2A traffic. ADR 8 moved agentgateway to M5, with
Kubernetes.

## Decision

- **SDK**: `a2a-sdk` 1.4.1, the official Python SDK, which implements A2A 1.0. Transport
  is JSON-RPC over HTTP, through the SDK's Starlette routes. `packages/a2a` (`sfai-a2a`)
  wraps it for both sides:
  - `Skill`, `agent_card`, `build_app` and `serve` for a server.
  - `RemoteSkill` for the client.
- **One skill per agent**:
  - Developer: `develop` (input `RunRequest`, output `DeveloperResult`).
  - QA: `judge` (input `QARequest`, output `QAResult`).

  These are the same types the in-process code used. They cover spec §10's task input and
  output artifacts.
- **Servers**: `sfai-developer-agent` and `sfai-qa-agent` (`make agents`), on
  `127.0.0.1:18110` and `:18111`.
- **The Agent Card**: served without auth at `/.well-known/agent-card.json`. It declares:
  - One skill.
  - The JSONRPC interface.
  - A `Bearer` security scheme.
  - An extension, `urn:sfai:a2a:schemas:v1`, whose params hold the JSON Schemas of the
    input and output and their SHA-256.

  Before every call the client reads the card. It refuses an agent that lacks the skill or
  whose schema hashes differ from its own, so a server and a worker running different
  versions fail loudly instead of misreading each other.
- **JSON as text**: the input is the message's only `application/json` text part, and the
  output is the task's `result` artifact, in the same form. A2A data parts are protobuf
  `Struct`s, and protobuf stores every number as a double, which would corrupt large
  integers. Text keeps the JSON exact, and pydantic validates it on both sides.
- **Long tasks, polling**:
  - The server answers at once with a task.
  - It runs the blocking job in a thread, one at a time per server.
  - It moves the task to `completed`, `failed` (the job raised) or `rejected` (the input
    is invalid, or fails the skill's check).
  - The client polls `GetTask` every 5 s (`SFAI_A2A_POLL_S`). It does not stream: a run
    lasts up to 75 minutes, and each poll is also the activity's Temporal heartbeat.
- **The Orchestrator keeps the bookkeeping**. `run_developer` and `run_qa` still do this,
  as before:
  1. Book the run (`service.prepare`).
  2. Wait for the sandbox slot.
  3. Call the agent. This step is now over A2A.
  4. Record the result (`service.finish`).

  The agents never change the Work Item.
- **A remote failure is an `error` result**: the agent is down, its task failed, it
  rejected the input, or its card does not match. So the booked run is still closed and
  audited:
  - A Developer error goes to `failed`.
  - A QA error has no verdict, so it goes to `escalated`.
- **Heartbeats**: the two agent activities heartbeat on every poll, and also while they
  wait for the sandbox slot. Their heartbeat timeout is 2 minutes, so a dead worker shows up
  in minutes, not after the 75-minute run timeout. They are still never retried.
- **Auth until agentgateway (M5)**:
  - One bearer token, `SFAI_A2A_TOKEN` (from `scripts/bootstrap-env.sh`), on every call
    except a GET of the card.
  - Servers refuse to start without it.
  - Both servers listen on loopback.
  - `tenant_id` travels in the request, set by the Orchestrator from the Work Item.
- **Input checks**: both skills reject `local_repo`. It is a path on the agent's machine,
  meant only for evals that run in process.
- **Trace context**: the client puts W3C `traceparent` in the message metadata, and the
  server's `a2a.<skill>` span continues it. The SDK's own legacy tracing is turned off
  (`OTEL_INSTRUMENTATION_A2A_SDK_ENABLED=false`).
- **Unchanged**:
  - `sfai-dev-run` (manual runs), the Developer and QA evals, and `make demo-m1` still run
    the agents in process.
  - The one sandbox slot stays in the worker, so the Developer and QA never run at once.

## Consequences

- Running the factory takes four processes: `make up`, `make api`, `make agents` and
  `make orchestrator`.
- **Tasks live in memory.** When an agent server restarts, its tasks are lost: the
  orchestrator's next poll fails, and the run ends as an `error`. Any cost the lost run
  spent is not in the result, but LiteLLM still logs it on the run's key.
- **Not yet supported:**
  - Cancelling a task: the server answers that the task is not cancelable, as a sandbox
    run still has no cancellation hook (ADR 13).
  - `input-required`: the Developer asking the client a question (spec §5 step 9). The
    client treats it as an error until the portal (M4) can carry the answer.
- **Tests**:
  - `packages/a2a` runs a real server with a fake skill. It checks the card, auth, typed
    results, large numbers, trace context, failures, rejections and schema mismatches.
  - The orchestrator's tests run the real skills and cards with fake runs.
