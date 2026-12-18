# Software Factory AI

Clients of a software factory ask for changes to their software by voice, and get back a
reviewed pull request.

[PROJECT_SPEC.md](PROJECT_SPEC.md) describes the whole system. This repository is at
**milestone M2, Developer pipeline and evals**: the data contracts, an API that stores Work Items,
tracing, the model gateway, an eval dataset, and a Developer Agent that finds the relevant code,
classifies the request, implements it in an isolated container, retries on a stronger model when
the tests fail, and opens a draft pull request through the Git proxy. There is no QA Agent or
Orchestrator yet.

## Start

You need Docker with Compose, Python 3.12, Node 22, `jq`, `make`, about 12 GB of free disk and
3 GB of free memory.

1. Put a [Google AI Studio](https://aistudio.google.com/) key in `.env`:

   ```
   GEMINI_API_KEY=...
   ```

   For the Developer Agent, also add a fine-grained GitHub token limited to the target repo,
   with Contents and Pull requests set to read and write (`SFAI_GITHUB_TOKEN=...`), and
   optionally a [Groq](https://console.groq.com/keys) key (`GROQ_API_KEY=...`).

2. Install, start the services and run the API:

   ```bash
   make bootstrap   # dependencies, local secrets in .env, git hooks
   make up          # Postgres, Redis, Langfuse, LiteLLM
   make api         # migrates, adds a demo tenant, serves the API
   ```

3. In another terminal, create a Work Item and follow it to its trace:

   ```bash
   make demo
   ```

The last line is a link to the trace. Sign in to Langfuse as `dev@sfai.test` with the
`LANGFUSE_USER_PASSWORD` from `.env`.

| Service | Address |
| --- | --- |
| API and its docs | http://127.0.0.1:18000/docs |
| Langfuse | http://localhost:13000 |
| LiteLLM | http://127.0.0.1:14000 |
| Postgres | `127.0.0.1:15432` |

Everything listens on this machine only. `make down` stops it and keeps the data.

## Commands

`make` lists them all. The usual ones:

| Command | What it does |
| --- | --- |
| `make check` | Lint, type check and tests. The tests need `make up`. |
| `make schemas` | Regenerates the TypeScript types after a change in `packages/schemas`. |
| `make sandbox-image` | Builds the target app's sandbox image. |
| `make demo-m1` | Runs the Developer Agent on the Specs in `scripts/m1-specs` (calls Gemini). |
| `make classifier-up` | Downloads and starts the local models: classifier and embeddings. |
| `make evals` | Expander and Classifier evals on the local models. |
| `make eval-developer` | Baseline vs. pipeline on the coding models (paid). |
| `make dataset-check` | Replays the eval tasks. See [evals](evals/README.md). |

## Where things are

| Path | Contents |
| --- | --- |
| [packages/schemas](packages/schemas) | Data contracts: Pydantic models and generated TypeScript |
| [apps/api](apps/api) | FastAPI service |
| [agents/developer](agents/developer) | Developer Agent: sandbox, OpenCode, tests, draft PR |
| [evals](evals) | Eval dataset and its validator |
| [platform](platform) | LiteLLM and Postgres settings, the target app's sandbox image, the [Git proxy](platform/git-proxy) |
| [docs/adr](docs/adr) | Decisions and their reasons |

The client's software used for development is
[r-baggioII/whiteabord](https://github.com/r-baggioII/whiteabord), a collaborative whiteboard. Its
web version runs with no backend in local mode, which is how sandboxes test it and how previews
serve it. See [ADR 7](docs/adr/0007-target-application-whiteboard.md).
