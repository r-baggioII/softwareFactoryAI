"""A QA run's bookkeeping, for the Orchestrator (ADR 15): book it, record what came back."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sfai_api import audit
from sfai_api.db import AgentRunRow, Repository, WorkItemRow
from sfai_developer.service import NoBudget
from sfai_schemas import QAResult, RunTier, Spec, TestConfig
from sqlalchemy import select
from sqlalchemy.orm import Session

from sfai_qa.run import QARequest

__all__ = ["NoBudget", "PreparedQA", "finish", "prepare", "qa_tier"]


@dataclass(frozen=True)
class PreparedQA:
    request: QARequest
    run_id: UUID


def qa_tier(item: WorkItemRow) -> RunTier:
    """The tier triage gave the Work Item: QA uses LiteLLM's tiers as the Developer does."""
    tier = (item.classification or {}).get("model_tier", "small")
    return tier if tier in ("small", "medium", "frontier") else "small"


def prepare(
    db: Session,
    item: WorkItemRow,
    *,
    preview_url: str | None,
    timeout_s: int = 20 * 60,
    tier: RunTier | None = None,
) -> PreparedQA:
    """Book a QA run on the Work Item's current iteration. The caller commits."""
    repo = db.scalars(
        select(Repository).where(
            Repository.tenant_id == item.tenant_id, Repository.full_name == item.repo
        )
    ).one()
    remaining = item.budget_usd - item.spent_usd
    if remaining <= 0:
        raise NoBudget("the Work Item's budget is spent")
    tier = tier or qa_tier(item)
    row = AgentRunRow(
        tenant_id=item.tenant_id,
        workitem_id=item.id,
        agent="qa",
        iteration=item.iterations,
        model_tier=tier,
    )
    db.add(row)
    db.flush()
    request = QARequest(
        workitem_id=item.id,
        tenant_id=item.tenant_id,
        repo=item.repo,
        base_branch=repo.default_branch,
        tests=TestConfig(command=repo.test_command, report=repo.test_report, paths=repo.test_paths),
        spec=Spec.model_validate(item.spec),
        tier=tier,
        budget_usd=remaining,
        trace_id=item.trace_id,
        iteration=item.iterations,
        preview_url=preview_url,
        timeout_s=timeout_s,
        run_id=row.id,
    )
    return PreparedQA(request, row.id)


def finish(db: Session, prepared: PreparedQA, result: QAResult) -> WorkItemRow:
    """Record the run and its verdict. The caller commits."""
    item = db.get_one(WorkItemRow, prepared.request.workitem_id)
    row = db.get_one(AgentRunRow, prepared.run_id)
    row.outcome = result.outcome.value
    row.result = result.model_dump(mode="json")
    row.cost_usd = result.usage.cost_usd
    row.finished_at = datetime.now(UTC)
    item.spent_usd += result.usage.cost_usd
    audit.record(
        db,
        tenant_id=item.tenant_id,
        actor_type="agent",
        actor_id="qa",
        action="qa.run_finished",
        target=f"workitem:{item.id}",
        trace_id=item.trace_id,
        payload={
            "run_id": str(row.id),
            "iteration": row.iteration,
            "outcome": result.outcome.value,
            "verdict": result.report.verdict if result.report else None,
            "failures": result.report.failures[:10] if result.report else [],
            "tests": result.tests.model_dump() if result.tests else None,
            "added_tests": result.added_tests,
            "reverted": result.reverted,
            "cost_usd": str(result.usage.cost_usd),
        },
    )
    return item
