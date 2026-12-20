# MCP servers

The platform's own MCP servers (spec §7.7, ADR 17), in one service: `workitems`,
`code-search` and `docs`, each at `/<name>/mcp` (Streamable HTTP). Agents reach them from
their sandboxes at `http://mcp:8080`; on the host they are at `http://127.0.0.1:18083`.

| Server | Tools | Developer | QA |
| --- | --- | --- | --- |
| `workitems` | `get_spec`, `append_note`, `related_work_items` | all | `get_spec`, `append_note` |
| `code-search` | `semantic_search`, `find_symbol`, `read_file` | all | all |
| `docs` | `search_docs`, `get_doc` | all | none |

Every request needs a run's token (`SFAI_MCP_TOKEN` in the sandbox), signed by the runner
with `SFAI_MCP_TOKEN_SECRET`; it stops working when the run is recorded finished. The
service takes tenant, Work Item and repository from the token, shows each agent only its
tools, and records every call in the audit log (`mcp.call`). The table is
`sfai_schemas.MCP_TOOLS`.

| Module | Role |
| --- | --- |
| `gateway.py` | Token, run check, per-agent tools, audit and spans (agentgateway's job until M5) |
| `servers.py` | The three servers and their tools |
| `search.py` | Search over the Expander's index: by meaning, or by words when the embedder is off |
| `app.py`, `main.py` | One Starlette app with the three servers; `sfai-mcp` |

```bash
make up                                  # builds and starts `mcp`
curl http://127.0.0.1:18083/healthz
```

Tests run the servers on the test database with a fake embedder and Git proxy: `make test`.
