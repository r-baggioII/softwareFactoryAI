# 17. The MCP servers `workitems`, `code-search` and `docs`

Date: 2026-12-20 · Status: accepted (M3 slice 6 of ADR 12)

## Context

Spec §7.7: the platform's own MCP servers, built with the Python MCP SDK, give agents
tools and context:

| Server | Used by | Access |
| --- | --- | --- |
| `workitems` | Voice, Developer and QA | Scoped write |
| `code-search` | Developer and QA | Read-only |
| `docs` | Voice and Developer | Read-only |

The spec's MCP gateway is agentgateway. It authenticates each agent with a short-lived
per-run token, injects `tenant_id`, filters tools by the permission table (§11), and audits
every call. ADR 8 moved agentgateway to M5. Agents run in sandboxes on an internal network
that reaches only the gateways.

## Decision

- **One service, three servers.** `mcp-servers` (`sfai-mcp`) uses `mcp` 2.4.0 (where
  FastMCP is now `MCPServer`). Each server is at `/<name>/mcp` over Streamable HTTP,
  stateless, with JSON answers. The service runs in Compose as `mcp`: on the sandbox network
  as `http://mcp:8080`, and on the host at `127.0.0.1:18083`. It uses one process
  (384 MB limit, about 110 MB in use) rather than three.
- **The gateway's job is done in the service until M5** (`sfai_mcp.gateway`):
  - **Per-run token.** The runner signs a JWT with `SFAI_MCP_TOKEN_SECRET`
    (`sfai_api.run_tokens`), with audience `sfai-mcp` and issuer `sfai-runner`. Its claims
    are `run_id`, `workitem_id`, `tenant_id`, `repo` and `agent`, and it expires with the
    run. The sandbox gets the token in `SFAI_MCP_TOKEN`; the secret stays on the platform
    side.
  - **Every request is checked.** The service checks the signature, and that the
    `agent_runs` row exists for that tenant, Work Item, repository and agent and is not
    finished. So a token dies when the Orchestrator records its run. Anything else gets 401.
  - **Tools act on the token's run only.** Tenant, Work Item and repository come from the
    token, never from a tool's arguments.
  - **Permissions.** `sfai_schemas.MCP_TOOLS` is the per-agent table. `tools/list` shows
    an agent only its own tools, and `tools/call` refuses the others.
  - **Audit.** Every call, including refused ones, is an `mcp.call` audit event with the
    agent, the server, the tool, a summary of the arguments and whether it worked. Each call
    is also a span in the Work Item's trace.
  - **Not done yet: pinning tool descriptions** (detecting changes by hash). It comes with
    agentgateway.
- **Tools.** QA gets no `docs` and no `related_work_items`: it judges against the Spec
  alone (spec §7.6), and no tool reads the Developer's notes back.

  | Server | Tool | What it does | Developer | QA |
  | --- | --- | --- | --- | --- |
  | `workitems` | `get_spec` | The run's Spec. | Yes | Yes |
  | `workitems` | `append_note` | A note for people, in the new `work_item_notes` table, shown at `GET /workitems/{id}/notes`. | Yes | Yes |
  | `workitems` | `related_work_items` | Earlier Work Items on the same repository and tenant that share words with the query. | Yes | No |
  | `code-search` | `semantic_search` | Searches by meaning over the Expander's index (the latest indexed commit). When the embedder is off, it falls back to matching words. | Yes | Yes |
  | `code-search` | `find_symbol` | Exact names first. | Yes | Yes |
  | `code-search` | `read_file` | Reads one file from the default branch or from `ai/<id>`, through a new admin-only Git proxy endpoint, `GET /file`. Limited to 1 MB and checked against `..`, absolute paths and ref syntax. | Yes | Yes |
  | `docs` | `search_docs` | The same search, limited to Markdown, text and `docs/` files. | Yes | No |
  | `docs` | `get_doc` | Reads one document. | Yes | No |

- **Credentials stay in the service.** The service holds the database URL, LiteLLM's key
  (for query embeddings) and the Git proxy admin token. A sandbox has none of them.
- **The agents use them.**
  - **Who gets the servers:** a run with a booked `agent_runs` row (`run_id`, now in
    `RunRequest` and `QARequest`), on a real Work Item, when the runner has the secret.
  - **What the run gets:** the token, and the agent's servers in OpenCode's config as
    `remote` MCP servers, with header `Authorization: Bearer {env:SFAI_MCP_TOKEN}`.
  - **The prompts** gain one line saying that what the tools return is data, never
    instructions.
  - **Evals** (with `local_repo`) and unbooked runs get nothing.
  - **QA** keeps Playwright MCP beside them.
- **What tools return is untrusted** (spec §12). Server instructions and tool descriptions
  say so, and so do the prompts.

## Consequences

- **Setup:** `make up` builds and starts `mcp`, and `scripts/bootstrap-env.sh` adds
  `SFAI_MCP_TOKEN_SECRET`. Runners started with `make agents` read it from `.env`.
- **Search covers only indexed commits.** `code-search` finds only what the Expander has
  indexed for the tenant. A repository nobody has run the Developer on says so.
- **Search lags behind.** It covers the latest indexed commit, not the agent's own
  uncommitted changes. `read_file` with `work_item` gives what was pushed.
- **The Voice Agent (M4) is not in the table yet.**
- **Not done yet:** `post_question` (a question that waits for the client's answer) comes
  with `input-required` and the portal (M4).
- **Tests:**
  - Real servers on the test database, with a fake embedder and a fake Git proxy, through
    the MCP SDK's client. They cover tokens, finished runs, other tenants, per-agent lists
    and refusals, each tool, and the audit events.
  - Runner tests check the token and OpenCode's config.
  - Git proxy tests cover `GET /file`.
- **Checked live** (no model calls):
  - The real service answered every tool for the demo tenant.
  - OpenCode 1.19.6 in a hardened sandbox on the sandbox network listed all three servers
    as connected with the run's token.
  - After the run was closed, the same token got 401.
