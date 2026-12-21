"""The workflow's activities on the test database, with a fake Developer and Classifier."""

from decimal import Decimal
from uuid import uuid4

import pytest
from sfai_api import audit
from sfai_api.db import AgentRunRow, WorkItemRow
from sfai_orchestrator.activities import Activities
from sfai_orchestrator.preview import Preview
from sfai_orchestrator.types import DevInput, Move, QAInput, Ref
from sfai_schemas import (
    Classification,
    Complexity,
    DeveloperResult,
    PreviewConfig,
    QAOutcome,
    QAReport,
    QAResult,
    Risk,
    RunOutcome,
    Spec,
    TestSummary,
    Usage,
    WorkItemState,
)
from sqlalchemy import select
from temporalio.exceptions import ApplicationError

S = WorkItemState


class FakeDeveloper:
    def __init__(self, result: DeveloperResult) -> None:
        self.result = result
        self.requests: list[object] = []

    def run(self, req: object) -> DeveloperResult:
        self.requests.append(req)
        return self.result


class FakeClassifier:
    def __init__(self, complexity: Complexity) -> None:
        self.complexity = complexity

    def classify(self, spec: Spec, pack: object = None) -> Classification:
        return Classification(
            complexity=self.complexity,
            risk=Risk.low,
            model_tier="small",
            human_review_required=False,
            rationale="test",
        )


class FakePreviews:
    def __init__(self) -> None:
        self.deployed: list[tuple[object, str, str, PreviewConfig]] = []
        self.removed: list[object] = []

    def deploy(self, workitem_id, repo: str, branch: str, config: PreviewConfig) -> Preview:
        self.deployed.append((workitem_id, repo, branch, config))
        return Preview(
            url=f"http://{workitem_id.hex}.preview.localhost:18090",
            internal_url=f"http://sfai-preview-{workitem_id.hex}:8080",
            commit="abc123",
        )

    def remove(self, workitem_id) -> None:
        self.removed.append(workitem_id)


class FakeQA:
    def __init__(self, result: QAResult) -> None:
        self.result = result
        self.requests: list[object] = []

    def run(self, req: object) -> QAResult:
        self.requests.append(req)
        return self.result


QA_FAIL = QAResult(
    outcome=QAOutcome.reported,
    report=QAReport(verdict="fail", failures=["AC1 fail: the badge says 0"]),
    model_tier="medium",
    tests=TestSummary(passed=4, failed=1, failures=["qa-badge.spec.mjs: badge"]),
    added_tests=["tests/qa-badge.spec.mjs"],
    usage=Usage(cost_usd=Decimal("0.5")),
)


class FakeProxy:
    def __init__(self) -> None:
        self.ready: list[tuple[str, str]] = []

    def mark_ready(self, repo: str, branch: str) -> str:
        self.ready.append((repo, branch))
        return "https://github.com/acme/shop/pull/7"


PUSHED = DeveloperResult(
    outcome=RunOutcome.pushed,
    model_tier="small",
    usage=Usage(input_tokens=10, output_tokens=2, cost_usd=Decimal("0.25")),
    tests=TestSummary(passed=3, failed=0),
    branch="ai/x",
    pr_url="https://github.com/acme/shop/pull/7",
)


def activities(
    sessions, result=PUSHED, complexity=Complexity.S
) -> tuple[Activities, FakeDeveloper]:
    dev = FakeDeveloper(result)
    acts = Activities(
        sessions, dev, FakeClassifier(complexity), FakeProxy(), FakePreviews(),
        FakeQA(QA_FAIL),
    )  # fmt: skip
    return acts, dev


def test_move_checks_the_state_machine_and_is_idempotent(sessions, workitem) -> None:
    tenant, item = workitem("spec_confirmed")
    acts, _ = activities(sessions)
    ref = Ref(workitem_id=item, tenant_id=tenant)
    assert acts.move(Move(ref=ref, to=S.developing)) == "developing"
    assert acts.move(Move(ref=ref, to=S.developing)) == "developing"  # a retry: no-op
    with pytest.raises(ApplicationError, match="cannot go from developing to done"):
        acts.move(Move(ref=ref, to=S.done))
    with sessions() as db:
        events = audit.events_for(db, tenant, f"workitem:{item}")
        assert [(e.actor_id, e.payload["to"]) for e in events] == [("orchestrator", "developing")]


def test_activities_never_cross_tenants(sessions, workitem) -> None:
    _, item = workitem("spec_confirmed")
    acts, _ = activities(sessions)
    stranger = Ref(workitem_id=item, tenant_id=uuid4())
    with pytest.raises(ApplicationError, match="no such Work Item"):
        acts.move(Move(ref=stranger, to=S.developing))


