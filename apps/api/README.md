# API

FastAPI service that stores Work Items in Postgres.

| Endpoint | Who | What |
| --- | --- | --- |
| `POST /workitems` | client roles | Creates a Work Item in `draft` from a Spec |
| `GET /workitems` | any role | Lists the tenant's Work Items, newest first |
| `GET /workitems/{id}` | any role | Reads one |
| `GET /healthz` | anyone | Liveness |

The rest of the endpoints in the spec (§7.2) come with the Orchestrator (M3) and the portal (M4).

## Run it

In the repository root, with the stack up: `make api`. Then:

```bash
curl -H "Authorization: Bearer $(make -s token)" http://127.0.0.1:18000/workitems
```

## Tenants

The tenant comes only from the verified token, and every query filters by it. Another tenant's
Work Item answers 404, the same as one that does not exist. The database also refuses a Work
Item on a repository that does not belong to its tenant. Until Keycloak arrives in M4, tokens
come from `make token`; see [ADR 2](../../docs/adr/0002-dev-tokens-until-keycloak.md).

## Database changes

Edit the models in `src/sfai_api/db.py`, then, in the repository root:

```bash
set -a; . ./.env; set +a
.tools/bin/uv run alembic -c apps/api/alembic.ini revision --autogenerate -m "what changed"
```

Review the generated file. A test fails if models and migrations differ. Tests use their own
database, `sfai_test`, and recreate it on every run.

## Settings

Environment variables starting with `SFAI_`, listed in `src/sfai_api/settings.py`. Without the
Langfuse ones the API works but does not export traces, and logs a warning.
