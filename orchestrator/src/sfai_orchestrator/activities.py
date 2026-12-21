"""The workflow's side effects (spec §7.4). Every one reads the Work Item by id and tenant.

Activities run in the worker's thread pool: the database and the A2A calls are blocking.
The Developer and QA Agents are A2A servers (ADR 16); the activities book their runs, call
them, and record what came back.
"""

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

from opentelemetry import trace
from sfai_api import audit
from sfai_api.db import Repository, WorkItemRow
from sfai_api.states import TransitionError, change_state
from sfai_developer import service
from sfai_developer.run import RunRequest, work_item_context
from sfai_qa import service as qa_service
from sfai_qa.run import QARequest
from sfai_schemas import (
    Classification,
    Complexity,
    DeveloperResult,
    PreviewConfig,
    QAResult,
    Spec,
    SpecType,
    WorkItemState,
)
from sqlalchemy import select
from sqlalchemy.orm import Session
from temporalio import activity
from temporalio.exceptions import ApplicationError

from sfai_orchestrator.agents import heartbeat
from sfai_orchestrator.preview import Preview, PreviewError
from sfai_orchestrator.types import DevInput, DevOutcome, Fault, Move, QADone, QAInput, Ref, Triage

tracer = trace.get_tracer("sfai.orchestrator")

# Spec §9: the budget per Work Item by complexity (tune with evals).
BUDGETS = {Complexity.S: Decimal("2"), Complexity.M: Decimal("8"), Complexity.L: Decimal("25")}


class DeveloperLike(Protocol):
    def run(self, req: RunRequest) -> DeveloperResult: ...


class ClassifierLike(Protocol):
    def classify(self, spec: Spec, pack: Any = None) -> Classification: ...


class ProxyLike(Protocol):
    def mark_ready(self, repo: str, branch: str) -> str: ...


class QALike(Protocol):
    def run(self, req: QARequest) -> QAResult: ...


# The demo's fault injection (ADR 18): Work Item, repository, base branch, test paths.
FaultInjector = Callable[[UUID, str, str, list[str]], Fault]


class PreviewsLike(Protocol):
    def deploy(
        self, workitem_id: UUID, repo: str, branch: str, config: PreviewConfig
    ) -> Preview: ...

    def remove(self, workitem_id: UUID) -> None: ...


def _item(db: Session, ref: Ref) -> WorkItemRow:
    item = db.scalar(
        select(WorkItemRow)
        .where(WorkItemRow.id == ref.workitem_id, WorkItemRow.tenant_id == ref.tenant_id)
        .with_for_update()
    )
    if item is None:
        raise ApplicationError("no such Work Item for this tenant", non_retryable=True)
    return item