@pytest.mark.parametrize(
    ("complexity", "spec_type", "budget", "approval"),
    [
        (Complexity.S, "bug", "2", False),
        (Complexity.M, "change", "8", False),
        (Complexity.L, "feature", "25", True),
        (Complexity.L, "change", "25", False),
    ],
)
def test_triage_sets_the_budget_and_asks_for_scope_approval(
    sessions, workitem, complexity, spec_type, budget, approval
) -> None:
    spec = {
        "type": spec_type,
        "title": "t",
        "description": "d",
        "acceptance_criteria": [{"id": "AC1", "then": "x"}],
        **({"reproduction_steps": ["a"]} if spec_type == "bug" else {}),
    }
    tenant, item = workitem("spec_confirmed", spec)
    acts, _ = activities(sessions, complexity=complexity)
    triage = acts.triage(Ref(workitem_id=item, tenant_id=tenant))
    assert (triage.budget_usd, triage.needs_scope_approval) == (Decimal(budget), approval)
    with sessions() as db:
        row = db.get_one(WorkItemRow, item)
        assert row.classification is not None
        assert row.classification["complexity"] == complexity.value
        assert row.budget_usd == Decimal(budget)


def test_run_developer_books_the_run_and_passes_the_qa_report(sessions, workitem) -> None:
    tenant, item = workitem("developing")
    acts, dev = activities(sessions)
    report = QAReport(verdict="fail", failures=["the badge says 0"])
    outcome = acts.run_developer(
        DevInput(ref=Ref(workitem_id=item, tenant_id=tenant), qa_report=report)
    )
    assert (outcome.next_state, outcome.green, outcome.iterations) == (S.qa, True, 1)
    assert outcome.budget_left_usd == Decimal("1.75")
    [request] = dev.requests
    assert request.qa_report == report  # type: ignore[attr-defined]
    assert request.tests.paths == ["tests"]  # type: ignore[attr-defined]
    with sessions() as db:
        row = db.get_one(WorkItemRow, item)
        assert (row.state, row.spent_usd, row.pr_url) == (
            "developing",
            Decimal("0.25"),
            PUSHED.pr_url,
        )
        runs = db.scalars(select(AgentRunRow).where(AgentRunRow.workitem_id == item)).all()
        assert [r.outcome for r in runs] == ["pushed"]
        actions = [e.action for e in audit.events_for(db, tenant, f"workitem:{item}")]
        assert actions == ["developer.run_finished", "pr.opened"]


def test_run_developer_with_no_budget_escalates_without_running(sessions, workitem) -> None:
    tenant, item = workitem("developing")
    with sessions() as db:
        db.get_one(WorkItemRow, item).spent_usd = Decimal(2)
        db.commit()
    acts, dev = activities(sessions)
    outcome = acts.run_developer(DevInput(ref=Ref(workitem_id=item, tenant_id=tenant)))
    assert (outcome.outcome, outcome.next_state) == ("no_budget", S.escalated)
    assert dev.requests == []


def test_mark_pr_ready_goes_through_the_proxy_and_is_audited(sessions, workitem) -> None:
    tenant, item = workitem("qa")
    with sessions() as db:
        db.get_one(WorkItemRow, item).branch = f"ai/{item}"
        db.commit()
    acts, _ = activities(sessions)
    url = acts.mark_pr_ready(Ref(workitem_id=item, tenant_id=tenant))
    assert url.endswith("/pull/7")
    assert acts.proxy.ready == [("acme/shop", f"ai/{item}")]  # type: ignore[attr-defined]
    with sessions() as db:
        assert audit.events_for(db, tenant, f"workitem:{item}")[-1].action == "pr.marked_ready"


def _with_branch(sessions, item, preview_command: str | None) -> None:
    from sfai_api.db import Repository

    with sessions() as db:
        row = db.get_one(WorkItemRow, item)
        row.branch = f"ai/{item}"
        repo = db.scalars(select(Repository).where(Repository.tenant_id == row.tenant_id)).one()
        repo.preview_command = preview_command
        db.commit()


def test_deploy_preview_serves_the_branch_and_records_the_url(sessions, workitem) -> None:
    tenant, item = workitem("developing")
    _with_branch(sessions, item, "node server.mjs")
    acts, _ = activities(sessions)
    ref = Ref(workitem_id=item, tenant_id=tenant)
    assert acts.deploy_preview(ref) == f"http://sfai-preview-{item.hex}:8080"
    [(_, repo, branch, config)] = acts.previews.deployed  # type: ignore[attr-defined]
    assert (repo, branch, config.command) == ("acme/shop", f"ai/{item}", "node server.mjs")
    with sessions() as db:
        assert db.get_one(WorkItemRow, item).preview_url == (
            f"http://{item.hex}.preview.localhost:18090"
        )
    acts.remove_preview(ref)
    assert acts.previews.removed == [item]  # type: ignore[attr-defined]
    with sessions() as db:
        assert db.get_one(WorkItemRow, item).preview_url is None
        actions = [e.action for e in audit.events_for(db, tenant, f"workitem:{item}")]
        assert actions == ["preview.deployed", "preview.removed"]


