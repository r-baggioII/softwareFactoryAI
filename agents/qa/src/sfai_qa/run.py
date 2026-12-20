"""One QA Agent run (spec §7.6, ADR 15).

Its own sandbox, like the Developer's, plus the internal preview network when there is a
preview. OpenCode writes tests for each acceptance criterion and drives a browser on the
preview through Playwright MCP. Then the runner, not the agent:

1. undoes every change but new files under the repository's test paths, and puts back the
   existing tests;
2. runs the whole suite;
3. reads the agent's report and decides the verdict (``report.verdict``);
4. pushes QA's new tests to the Work Item's branch through the Git proxy.
"""

import json
import secrets
import shlex
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit
from uuid import UUID

from opentelemetry import trace
from sfai_developer.git_proxy import GitProxy, ProxyRun
from sfai_developer.llm_keys import LiteLLM, VirtualKey
from sfai_developer.opencode import OpenCode, Turn
from sfai_developer.run import (
    BUDGET_ERRORS,
    OPENCODE_PORT,
    PROVIDER,
    _git_auth_env,
    _prepare_local_script,
    _prepare_script,
    mcp_servers,
    mcp_token,
    opencode_config,
    traceparent,
    uses_mcp,
    work_item_context,
)
from sfai_developer.sandbox import ExecResult, Sandbox, SandboxError
from sfai_developer.settings import Settings
from sfai_developer.testing import restore_tests, run_tests
from sfai_schemas import QAOutcome, QAResult, RunTier, Spec, TestConfig, TestSummary, Usage

from sfai_qa.prompt import build_qa_prompt
from sfai_qa.report import parse_said, verdict

tracer = trace.get_tracer("sfai.qa")
# Installed in the sandbox image with the repo's test dependencies (same Playwright).
MCP_CLI = "/opt/sfai/deps/node_modules/@playwright/mcp/cli.js"


@dataclass(frozen=True)
class QARequest:
    workitem_id: UUID
    tenant_id: UUID
    repo: str
    base_branch: str
    tests: TestConfig
    spec: Spec
    tier: RunTier
    budget_usd: Decimal
    trace_id: str
    iteration: int = 1
    # On the preview network; None: no preview, QA judges through tests only.
    preview_url: str | None = None
    timeout_s: int = 20 * 60
    # Evals: judge this local git repository; nothing is pushed.
    local_repo: Path | None = None
    # The `agent_runs` row the caller booked: the run's MCP token names it (ADR 17).
    run_id: UUID | None = None


class SandboxLike(Protocol):
    def start(self, env: dict[str, str], run_dir: Path) -> None: ...
    def connect(self, network: str) -> None: ...
    def exec(self, script: str, *, timeout: float = ..., check: bool = ...) -> ExecResult: ...
    def exec_detached(self, script: str) -> None: ...
    def ip(self) -> str: ...
    def logs(self, path: str) -> str: ...
    def remove(self) -> None: ...


SandboxFactory = Callable[[str, dict[str, str]], SandboxLike]
OpenCodeFactory = Callable[[str, str], OpenCode]


def qa_config(
    settings: Settings, tier: RunTier, parent: str, preview_url: str | None
) -> dict[str, Any]:
    """OpenCode's config: the Developer's, plus a browser that can open the preview only."""
    config = opencode_config(settings, [tier], parent)
    if preview_url:
        parts = urlsplit(preview_url)
        origin = f"{parts.scheme}://{parts.netloc}"
        config["mcp"] = {
            "playwright": {
                "type": "local",
                "command": [
                    "node", MCP_CLI, "--headless", "--isolated", "--browser", "chromium",
                    f"--allowed-origins={origin}", "--output-dir=/tmp/mcp",
                ],
                "enabled": True,
            }
        }  # fmt: skip
    return config


def _outside(paths: list[str]) -> str:
    """A pathspec for everything but the test paths."""
    return " ".join(["."] + [shlex.quote(f":(exclude){p}") for p in paths])


def keep_only_new_tests(sandbox: SandboxLike, paths: list[str], start: str) -> list[str]:
    """Undo commits and every change outside the test paths. Returns what was undone."""
    rev = shlex.quote(start)
    sandbox.exec(f"git reset --quiet --soft {rev} && git reset --quiet")  # no commits of its own
    spec = _outside(paths)
    changed = sandbox.exec(
        f"git status --porcelain=v1 --untracked-files=all -- {spec}", check=False
    ).out
    undone = sorted({line[3:].split(" -> ")[-1] for line in changed.splitlines() if line.strip()})
    if undone:
        sandbox.exec(f"git checkout --quiet {rev} -- {spec} && git clean -fdq -- {spec}")
    return undone


