"""One Developer Agent run: sandbox, OpenCode, tests, push through the Git proxy, draft PR."""

import base64
import json
import secrets
import shutil
import tempfile
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from opentelemetry import trace
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags
from sfai_schemas import DeveloperResult, RunOutcome, RunTier, Spec, TestSummary, Usage

from sfai_developer.git_proxy import GitProxy
from sfai_developer.llm_keys import LiteLLM, VirtualKey
from sfai_developer.opencode import OpenCode
from sfai_developer.pr import pr_body, pr_title
from sfai_developer.prompt import build_prompt
from sfai_developer.sandbox import ExecResult, Sandbox, SandboxError
from sfai_developer.settings import Settings
from sfai_developer.testing import run_playwright

tracer = trace.get_tracer("sfai.developer")
PROVIDER = "sfai"
OPENCODE_PORT = 4096
DEPS = "/opt/sfai/deps/node_modules"
BUDGET_ERRORS = ("budget has been exceeded", "exceededbudget", "max_budget")


@dataclass(frozen=True)
class RunRequest:
    workitem_id: UUID
    tenant_id: UUID
    repo: str
    base_branch: str
    test_command: str
    spec: Spec
    tier: RunTier
    budget_usd: Decimal
    trace_id: str
    iteration: int = 1


class SandboxLike(Protocol):
    def start(self, env: dict[str, str], run_dir: Path) -> None: ...
    def exec(self, script: str, *, timeout: float = ..., check: bool = ...) -> ExecResult: ...
    def exec_detached(self, script: str) -> None: ...
    def ip(self) -> str: ...
    def logs(self, path: str) -> str: ...
    def remove(self) -> None: ...


SandboxFactory = Callable[[str, dict[str, str]], SandboxLike]
OpenCodeFactory = Callable[[str, str], OpenCode]


def traceparent(span: trace.Span) -> str:
    ctx = span.get_span_context()
    return f"00-{ctx.trace_id:032x}-{ctx.span_id:016x}-01"


def work_item_context(trace_id: str) -> Any:
    """Parent for the run's spans, so they join the Work Item's trace (ADR 5)."""
    parent = SpanContext(
        trace_id=int(trace_id, 16),
        span_id=secrets.randbits(64) or 1,
        is_remote=True,
        trace_flags=TraceFlags(TraceFlags.SAMPLED),
    )
    return trace.set_span_in_context(NonRecordingSpan(parent))


def opencode_config(settings: Settings, tier: str, parent: str) -> dict[str, Any]:
    """Holds no secret: the key comes from the sandbox's environment."""
    return {
        "$schema": "https://opencode.ai/config.json",
        "autoupdate": False,
        "share": "disabled",
        "snapshot": False,
        "model": f"{PROVIDER}/{tier}",
        "small_model": f"{PROVIDER}/{tier}",
        "enabled_providers": [PROVIDER],
        "provider": {
            PROVIDER: {
                "npm": "@ai-sdk/openai-compatible",
                "name": "SFAI LLM gateway",
                "options": {
                    "baseURL": settings.sandbox_llm_url,
                    "apiKey": "{env:SFAI_LLM_KEY}",
                    # LiteLLM continues this trace, so model calls join the Work Item's.
                    "headers": {"traceparent": parent},
                },
                "models": {
                    tier: {
                        "name": tier,
                        "tool_call": True,
                        "limit": {"context": 200000, "output": 16000},
                    }
                },
            }
        },
        "permission": {
            "*": "allow",
            "webfetch": "deny",
            "websearch": "deny",
            "external_directory": "deny",
            "question": "deny",
        },
    }


def _git_auth_env(token: str) -> dict[str, str]:
    basic = base64.b64encode(f"x:{token}".encode()).decode()
    return {
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.extraHeader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
    }


