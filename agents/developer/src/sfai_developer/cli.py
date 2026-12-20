"""`sfai-dev-run <workitem-id>`: run the Developer Agent on a Work Item and record it.

M1 has no Orchestrator yet, so this command moves the Work Item through the states the
Orchestrator will own in M3 (spec §9).
"""

import argparse
import json
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from sfai_api import audit
from sfai_api.db import AgentRunRow, Repository, WorkItemRow, get_engine
from sfai_api.settings import get_settings as api_settings
from sfai_api.telemetry import configure_telemetry
from sfai_git_proxy.rules import blocked_globs
from sfai_schemas import DeveloperResult, RunOutcome, Spec, TestConfig, WorkItemState
from sqlalchemy import select
from sqlalchemy.orm import Session

from sfai_developer.classifier import Classifier
from sfai_developer.expander.embedder import Embedder
from sfai_developer.expander.expander import Expander
from sfai_developer.expander.index import Index
from sfai_developer.git_proxy import GitProxy
from sfai_developer.llm_keys import LiteLLM
from sfai_developer.run import Developer, RunRequest
from sfai_developer.settings import get_settings

CLOSED = {WorkItemState.merged, WorkItemState.accepted, WorkItemState.done, WorkItemState.cancelled}
RULES = Path(__file__).parents[4] / "platform/git-proxy/rules.yaml"


def _change_state(db: Session, item: WorkItemRow, new: WorkItemState) -> None:
    """Move the Work Item and record it. The Orchestrator takes this over in M3 (ADR 12)."""
    old = item.state
    item.state = new.value
    audit.record(
        db,
        tenant_id=item.tenant_id,
        actor_type="system",
        actor_id="sfai-dev-run",
        action="workitem.state_changed",
        target=f"workitem:{item.id}",
        trace_id=item.trace_id,
        payload={"from": old, "to": new.value},
    )


def next_state(result: DeveloperResult) -> WorkItemState:
    if result.outcome is RunOutcome.error:
        return WorkItemState.failed
    if result.outcome is RunOutcome.pushed and result.tests is not None and result.tests.green:
        return WorkItemState.qa
    return WorkItemState.escalated


def build_developer(blocked: list[str]) -> Developer:
    """The Developer with the whole M2 pipeline; a request can still turn parts off."""
    settings = get_settings()
    master = settings.litellm_master_key.get_secret_value()
    return Developer(
        settings,
        llm=LiteLLM(settings.litellm_url, master),
        proxy=GitProxy(settings.git_proxy_url, settings.git_proxy_admin_token.get_secret_value()),
        blocked=blocked,
        expander=Expander(Index(get_engine(), Embedder(settings.litellm_url, master))),
        classifier=Classifier(settings.litellm_url, master),
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workitem_id", type=UUID)
    parser.add_argument(
        "--tier", choices=["small", "medium", "frontier"], help="default: the Classifier picks"
    )
    parser.add_argument(
        "--baseline",
        action="store_true",
        help="plain OpenCode: no Expander, no Classifier, no cascade (needs --tier)",
    )
    parser.add_argument("--base-branch", help="defaults to the repository's default branch")
    parser.add_argument("--budget", type=Decimal, help="USD cap for this run")
    args = parser.parse_args(argv)
    if args.baseline and args.tier is None:
        parser.error("--baseline needs --tier")

    provider = configure_telemetry(api_settings(), service_name="sfai-developer")
    with Session(get_engine(), expire_on_commit=False) as db:
        item = db.get(WorkItemRow, args.workitem_id)
        if item is None:
            sys.exit(f"no Work Item {args.workitem_id}")
        if WorkItemState(item.state) in CLOSED:
            sys.exit(f"Work Item is {item.state}")
        repo = db.scalars(
            select(Repository).where(
                Repository.tenant_id == item.tenant_id, Repository.full_name == item.repo
            )
        ).one()
        remaining = item.budget_usd - item.spent_usd
        budget = min(args.budget, remaining) if args.budget is not None else remaining
        if budget <= 0:
            sys.exit("the Work Item's budget is spent")
        item.iterations += 1
        _change_state(db, item, WorkItemState.developing)
        run_row = AgentRunRow(
            tenant_id=item.tenant_id,
            workitem_id=item.id,
            agent="developer",
            iteration=item.iterations,
            model_tier=args.tier or "auto",  # replaced by the tier actually used
        )
        db.add(run_row)
        db.commit()
        request = RunRequest(
            workitem_id=item.id,
            tenant_id=item.tenant_id,
            repo=item.repo,
            base_branch=args.base_branch or repo.default_branch,
            tests=TestConfig(
                command=repo.test_command, report=repo.test_report, paths=repo.test_paths
            ),
            spec=Spec.model_validate(item.spec),
            tier=args.tier,
            budget_usd=budget,
            trace_id=item.trace_id,
            iteration=item.iterations,
            expand=not args.baseline,
            classify=not args.baseline,
            cascade=not args.baseline,
        )

    result = build_developer(blocked_globs(RULES, request.repo)).run(request)
    provider.force_flush()

    with Session(get_engine()) as db:
        item = db.get_one(WorkItemRow, request.workitem_id)
        row = db.get_one(AgentRunRow, run_row.id)
        row.outcome = result.outcome.value
        row.model_tier = result.model_tier
        row.result = result.model_dump(mode="json")
        row.cost_usd = result.usage.cost_usd
        row.finished_at = datetime.now(UTC)
        item.spent_usd += result.usage.cost_usd
        if result.branch:
            item.branch = result.branch
        if result.pr_url:
            item.pr_url = result.pr_url
        audit.record(
            db,
            tenant_id=item.tenant_id,
            actor_type="agent",
            actor_id="developer",
            action="developer.run_finished",
            target=f"workitem:{item.id}",
            trace_id=item.trace_id,
            payload={
                "run_id": str(row.id),
                "iteration": row.iteration,
                "outcome": result.outcome.value,
                "model_tier": result.model_tier,
                "tests": result.tests.model_dump() if result.tests else None,
                "restored_tests": sorted({p for a in result.attempts for p in a.restored_tests}),
                "cost_usd": str(result.usage.cost_usd),
            },
        )
        if result.pr_url:
            audit.record(
                db,
                tenant_id=item.tenant_id,
                actor_type="agent",
                actor_id="developer",
                action="pr.opened",
                target=f"workitem:{item.id}",
                trace_id=item.trace_id,
                payload={"pr_url": result.pr_url, "branch": result.branch, "draft": True},
            )
        _change_state(db, item, next_state(result))
        db.commit()
    provider.shutdown()
    print(json.dumps(result.model_dump(mode="json", exclude={"summary"}), indent=2))
    # stdout is the result alone, so callers can parse it; the state goes to stderr.
    print(f"Work Item {request.workitem_id}: {next_state(result).value}", file=sys.stderr)
