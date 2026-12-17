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

from sfai_api.db import AgentRunRow, Repository, WorkItemRow, get_engine
from sfai_api.settings import get_settings as api_settings
from sfai_api.telemetry import configure_telemetry
from sfai_git_proxy.rules import blocked_globs
from sfai_schemas import DeveloperResult, RunOutcome, Spec, WorkItemState
from sqlalchemy import select
from sqlalchemy.orm import Session

from sfai_developer.git_proxy import GitProxy
from sfai_developer.llm_keys import LiteLLM
from sfai_developer.run import Developer, RunRequest
from sfai_developer.settings import get_settings

CLOSED = {WorkItemState.merged, WorkItemState.accepted, WorkItemState.done, WorkItemState.cancelled}
RULES = Path(__file__).parents[4] / "platform/git-proxy/rules.yaml"


def next_state(result: DeveloperResult) -> WorkItemState:
    if result.outcome is RunOutcome.error:
        return WorkItemState.failed
    if result.outcome is RunOutcome.pushed and result.tests is not None and result.tests.green:
        return WorkItemState.qa
    return WorkItemState.escalated


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workitem_id", type=UUID)
    parser.add_argument("--tier", default="small", choices=["small", "medium", "frontier"])
    parser.add_argument("--base-branch", help="defaults to the repository's default branch")
    parser.add_argument("--budget", type=Decimal, help="USD cap for this run")
    args = parser.parse_args(argv)

    provider = configure_telemetry(api_settings(), service_name="sfai-developer")
    settings = get_settings()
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
        item.state = WorkItemState.developing.value
        run_row = AgentRunRow(
            tenant_id=item.tenant_id,
            workitem_id=item.id,
            agent="developer",
            iteration=item.iterations,
            model_tier=args.tier,
        )
        db.add(run_row)
        db.commit()
        request = RunRequest(
            workitem_id=item.id,
            tenant_id=item.tenant_id,
            repo=item.repo,
            base_branch=args.base_branch or repo.default_branch,
            test_command=repo.test_command,
            spec=Spec.model_validate(item.spec),
            tier=args.tier,
            budget_usd=budget,
            trace_id=item.trace_id,
            iteration=item.iterations,
        )

    developer = Developer(
        settings,
        llm=LiteLLM(settings.litellm_url, settings.litellm_master_key.get_secret_value()),
        proxy=GitProxy(settings.git_proxy_url, settings.git_proxy_admin_token.get_secret_value()),
        blocked=blocked_globs(RULES, request.repo),
    )
    result = developer.run(request)
    provider.force_flush()

    with Session(get_engine()) as db:
        item = db.get_one(WorkItemRow, request.workitem_id)
        row = db.get_one(AgentRunRow, run_row.id)
        row.outcome = result.outcome.value
        row.result = result.model_dump(mode="json")
        row.cost_usd = result.usage.cost_usd
        row.finished_at = datetime.now(UTC)
        item.spent_usd += result.usage.cost_usd
        if result.branch:
            item.branch = result.branch
        if result.pr_url:
            item.pr_url = result.pr_url
        item.state = next_state(result).value
        db.commit()
    provider.shutdown()
    print(json.dumps(result.model_dump(mode="json", exclude={"summary"}), indent=2))
    # stdout is the result alone, so callers can parse it; the state goes to stderr.
    print(f"Work Item {request.workitem_id}: {next_state(result).value}", file=sys.stderr)