def new_test_files(sandbox: SandboxLike, paths: list[str]) -> list[str]:
    if not paths:
        return []
    quoted = " ".join(shlex.quote(p) for p in paths)
    out = sandbox.exec(f"git ls-files --others --exclude-standard -- {quoted}").out
    return sorted(line for line in out.splitlines() if line.strip())


class QAAgent:
    def __init__(
        self,
        settings: Settings,
        *,
        llm: LiteLLM,
        proxy: GitProxy | None,
        preview_network: str = "sfai_preview",
        sandbox_factory: SandboxFactory | None = None,
        opencode_factory: OpenCodeFactory | None = None,
    ) -> None:
        self.settings = settings
        self.llm = llm
        self.proxy = proxy
        self.preview_network = preview_network
        self.sandbox_factory = sandbox_factory or self._docker_sandbox
        self.opencode_factory = opencode_factory or (lambda url, pw: OpenCode(url, pw))

    def _docker_sandbox(self, name: str, labels: dict[str, str]) -> SandboxLike:
        s = self.settings
        return Sandbox(
            name,
            image=s.sandbox_image,
            network=s.sandbox_network,
            cpus=s.sandbox_cpus,
            memory=s.sandbox_memory,
            labels=labels,
        )

    def run(self, req: QARequest) -> QAResult:
        attributes: dict[str, str | int | bool] = {
            "workitem_id": str(req.workitem_id),
            "tenant_id": str(req.tenant_id),
            "agent": "qa",
            "iteration": req.iteration,
            "tier": req.tier,
            "preview": bool(req.preview_url),
        }
        with tracer.start_as_current_span(
            "qa.run", context=work_item_context(req.trace_id), attributes=attributes
        ) as span:
            result = self._run(req)
            span.set_attribute("outcome", result.outcome.value)
            if result.report:
                span.set_attribute("verdict", result.report.verdict)
            return result

    def _run(self, req: QARequest) -> QAResult:
        key: VirtualKey | None = None
        registered = False
        sandbox: SandboxLike | None = None
        run_dir = Path(tempfile.mkdtemp(prefix="sfai-qa-"))
        run_dir.chmod(0o755)
        usage = Usage()
        made: list[QAResult] = []

        def result(outcome: QAOutcome, **extra: Any) -> QAResult:
            made.append(QAResult(outcome=outcome, model_tier=req.tier, usage=usage, **extra))
            return made[-1]

        try:
            proxy_run: ProxyRun | None = None
            if req.local_repo is not None:
                subprocess.run(  # noqa: S603  # argument list, no shell
                    ["git", "-C", str(req.local_repo), "bundle", "create",  # noqa: S607
                     str(run_dir / "repo.bundle"), "--all"],
                    check=True, capture_output=True,
                )  # fmt: skip
                (run_dir / "repo.bundle").chmod(0o644)
                branch = f"ai/{req.workitem_id}"
            else:
                if self.proxy is None:
                    raise RuntimeError("a run without local_repo needs the Git proxy")
                proxy_run = self.proxy.register(req.workitem_id, req.repo, req.base_branch)
                registered = True
                branch = proxy_run.branch

            key = self.llm.create_key(
                alias=f"wi-{req.workitem_id}-qa-{req.iteration}-{secrets.token_hex(3)}",
                tiers=[req.tier],
                budget_usd=req.budget_usd,
                minutes=req.timeout_s // 60 + 15,
                metadata={
                    "workitem_id": str(req.workitem_id),
                    "tenant_id": str(req.tenant_id),
                    "agent": "qa",
                },
            )
            password = secrets.token_urlsafe(24)
            name = f"sfai-qa-{str(req.workitem_id)[:8]}-{req.iteration}-{secrets.token_hex(2)}"
            sandbox = self.sandbox_factory(
                name, {"sfai.workitem": str(req.workitem_id), "sfai.agent": "qa"}
            )
            with tracer.start_as_current_span("sandbox.prepare"):
                env = {
                    "SFAI_LLM_KEY": key.key,
                    "OPENCODE_CONFIG": "/work/run/opencode.json",
                    "OPENCODE_SERVER_PASSWORD": password,
                }
                if proxy_run is not None:
                    env |= _git_auth_env(proxy_run.token)
                if uses_mcp(self.settings, req):
                    env["SFAI_MCP_TOKEN"] = mcp_token(self.settings, req, "qa", req.timeout_s + 900)
                sandbox.start(env, run_dir)
                if req.preview_url:
                    sandbox.connect(self.preview_network)
                with tracer.start_as_current_span("opencode.session") as oc_span:
                    parent = traceparent(oc_span)
                config = qa_config(self.settings, req.tier, parent, req.preview_url)
                if uses_mcp(self.settings, req):
                    config.setdefault("mcp", {}).update(mcp_servers(self.settings, "qa"))
                (run_dir / "opencode.json").write_text(json.dumps(config, indent=2))
                if proxy_run is not None:
                    script = _prepare_script(proxy_run.clone_url, branch, req.tests.report)
                else:
                    script = _prepare_local_script(branch, req.tests.report)
                sandbox.exec(script, timeout=300)
                start = sandbox.exec("git rev-parse HEAD").out.strip() or "HEAD"
                sandbox.exec_detached(
                    f"exec opencode serve --port {OPENCODE_PORT} --hostname 0.0.0.0 "
                    "> /tmp/opencode.log 2>&1"
                )
                agent = self.opencode_factory(f"http://{sandbox.ip()}:{OPENCODE_PORT}", password)
                agent.wait_ready()

            with tracer.start_as_current_span("qa.session") as span:
                prompt = build_qa_prompt(
                    req.spec,
                    test_command=req.tests.command,
                    test_paths=req.tests.paths,
                    preview_url=req.preview_url,
                    tools=uses_mcp(self.settings, req),
                )
                span.set_attribute("langfuse.observation.input", prompt)
                session = agent.create_session(f"QA: {req.spec.title}")
                agent.prompt(session, prompt, provider=PROVIDER, model=req.tier)
                finished = agent.wait(session, timeout_s=req.timeout_s)
                turn: Turn = agent.turn(session)
                span.set_attribute("langfuse.observation.output", turn.text)
            usage = Usage(input_tokens=turn.input_tokens, output_tokens=turn.output_tokens)
            if not finished:
                return result(QAOutcome.timed_out, error="QA ran out of time")
            if any(token in e.lower() for e in turn.errors for token in BUDGET_ERRORS):
                return result(QAOutcome.budget_exceeded, error="; ".join(turn.errors))

            with tracer.start_as_current_span("qa.check") as span:
                reverted = keep_only_new_tests(sandbox, req.tests.paths, start)
                restore_tests(sandbox, req.tests.paths, start)
                added = new_test_files(sandbox, req.tests.paths)
                tests = run_tests(sandbox, req.tests, self.settings.test_timeout_s)
                span.set_attribute("added_tests", ", ".join(added))
                span.set_attribute("reverted", ", ".join(reverted))
                span.set_attribute("passed", tests.passed)
                span.set_attribute("failed", tests.failed)
            said = parse_said(turn.text)
            if said is None:
                return result(
                    QAOutcome.no_report,
                    tests=tests,
                    added_tests=added,
                    reverted=reverted,
                    error="; ".join(turn.errors) or "QA finished without a JSON report",
                )
            report = verdict(req.spec, said, tests)
            commits = self._push(req, sandbox, proxy_run, run_dir, added) if added else []
            return result(
                QAOutcome.reported,
                report=report,
                tests=tests,
                added_tests=added,
                reverted=reverted,
                commits=commits,
            )
        except Exception as exc:  # the run must always report and clean up
            trace.get_current_span().record_exception(exc)
            detail = str(exc)
            if sandbox is not None and isinstance(exc, (SandboxError, RuntimeError)):
                detail += "\n" + sandbox.logs("/tmp/opencode.log")[-1500:]  # noqa: S108
            return result(QAOutcome.error, error=detail[-3000:])
        finally:
            if sandbox is not None:
                sandbox.remove()
            if registered and self.proxy is not None:
                self.proxy.revoke(req.workitem_id)
            if key is not None:
                with suppress(Exception):
                    spent = self.llm.spend(key)
                    for r in made:
                        r.usage = r.usage.model_copy(update={"cost_usd": spent})
                self.llm.delete_key(key)
            shutil.rmtree(run_dir, ignore_errors=True)

    def _push(
        self,
        req: QARequest,
        sandbox: SandboxLike,
        proxy_run: ProxyRun | None,
        run_dir: Path,
        added: list[str],
    ) -> list[str]:
        """QA's tests join the branch (spec §11: test files only, same branch)."""
        if proxy_run is None:
            return []
        with tracer.start_as_current_span("git.push"):
            (run_dir / "qa-message").write_text(
                f"QA tests: {req.spec.title}\n\nWork Item: {req.workitem_id}\nQA Agent"
            )
            files = " ".join(shlex.quote(f) for f in added)
            sandbox.exec(f"git add -- {files} && git commit --quiet --file /work/run/qa-message")
            pushed = sandbox.exec(
                f"git push --quiet origin HEAD:refs/heads/{proxy_run.branch}",
                timeout=300,
                check=False,
            )
            if pushed.code:
                return []
            return sandbox.exec("git rev-list -1 HEAD").out.split()


def summary_line(result: QAResult) -> str:
    if result.report is None:
        return f"QA {result.outcome.value}: {result.error or ''}"[:300]
    tests = result.tests or TestSummary(passed=0, failed=0)
    return f"QA {result.report.verdict}: {tests.passed} passed, {tests.failed} failed"
