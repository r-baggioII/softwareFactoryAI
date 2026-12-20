"""A Developer run's bookkeeping, shared by `sfai-dev-run` and the Orchestrator (ADR 13).

``prepare`` books the run (iteration, `agent_runs` row, budget) and builds its request;
``finish`` records what came back (cost, branch, PR, audit events). Neither changes the Work
Item's state: the Orchestrator's workflow owns that, and the CLI does it for manual runs.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from sfai_api import audit
from sfai_api.db import AgentRunRow, Repository, WorkItemRow
from sfai_schemas import (
    DeveloperResult,
    QAReport,
    RunOutcome,
    RunTier,
    Spec,
    TestConfig,
    WorkItemState,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from sfai_developer.run import RunRequest


class NoBudget(RuntimeError):
    pass


@dataclass(frozen=True)
class PreparedRun:
    request: RunRequest
    run_id: UUID


def prepare(
    db: Session,
    item: WorkItemRow,
    *,
    tier: RunTier | None = None,
    baseline: bool = False,
    budget: Decimal | None = None,
    base_branch: str | None = None,
    qa_report: QAReport | None = None,
) -> PreparedRun:
    """Book one more iteration on the Work Item. The caller commits."""
    repo = db.scalars(
        select(Repository).where(
            Repository.tenant_id == item.tenant_id, Repository.full_name == item.repo
        )
    ).one()
    remaining = item.budget_usd - item.spent_usd
    allowed = min(budget, remaining) if budget is not None else remaining
    if allowed <= 0:
        raise NoBudget("the Work Item's budget is spent")
    item.iterations += 1
    run_row = AgentRunRow(
        tenant_id=item.tenant_id,
        workitem_id=item.id,
        agent="developer",
        iteration=item.iterations,
        model_tier=tier or "auto",  # replaced by the tier actually used
    )
    db.add(run_row)
    db.flush()
    request = RunRequest(
        workitem_id=item.id,
        tenant_id=item.tenant_id,
        repo=item.repo,
        base_branch=base_branch or repo.default_branch,
        tests=TestConfig(command=repo.test_command, report=repo.test_report, paths=repo.test_paths),
        spec=Spec.model_validate(item.spec),
        tier=tier,
        budget_usd=allowed,
        trace_id=item.trace_id,
        iteration=item.iterations,
        expand=not baseline,
        classify=not baseline,
        cascade=not baseline,
        qa_report=qa_report,
        run_id=run_row.id,
    )
    return PreparedRun(request, run_row.id)


def finish(db: Session, run: PreparedRun, result: DeveloperResult) -> WorkItemRow:
    """Record the run's result on the Work Item and in the audit log. The caller commits."""
    item = db.get_one(WorkItemRow, run.request.workitem_id)
    row = db.get_one(AgentRunRow, run.run_id)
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
    return item


def next_state(result: DeveloperResult) -> WorkItemState:
    """Where a run leaves the Work Item: QA on green tests, else a human or an error."""
    if result.outcome is RunOutcome.error:
        return WorkItemState.failed
    if result.outcome is RunOutcome.pushed and result.tests is not None and result.tests.green:
        return WorkItemState.qa
    return WorkItemState.escalated