def test_a_repository_without_a_preview_command_has_no_preview(sessions, workitem) -> None:
    tenant, item = workitem("developing")
    _with_branch(sessions, item, None)
    acts, _ = activities(sessions)
    assert acts.deploy_preview(Ref(workitem_id=item, tenant_id=tenant)) is None
    assert acts.previews.deployed == []  # type: ignore[attr-defined]


def test_run_qa_books_the_run_on_the_triaged_tier_and_records_the_verdict(
    sessions, workitem
) -> None:
    tenant, item = workitem("qa")
    with sessions() as db:
        row = db.get_one(WorkItemRow, item)
        row.iterations = 1
        row.classification = {"model_tier": "medium"}
        db.commit()
    acts, _ = activities(sessions)
    preview = f"http://sfai-preview-{item.hex}:8080"
    done = acts.run_qa(QAInput(ref=Ref(workitem_id=item, tenant_id=tenant), preview_url=preview))
    assert done.outcome == "reported"
    assert done.report is not None and done.report.verdict == "fail"
    assert done.budget_left_usd == Decimal("1.5")
    [request] = acts.qa.requests  # type: ignore[attr-defined]
    assert (request.tier, request.preview_url, request.iteration) == ("medium", preview, 1)
    # QA gets the Spec, the branch and the preview: no Developer summary or reasoning.
    assert not hasattr(request, "summary") and not hasattr(request, "qa_report")
    with sessions() as db:
        runs = db.scalars(select(AgentRunRow).where(AgentRunRow.workitem_id == item)).all()
        assert [(r.agent, r.outcome, r.model_tier) for r in runs] == [("qa", "reported", "medium")]
        assert db.get_one(WorkItemRow, item).spent_usd == Decimal("0.5")
        [event] = audit.events_for(db, tenant, f"workitem:{item}")
        assert (event.action, event.actor_id, event.payload["verdict"]) == (
            "qa.run_finished", "qa", "fail",
        )  # fmt: skip


def test_run_qa_with_no_budget_does_not_run(sessions, workitem) -> None:
    tenant, item = workitem("qa")
    with sessions() as db:
        db.get_one(WorkItemRow, item).spent_usd = Decimal(2)
        db.commit()
    acts, _ = activities(sessions)
    done = acts.run_qa(QAInput(ref=Ref(workitem_id=item, tenant_id=tenant)))
    assert (done.outcome, done.report) == ("no_budget", None)
    assert acts.qa.requests == []  # type: ignore[attr-defined]


def test_developer_and_qa_share_one_sandbox_slot(sessions) -> None:
    acts, _ = activities(sessions)
    assert acts.sandbox_slots.acquire(blocking=False)
    assert not acts.sandbox_slots.acquire(blocking=False)  # a second run would wait
    acts.sandbox_slots.release()


def test_inject_fault_runs_the_injector_and_is_audited(sessions, workitem) -> None:
    from sfai_orchestrator.types import Fault

    tenant, item = workitem("developing")
    with sessions() as db:
        db.get_one(WorkItemRow, item).branch = f"ai/{item}"
        db.commit()
    calls: list[tuple[object, ...]] = []

    def injector(*args: object) -> Fault:
        calls.append(args)
        return Fault(undone=["web/js/app.js"], commit="f00d")

    acts, _ = activities(sessions)
    acts.injector = injector
    fault = acts.inject_fault(Ref(workitem_id=item, tenant_id=tenant))
    assert fault.undone == ["web/js/app.js"]
    assert calls == [(item, "acme/shop", "main", ["tests"])]
    with sessions() as db:
        (event,) = audit.events_for(db, tenant, f"workitem:{item}")
    assert event.action == "demo.fault_injected"
    assert event.payload == {"undone": ["web/js/app.js"], "commit": "f00d"}


def test_a_worker_without_an_injector_refuses_the_fault(sessions, workitem) -> None:
    tenant, item = workitem("developing")
    acts, _ = activities(sessions)
    with pytest.raises(ApplicationError, match="no fault injector"):
        acts.inject_fault(Ref(workitem_id=item, tenant_id=tenant))