def _prepare_script(clone_url: str, branch: str) -> str:
    return f"""set -e
git clone --quiet {clone_url} /work/repo
cd /work/repo
if git rev-parse --verify --quiet origin/{branch} >/dev/null; then
  git checkout --quiet -b {branch} origin/{branch}
else
  git checkout --quiet -b {branch}
fi
git config user.name "SFAI Developer Agent"
git config user.email "developer-agent@sfai.invalid"
ln -s {DEPS} node_modules
printf 'node_modules\\ntest-results/\\nplaywright-report/\\n' >> .git/info/exclude
"""


class Developer:
    def __init__(
        self,
        settings: Settings,
        *,
        llm: LiteLLM,
        proxy: GitProxy,
        blocked: list[str],
        sandbox_factory: SandboxFactory | None = None,
        opencode_factory: OpenCodeFactory | None = None,
    ):
        self.settings = settings
        self.llm = llm
        self.proxy = proxy
        self.blocked = blocked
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

    def run(self, req: RunRequest) -> DeveloperResult:
        attributes: dict[str, str | int] = {
            "workitem_id": str(req.workitem_id),
            "tenant_id": str(req.tenant_id),
            "agent": "developer",
            "iteration": req.iteration,
            "model_tier": req.tier,
            "langfuse.observation.input": build_prompt(
                req.spec, test_command=req.test_command, blocked=self.blocked
            ),
        }
        with tracer.start_as_current_span(
            "developer.run", context=work_item_context(req.trace_id), attributes=attributes
        ) as span:
            result = self._run(req)
            span.set_attribute("outcome", result.outcome.value)
            span.set_attribute("cost_usd", float(result.usage.cost_usd))
            span.set_attribute("langfuse.observation.output", result.model_dump_json())
            return result

    def _run(self, req: RunRequest) -> DeveloperResult:
        key: VirtualKey | None = None
        registered = False
        sandbox: SandboxLike | None = None
        run_dir = Path(tempfile.mkdtemp(prefix="sfai-run-"))
        run_dir.chmod(0o755)
        usage = Usage()
        tests: TestSummary | None = None
        summary = ""

        made: list[DeveloperResult] = []

        def result(outcome: RunOutcome, **extra: Any) -> DeveloperResult:
            made.append(
                DeveloperResult(
                    outcome=outcome,
                    model_tier=req.tier,
                    usage=usage,
                    tests=tests,
                    summary=summary,
                    **extra,
                )
            )
            return made[-1]

        try:
            key = self.llm.create_key(
                alias=f"wi-{req.workitem_id}-dev-{req.iteration}-{secrets.token_hex(3)}",
                tier=req.tier,
                budget_usd=req.budget_usd,
                minutes=self.settings.run_timeout_s // 60 + 30,
                metadata={
                    "workitem_id": str(req.workitem_id),
                    "tenant_id": str(req.tenant_id),
                    "agent": "developer",
                },
            )
            proxy_run = self.proxy.register(req.workitem_id, req.repo, req.base_branch)
            registered = True
            password = secrets.token_urlsafe(24)
            name = f"sfai-dev-{str(req.workitem_id)[:8]}-{req.iteration}-{secrets.token_hex(2)}"
            sandbox = self.sandbox_factory(
                name, {"sfai.workitem": str(req.workitem_id), "sfai.agent": "developer"}
            )
            with tracer.start_as_current_span("sandbox.prepare"):
                sandbox.start(
                    {
                        "SFAI_LLM_KEY": key.key,
                        "OPENCODE_CONFIG": "/work/run/opencode.json",
                        "OPENCODE_SERVER_PASSWORD": password,
                        **_git_auth_env(proxy_run.token),
                    },
                    run_dir,
                )
                with tracer.start_as_current_span("opencode.session") as oc_span:
                    parent = traceparent(oc_span)
                (run_dir / "opencode.json").write_text(
                    json.dumps(opencode_config(self.settings, req.tier, parent), indent=2)
                )
                sandbox.exec(_prepare_script(proxy_run.clone_url, proxy_run.branch), timeout=300)
                sandbox.exec_detached(
                    f"exec opencode serve --port {OPENCODE_PORT} --hostname 0.0.0.0 "
                    "> /tmp/opencode.log 2>&1"
                )
                agent = self.opencode_factory(f"http://{sandbox.ip()}:{OPENCODE_PORT}", password)
                agent.wait_ready()

            with tracer.start_as_current_span("opencode.prompt") as prompt_span:
                session = agent.create_session(req.spec.title)
                prompt = build_prompt(req.spec, test_command=req.test_command, blocked=self.blocked)
                agent.prompt(session, prompt, provider=PROVIDER, model=req.tier)
                finished = agent.wait(session, timeout_s=self.settings.run_timeout_s)
                turn = agent.turn(session)
                summary = turn.text
                prompt_span.set_attribute("langfuse.observation.output", summary)
            usage = Usage(
                input_tokens=turn.input_tokens,
                output_tokens=turn.output_tokens,
                cost_usd=self.llm.spend(key),
            )
            if not finished:
                return result(RunOutcome.timed_out, error="the agent ran out of time")
            if any(token in e.lower() for e in turn.errors for token in BUDGET_ERRORS):
                return result(RunOutcome.budget_exceeded, error="; ".join(turn.errors))

            if not sandbox.exec("git status --porcelain").out.strip():
                error = "; ".join(turn.errors) or None
                return result(RunOutcome.error if error else RunOutcome.no_changes, error=error)

            with tracer.start_as_current_span("tests.run") as test_span:
                tests = run_playwright(sandbox, req.test_command, self.settings.test_timeout_s)
                test_span.set_attribute("passed", tests.passed)
                test_span.set_attribute("failed", tests.failed)

            with tracer.start_as_current_span("git.push"):
                message = (
                    f"{req.spec.title}\n\nWork Item: {req.workitem_id}\n"
                    f"Developer Agent, tier {req.tier}"
                )
                (run_dir / "commit-message").write_text(message)
                sandbox.exec("git add --all && git commit --quiet --file /work/run/commit-message")
                pushed = sandbox.exec(
                    f"git push --quiet origin HEAD:refs/heads/{proxy_run.branch}",
                    timeout=300,
                    check=False,
                )
                if pushed.code:
                    return result(RunOutcome.rejected, error=(pushed.err or pushed.out)[-2000:])
                changed = sandbox.exec(
                    f"git diff --name-only {proxy_run.base_sha} HEAD"
                ).out.split()
                commits = sandbox.exec(f"git rev-list {proxy_run.base_sha}..HEAD").out.split()

            with tracer.start_as_current_span("pr.open"):
                pr_url = self.proxy.open_draft_pr(
                    req.workitem_id,
                    pr_title(req.spec),
                    pr_body(
                        spec=req.spec,
                        workitem_id=str(req.workitem_id),
                        summary=summary,
                        tests=tests,
                        tier=req.tier,
                        cost=usage.cost_usd,
                        trace_url=f"{self.settings.langfuse_public_url}/traces/{req.trace_id}",
                        changed_files=changed,
                    ),
                )
            return result(
                RunOutcome.pushed,
                branch=proxy_run.branch,
                commits=commits,
                pr_url=pr_url,
                changed_files=changed,
            )
        except Exception as exc:  # the run must always report and clean up
            trace.get_current_span().record_exception(exc)
            detail = str(exc)
            if sandbox is not None and isinstance(exc, (SandboxError, RuntimeError)):
                log = sandbox.logs("/tmp/opencode.log")  # noqa: S108  # inside the sandbox
                detail += "\n" + log[-1500:]
            return result(RunOutcome.error, error=detail[-3000:])
        except KeyboardInterrupt:  # Ctrl-C cancels the run; it is still cleaned up and recorded
            return result(RunOutcome.error, error="interrupted by the operator")
        finally:
            if sandbox is not None:
                sandbox.remove()
            if registered:
                self.proxy.revoke(req.workitem_id)
            if key is not None:
                # Read the spend last: it covers every call, even when the run failed.
                with suppress(Exception):
                    spent = self.llm.spend(key)
                    for r in made:
                        r.usage = r.usage.model_copy(update={"cost_usd": spent})
                self.llm.delete_key(key)
            shutil.rmtree(run_dir, ignore_errors=True)