class Activities:
    def __init__(
        self,
        sessions: Callable[[], Session],
        developer: DeveloperLike,
        classifier: ClassifierLike,
        proxy: ProxyLike,
        previews: PreviewsLike,
        qa: QALike,
        sandboxes: int = 1,
        injector: FaultInjector | None = None,
    ) -> None:
        self.sessions = sessions
        self.developer = developer
        self.classifier = classifier
        self.proxy = proxy
        self.previews = previews
        self.qa = qa
        self.injector = injector
        # Developer and QA runs share the machine's sandbox slots (the owner: never both at
        # once on this laptop), across all workflows of this worker.
        self.sandbox_slots = threading.BoundedSemaphore(sandboxes)

    @contextmanager
    def _sandbox_slot(self) -> Iterator[None]:
        """Wait for a slot: another Work Item's run may hold it for an hour. Heartbeat meanwhile."""
        while not self.sandbox_slots.acquire(timeout=10):
            heartbeat("waiting for a sandbox slot")
        try:
            yield
        finally:
            self.sandbox_slots.release()

    @activity.defn(name="move")
    def move(self, move: Move) -> str:
        """Change the Work Item's state, checked against §9 and audited. Idempotent."""
        with self.sessions() as db:
            item = _item(db, move.ref)
            if item.state == move.to.value:  # a retry after a commit whose answer was lost
                return item.state
            with tracer.start_as_current_span(
                "orchestrator.move",
                context=work_item_context(item.trace_id),
                attributes={**move.ref.ids(), "from": item.state, "to": move.to.value},
            ):
                try:
                    change_state(
                        db, item, move.to, actor_type="system", actor_id="orchestrator",
                        reason=move.reason,
                    )  # fmt: skip
                except TransitionError as exc:
                    raise ApplicationError(str(exc), non_retryable=True) from exc
                db.commit()
            return item.state

    @activity.defn(name="triage")
    def triage(self, ref: Ref) -> Triage:
        """Spec §5 step 6: classify, set the budget, and say if a factory_dev must approve."""
        with self.sessions() as db:
            item = _item(db, ref)
            spec = Spec.model_validate(item.spec)
            with tracer.start_as_current_span(
                "orchestrator.triage",
                context=work_item_context(item.trace_id),
                attributes=ref.ids(),
            ) as span:
                classification = self.classifier.classify(spec)
                span.set_attribute("complexity", classification.complexity.value)
                span.set_attribute("risk", classification.risk.value)
            item.classification = classification.model_dump(mode="json")
            item.budget_usd = max(item.budget_usd, BUDGETS[classification.complexity])
            audit.record(
                db,
                tenant_id=item.tenant_id,
                actor_type="system",
                actor_id="orchestrator",
                action="workitem.triaged",
                target=f"workitem:{item.id}",
                trace_id=item.trace_id,
                payload={**classification.model_dump(mode="json"), "budget_usd": item.budget_usd},
            )
            db.commit()
            return Triage(
                complexity=classification.complexity.value,
                risk=classification.risk.value,
                human_review_required=classification.human_review_required,
                needs_scope_approval=(
                    spec.type is SpecType.feature and classification.complexity is Complexity.L
                ),
                budget_usd=item.budget_usd,
            )

    @activity.defn(name="run_developer")
    def run_developer(self, run: DevInput) -> DevOutcome:
        """One Developer run on the Work Item's branch. Not retried: it costs money."""
        with self.sessions() as db:
            item = _item(db, run.ref)
            try:
                prepared = service.prepare(db, item, qa_report=run.qa_report, tier=run.tier)
            except service.NoBudget as exc:
                return DevOutcome(
                    outcome="no_budget",
                    green=False,
                    next_state=WorkItemState.escalated,
                    iterations=item.iterations,
                    budget_left_usd=Decimal(0),
                    error=str(exc),
                )
            db.commit()
        with self._sandbox_slot():
            result = self.developer.run(prepared.request)
        with self.sessions() as db:
            item = service.finish(db, prepared, result)
            db.commit()
            return DevOutcome(
                outcome=result.outcome.value,
                green=bool(result.tests and result.tests.green),
                next_state=service.next_state(result),
                iterations=item.iterations,
                budget_left_usd=max(item.budget_usd - item.spent_usd, Decimal(0)),
                error=result.error,
            )

    @activity.defn(name="mark_pr_ready")
    def mark_pr_ready(self, ref: Ref) -> str:
        """Spec §5 step 14: after QA passes, the draft becomes ready for a human's review."""
        with self.sessions() as db:
            item = _item(db, ref)
            if not item.branch:
                raise ApplicationError("the Work Item has no branch", non_retryable=True)
            url = self.proxy.mark_ready(item.repo, item.branch)
            audit.record(
                db,
                tenant_id=item.tenant_id,
                actor_type="system",
                actor_id="orchestrator",
                action="pr.marked_ready",
                target=f"workitem:{item.id}",
                trace_id=item.trace_id,
                payload={"pr_url": url, "branch": item.branch},
            )
            db.commit()
            return url

    @activity.defn(name="run_qa")
    def run_qa(self, run: QAInput) -> QADone:
        """Spec §5 step 12: the QA Agent judges the branch. Not retried: it costs money."""
        with self.sessions() as db:
            item = _item(db, run.ref)
            try:
                prepared = qa_service.prepare(
                    db, item, preview_url=run.preview_url, timeout_s=run.timeout_s, tier=run.tier
                )
            except qa_service.NoBudget as exc:
                return QADone(outcome="no_budget", budget_left_usd=Decimal(0), error=str(exc))
            db.commit()
        with self._sandbox_slot():
            result = self.qa.run(prepared.request)
        with self.sessions() as db:
            item = qa_service.finish(db, prepared, result)
            db.commit()
            return QADone(
                outcome=result.outcome.value,
                report=result.report,
                budget_left_usd=max(item.budget_usd - item.spent_usd, Decimal(0)),
                error=result.error,
            )

    @activity.defn(name="inject_fault")
    def inject_fault(self, ref: Ref) -> Fault:
        """Demo only (ADR 18): undo the Developer's code changes on the branch, once."""
        if self.injector is None:
            raise ApplicationError("this worker has no fault injector", non_retryable=True)
        with self.sessions() as db:
            item = _item(db, ref)
            repo = db.scalars(
                select(Repository).where(
                    Repository.tenant_id == item.tenant_id, Repository.full_name == item.repo
                )
            ).one()
            if not item.branch:
                raise ApplicationError("the Work Item has no branch", non_retryable=True)
            args = (item.id, item.repo, repo.default_branch, list(repo.test_paths))
            trace_id = item.trace_id
        with tracer.start_as_current_span(
            "demo.inject_fault", context=work_item_context(trace_id), attributes=ref.ids()
        ) as span:
            fault = self.injector(*args)
            span.set_attribute("undone", ", ".join(fault.undone))
        with self.sessions() as db:
            audit.record(
                db, tenant_id=ref.tenant_id, actor_type="system", actor_id="orchestrator",
                action="demo.fault_injected", target=f"workitem:{ref.workitem_id}",
                trace_id=trace_id, payload=fault.model_dump(mode="json"),
            )  # fmt: skip
            db.commit()
        return fault

    @activity.defn(name="deploy_preview")
    def deploy_preview(self, ref: Ref) -> str | None:
        """Spec §5 step 11: serve the branch for QA and review. None: the repo has none."""
        with self.sessions() as db:
            item = _item(db, ref)
            repo = db.scalars(
                select(Repository).where(
                    Repository.tenant_id == item.tenant_id, Repository.full_name == item.repo
                )
            ).one()
            if not repo.preview_command:
                return None
            if not item.branch:
                raise ApplicationError("the Work Item has no branch", non_retryable=True)
            config = PreviewConfig(command=repo.preview_command, ready_path=repo.preview_ready_path)
            with tracer.start_as_current_span(
                "preview.deploy", context=work_item_context(item.trace_id), attributes=ref.ids()
            ):
                try:
                    preview = self.previews.deploy(item.id, item.repo, item.branch, config)
                except PreviewError as exc:
                    raise ApplicationError(str(exc), non_retryable=True) from exc
            item.preview_url = preview.url
            audit.record(
                db, tenant_id=item.tenant_id, actor_type="system", actor_id="orchestrator",
                action="preview.deployed", target=f"workitem:{item.id}", trace_id=item.trace_id,
                payload={"url": preview.url, "commit": preview.commit},
            )  # fmt: skip
            db.commit()
            return preview.internal_url

    @activity.defn(name="remove_preview")
    def remove_preview(self, ref: Ref) -> None:
        """When the workflow ends, whatever the outcome. Safe to repeat."""
        with self.sessions() as db:
            item = _item(db, ref)
            self.previews.remove(item.id)
            if item.preview_url:
                audit.record(
                    db, tenant_id=item.tenant_id, actor_type="system", actor_id="orchestrator",
                    action="preview.removed", target=f"workitem:{item.id}",
                    trace_id=item.trace_id, payload={"url": item.preview_url},
                )  # fmt: skip
                item.preview_url = None
            db.commit()


def as_list(acts: Activities) -> list[Callable[..., Any]]:
    return [
        acts.move,
        acts.triage,
        acts.run_developer,
        acts.run_qa,
        acts.mark_pr_ready,
        acts.deploy_preview,
        acts.remove_preview,
        acts.inject_fault,
    ]
