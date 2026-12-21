"""One workflow per Work Item: the state machine of spec §9 (ADR 13).

Workflow code is replayed from history, so it only decides: every read, write or call is an
activity. The QA Agent gives the verdict (ADR 15), or a person when `qa="human"`.
"""

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from sfai_schemas import (
        WORKFLOW,
        HumanAction,
        QAReport,
        Signal,
        WorkflowInput,
        WorkItemState,
    )

    from sfai_orchestrator.types import (
        DevInput,
        DevOutcome,
        Fault,
        Move,
        QADone,
        QAInput,
        Ref,
        Triage,
    )

S = WorkItemState
QUICK_TIMEOUT = timedelta(minutes=2)
QUICK_RETRY = RetryPolicy(maximum_attempts=5, maximum_interval=timedelta(seconds=30))
# The agent activities heartbeat on every A2A poll (ADR 16): a dead worker shows in minutes.
AGENT_HEARTBEAT = timedelta(minutes=2)


@workflow.defn(name=WORKFLOW)
class WorkItemWorkflow:
    def __init__(self) -> None:
        self.state = S.spec_confirmed
        self.scope_approved = False
        self.verdict: QAReport | None = None
        self.changes: HumanAction | None = None
        self.is_merged = False
        self.is_accepted = False
        self.cancelled: HumanAction | None = None
        self.ref: Ref | None = None
        self.preview: str | None = None  # its URL on the preview network, for QA
        self.fault_injected = False  # the demo's fault (ADR 18) happens once

    # Signals: people and (from slice 4) the QA Agent.
    @workflow.signal(name=Signal.APPROVE_SCOPE)
    def approve_scope(self, action: HumanAction) -> None:
        self.scope_approved = True

    @workflow.signal(name=Signal.QA_VERDICT)
    def qa_verdict(self, report: QAReport) -> None:
        if self.state is S.qa:
            self.verdict = report

    @workflow.signal(name=Signal.REQUEST_CHANGES)
    def request_changes(self, action: HumanAction) -> None:
        if self.state is S.pr_ready:
            self.changes = action

    @workflow.signal(name=Signal.MERGED)
    def merged(self, action: HumanAction) -> None:
        if self.state is S.pr_ready:
            self.is_merged = True

    @workflow.signal(name=Signal.ACCEPTED)
    def accepted(self, action: HumanAction) -> None:
        if self.state is S.merged:
            self.is_accepted = True

    @workflow.signal(name=Signal.CANCEL)
    def cancel(self, action: HumanAction) -> None:
        if self.state not in (S.merged, S.accepted, S.done):
            self.cancelled = action

    @workflow.query(name="state")
    def current_state(self) -> str:
        return self.state.value

    async def _move(self, to: WorkItemState, reason: str = "") -> str:
        assert self.ref is not None  # noqa: S101  # set first thing in run
        await workflow.execute_activity(
            "move",
            Move(ref=self.ref, to=to, reason=reason),
            result_type=str,
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )
        self.state = to
        return to.value

    async def _stop_if_cancelled(self) -> str | None:
        if self.cancelled is None:
            return None
        return await self._move(S.cancelled, f"cancelled by {self.cancelled.by}")

    @workflow.run
    async def run(self, start: WorkflowInput) -> str:
        self.ref = Ref(workitem_id=start.workitem_id, tenant_id=start.tenant_id)
        try:
            return await self._run(start)
        finally:
            # The preview ends with the workflow, however it ends (ADR 14).
            await workflow.execute_activity(
                "remove_preview", self.ref, start_to_close_timeout=QUICK_TIMEOUT,
                retry_policy=QUICK_RETRY,
            )  # fmt: skip

    async def _run(self, start: WorkflowInput) -> str:
        assert self.ref is not None  # noqa: S101  # set by run
        try:
            triage = await workflow.execute_activity(
                "triage",
                self.ref,
                result_type=Triage,
                start_to_close_timeout=QUICK_TIMEOUT,
                retry_policy=QUICK_RETRY,
            )
        except ActivityError as exc:
            return await self._move(S.failed, f"triage failed: {exc.cause or exc}")

        if triage.needs_scope_approval:
            await self._move(S.awaiting_scope_approval, "a large feature needs a factory_dev")
            await workflow.wait_condition(lambda: self.scope_approved or bool(self.cancelled))
            if stopped := await self._stop_if_cancelled():
                return stopped

        feedback: QAReport | None = None
        while True:
            if stopped := await self._stop_if_cancelled():
                return stopped
            await self._move(S.developing)
            try:
                dev = await workflow.execute_activity(
                    "run_developer",
                    DevInput(ref=self.ref, qa_report=feedback, tier=start.tier),
                    result_type=DevOutcome,
                    start_to_close_timeout=timedelta(seconds=start.developer_timeout_s),
                    heartbeat_timeout=AGENT_HEARTBEAT,
                    retry_policy=RetryPolicy(maximum_attempts=1),  # a run costs money
                )
            except ActivityError as exc:
                return await self._move(S.failed, f"the Developer run failed: {exc.cause or exc}")
            if stopped := await self._stop_if_cancelled():
                return stopped
            if dev.next_state is not S.qa:
                return await self._move(dev.next_state, dev.error or f"developer: {dev.outcome}")
            if start.demo_fault and not self.fault_injected:
                self.fault_injected = True  # once: the next iteration must fix it
                try:
                    await workflow.execute_activity(
                        "inject_fault", self.ref, result_type=Fault,
                        start_to_close_timeout=timedelta(minutes=10),
                        retry_policy=RetryPolicy(maximum_attempts=2),
                    )  # fmt: skip
                except ActivityError as exc:
                    return await self._move(
                        S.failed, f"the demo's fault failed: {exc.cause or exc}"
                    )

            try:
                # The QA Agent tests this preview from slice 4; people can use it now.
                self.preview = await workflow.execute_activity(
                    "deploy_preview", self.ref, start_to_close_timeout=timedelta(minutes=5),
                    retry_policy=RetryPolicy(maximum_attempts=3),
                )  # fmt: skip
            except ActivityError as exc:
                return await self._move(S.escalated, f"the preview failed: {exc.cause or exc}")
            await self._move(S.qa)
            report = await self._qa(start)
            if isinstance(report, str):  # stopped: cancelled, or QA could not judge
                return report
            if report.verdict == "fail":
                if out_of := self._caps(dev, start.max_iterations):
                    return await self._move(S.escalated, f"QA failed and {out_of}")
                feedback = report
                continue

            await workflow.execute_activity(
                "mark_pr_ready",
                self.ref,
                result_type=str,
                start_to_close_timeout=QUICK_TIMEOUT,
                retry_policy=QUICK_RETRY,
            )
            await self._move(S.pr_ready)
            self.changes = None
            await workflow.wait_condition(
                lambda: bool(self.changes) or self.is_merged or bool(self.cancelled)
            )
            if stopped := await self._stop_if_cancelled():
                return stopped
            if self.changes is not None:
                await self._move(S.changes_requested, f"requested by {self.changes.by}")
                if out_of := self._caps(dev, start.max_iterations):
                    return await self._move(S.escalated, f"changes requested and {out_of}")
                feedback = QAReport(verdict="fail", failures=[self.changes.note], source="human")
                continue
            break

        await self._move(S.merged)
        await workflow.wait_condition(lambda: self.is_accepted)
        await self._move(S.accepted)
        return await self._move(S.done)

    async def _qa(self, start: WorkflowInput) -> QAReport | str:
        """The verdict: from the QA Agent, or from a person when the workflow says so."""
        self.verdict = None
        if start.qa == "human":
            await workflow.wait_condition(lambda: bool(self.verdict) or bool(self.cancelled))
            if stopped := await self._stop_if_cancelled():
                return stopped
            assert self.verdict is not None  # noqa: S101  # the condition above
            return self.verdict
        assert self.ref is not None  # noqa: S101  # set by run
        try:
            done = await workflow.execute_activity(
                "run_qa",
                QAInput(
                    ref=self.ref,
                    preview_url=self.preview,
                    timeout_s=start.qa_timeout_s,
                    tier=start.tier,
                ),
                result_type=QADone,
                start_to_close_timeout=timedelta(seconds=start.qa_timeout_s + 600),
                heartbeat_timeout=AGENT_HEARTBEAT,
                retry_policy=RetryPolicy(maximum_attempts=1),  # a run costs money
            )
        except ActivityError as exc:
            return await self._move(S.failed, f"the QA run failed: {exc.cause or exc}")
        if stopped := await self._stop_if_cancelled():
            return stopped
        if done.report is None:
            # QA could not judge (no report, timeout, no budget): a person decides.
            return await self._move(S.escalated, f"QA {done.outcome}: {done.error or ''}"[:500])
        report: QAReport = done.report
        return report

    @staticmethod
    def _caps(dev: DevOutcome, max_iterations: int) -> str | None:
        """Spec §9: a fail goes back to the Developer only within N iterations and budget."""
        if dev.iterations >= max_iterations:
            return f"{dev.iterations} of {max_iterations} iterations are used"
        if dev.budget_left_usd <= 0:
            return "the budget is spent"
        return None
