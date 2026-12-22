.DEFAULT_GOAL := help
UV := .tools/bin/uv
RUN := set -a && . ./.env && set +a &&
COMPOSE := docker compose

.PHONY: help bootstrap up down classifier-up migrate seed api token audit-verify voice web web-e2e intake orchestrator developer-agent qa-agent agents demo demo-m1 demo-m3 demo-m4 k8s-tools cluster cluster-sync cluster-gateways cluster-check cluster-down schemas lint typecheck test check sandbox-image dataset-check evals eval-developer eval-qa eval-intake

help: ## List the commands
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-16s %s\n", $$1, $$2}'

$(UV):
	python3 -m venv .tools
	.tools/bin/pip -q install uv==0.13.17

bootstrap: $(UV) ## Install dependencies, generate local secrets, install git hooks
	$(UV) sync --all-packages
	cd packages/schemas && npm ci --no-fund --no-audit
	$(UV) run pre-commit install
	./scripts/bootstrap-env.sh

up: ## Start Postgres, Redis, Langfuse, LiteLLM, the Git proxy and Temporal
	@docker network inspect sfai_default > /dev/null 2>&1 || docker network create sfai_default > /dev/null
	$(COMPOSE) up -d --wait

down: ## Stop the stack and keep its data
	$(COMPOSE) --profile classifier down

classifier-up: ## Download (once) and start the local models: classifier and embeddings
	./scripts/fetch-classifier-model.sh
	./scripts/fetch-embedding-model.sh
	$(COMPOSE) --profile classifier up -d --wait classifier embedder

migrate: $(UV) ## Apply database migrations
	@$(RUN) $(UV) run alembic -c apps/api/alembic.ini upgrade head

seed: migrate ## Create the demo tenant and its repository
	@$(RUN) $(UV) run sfai-dev-seed

api: seed ## Run the API on http://127.0.0.1:18000
	@$(RUN) $(UV) run uvicorn sfai_api.main:app --host 127.0.0.1 --port 18000 --reload --reload-dir apps --reload-dir packages

token: $(UV) ## A 12 hour dev token for the demo tenant; ARGS=--keycloak for a real one (ADR 20)
	@$(RUN) $(UV) run sfai-dev-token $(ARGS)

voice: $(UV) ## The Voice Agent's worker (ADR 22): LiveKit + Cartesia (paid credits); needs make api
	@$(RUN) LIVEKIT_URL=ws://127.0.0.1:17880 $(UV) run sfai-voice dev

web: ## The portal on http://localhost:13100 (ADR 21); needs `make api` and Keycloak
	cd apps/web && npm ci --no-fund --no-audit && npm run dev

web-e2e: ## The portal end to end: sign in through Keycloak and walk the pages (needs make web)
	./scripts/web-e2e.sh

intake: $(UV) ## Talk to the intake in a terminal (ADR 19); needs `make api`; calls the model
	@$(RUN) SFAI_TOKEN=$$($(UV) run sfai-dev-token) $(UV) run sfai-intake chat

orchestrator: $(UV) ## Run the Orchestrator's Temporal worker (ADR 13); UI on http://localhost:18233
	@$(RUN) $(UV) run sfai-orchestrator worker

developer-agent: $(UV) ## Run the Developer Agent's A2A server on http://127.0.0.1:18110 (ADR 16)
	@$(RUN) $(UV) run sfai-developer-agent

qa-agent: $(UV) ## Run the QA Agent's A2A server on http://127.0.0.1:18111 (ADR 16)
	@$(RUN) $(UV) run sfai-qa-agent

agents: ## Run both agents' A2A servers; the Orchestrator's worker calls them
	@$(MAKE) -j2 developer-agent qa-agent

audit-verify: $(UV) ## Recompute every tenant's audit chain (ADR 12)
	@$(RUN) $(UV) run sfai-audit-verify

demo: ## Create a Work Item with curl and wait for its trace in Langfuse
	@./scripts/demo-m0.sh

demo-m1: ## M1: run the Developer Agent on the Specs in scripts/m1-specs (calls Gemini)
	./scripts/demo-m1.sh

demo-m3: ## M3: Dev → QA fails → Dev → QA passes → PR ready (real models: ask first; ADR 18)
	./scripts/demo-m3.sh

demo-m4: ## M4: a recorded call → a confirmed Spec → a PR (Cartesia + models: ask first; ADR 23)
	./scripts/demo-m4.sh

k8s-tools: ## Download k3d, kubectl and Helm into .tools/bin, checked by hash (ADR 24)
	./scripts/fetch-k8s-tools.sh

cluster: k8s-tools ## Create or start the local k3d cluster and apply cluster-base (needs make up)
	./scripts/cluster.sh up

cluster-sync: ## Re-apply cluster-base after Compose containers were recreated (new IPs)
	./scripts/cluster.sh sync

cluster-gateways: ## Build, import and deploy LiteLLM, the Git proxy and MCP in the cluster (ADR 26)
	./scripts/cluster.sh gateways

cluster-check: ## Check Pod Security and the NetworkPolicies with test pods (no models)
	./scripts/cluster-check.sh

cluster-down: ## Delete the k3d cluster; Compose and its data stay
	./scripts/cluster.sh down

schemas: $(UV) ## Regenerate the JSON Schema and TypeScript types
	$(UV) run sfai-export-schemas packages/schemas/schema.json
	cd packages/schemas && npm run -s generate && npm run -s typecheck

lint: $(UV) ## Check style and formatting
	$(UV) run ruff check .
	$(UV) run ruff format --check .

typecheck: $(UV) ## Check types
	$(UV) run mypy packages/schemas/src packages/a2a/src apps/api/src agents/intake/src agents/voice/src evals/runners platform/git-proxy/src agents/developer/src agents/qa/src orchestrator/src mcp-servers/src

test: $(UV) ## Run the tests (needs `make up`)
	$(UV) run pytest

check: lint typecheck test ## Everything CI runs on Python code

sandbox-image: ## Build the target app's sandbox image
	docker build -t sfai/whiteboard-sandbox:dev platform/sandbox-images/whiteboard

dataset-check: $(UV) ## Replay every eval task: hidden tests must fail after setup and pass at the base commit
	$(UV) run sfai-validate-dataset $(ARGS)

evals: $(UV) ## Expander and Classifier evals on local models (free). Needs make up classifier-up
	$(RUN) $(UV) run sfai-eval-expander $(ARGS)
	$(RUN) $(UV) run sfai-eval-classifier $(ARGS)

eval-developer: $(UV) ## Baseline vs. pipeline on real coding models. Costs money: ask first
	$(RUN) $(UV) run sfai-eval-developer $(ARGS)

eval-qa: $(UV) ## QA Agent: fail each task's bug, pass its fix. Real models, costs money: ask first
	$(RUN) $(UV) run sfai-eval-qa $(ARGS)

eval-intake: $(UV) ## Intake with simulated clients (ADR 19). Calls the model ~12 times a task: ask first
	$(RUN) $(UV) run sfai-eval-intake $(ARGS)
