"""One Developer Agent run (spec §7.5): Expander, Classifier, OpenCode in a sandbox, tests,
a cascade to the next tier on failure, then a draft PR through the Git proxy.

Without an Expander, a Classifier and the cascade, the same run is the M1 baseline: plain
OpenCode on a fixed tier. The evals compare the two (M2). In eval runs the code comes from a
local repository and the change comes back as a patch: nothing is pushed.
"""

import base64
import json
import secrets
import shlex
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit
from uuid import UUID

from opentelemetry import trace
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags
from sfai_api.run_tokens import mint
from sfai_schemas import (
    MCP_TOOLS,
    Attempt,
    Classification,
    ContextPack,
    DeveloperResult,
    McpAgent,
    QAReport,
    RunClaims,
    RunOutcome,
    RunTier,
    Spec,
    TestConfig,
    TestSummary,
    Usage,
)

from sfai_developer.git_proxy import GitProxy, ProxyRun
from sfai_developer.llm_keys import LiteLLM, VirtualKey
from sfai_developer.opencode import OpenCode, Turn
from sfai_developer.pr import pr_body, pr_title
from sfai_developer.prompt import build_prompt
from sfai_developer.sandbox import ExecResult, Sandbox, SandboxError
from sfai_developer.settings import Settings
from sfai_developer.testing import restore_tests, run_tests

tracer = trace.get_tracer("sfai.developer")
PROVIDER = "sfai"
OPENCODE_PORT = 4096
DEPS = "/opt/sfai/deps/node_modules"
BUDGET_ERRORS = ("budget has been exceeded", "exceededbudget", "max_budget")
NEXT_TIER: dict[str, RunTier] = {"small": "medium", "medium": "frontier"}
TIER_ORDER: list[RunTier] = ["small", "medium", "frontier"]


class ExpanderLike(Protocol):
    def expand(self, tenant_id: UUID, repo: str, root: Path, spec: Spec) -> ContextPack: ...


class ClassifierLike(Protocol):
    def classify(self, spec: Spec, pack: ContextPack | None = None) -> Classification: ...


@dataclass(frozen=True)
class RunRequest:
    workitem_id: UUID
    tenant_id: UUID
    repo: str
    base_branch: str
    tests: TestConfig
    spec: Spec
    budget_usd: Decimal
    trace_id: str
    # None: the Classifier picks it (or `small` without a Classifier).
    tier: RunTier | None = None
    iteration: int = 1
    expand: bool = True
    classify: bool = True
    cascade: bool = True
    # The highest tier the run may use, whatever the Classifier says (evals, quotas).
    max_tier: RunTier | None = None
    # Evals: start from this local git repository and return a patch instead of pushing.
    local_repo: Path | None = None
    # A later iteration: what QA (or a reviewer) found wrong with the previous one.
    qa_report: QAReport | None = None
    # The `agent_runs` row the caller booked: the run's MCP token names it (ADR 17).
    run_id: UUID | None = None


@dataclass
class Plan:
    """What the platform decided before the sandbox starts."""

    tiers: list[RunTier]
    pack: ContextPack | None = None
    classification: Classification | None = None
    notes: list[str] = field(default_factory=list)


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


def opencode_config(settings: Settings, tiers: list[RunTier], parent: str) -> dict[str, Any]:
    """Holds no secret: the key comes from the sandbox's environment."""
    return {
        "$schema": "https://opencode.ai/config.json",
        "autoupdate": False,
        "share": "disabled",
        "snapshot": False,
        "model": f"{PROVIDER}/{tiers[0]}",
        "small_model": f"{PROVIDER}/{tiers[0]}",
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
                    for tier in tiers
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


class RunIds(Protocol):
    @property
    def workitem_id(self) -> UUID: ...
    @property
    def tenant_id(self) -> UUID: ...
    @property
    def repo(self) -> str: ...
    @property
    def run_id(self) -> UUID | None: ...
    @property
    def local_repo(self) -> Path | None: ...


def uses_mcp(settings: Settings, req: RunIds) -> bool:
    """A booked run on a real Work Item gets the MCP servers; evals and unbooked runs do not."""
    return bool(settings.mcp_token_secret and req.run_id is not None and req.local_repo is None)


def mcp_servers(settings: Settings, agent: McpAgent) -> dict[str, Any]:
    """OpenCode's remote MCP servers for this agent (spec §7.7); the token is in the env."""
    base = settings.sandbox_mcp_url.rstrip("/")
    return {
        name: {
            "type": "remote",
            "url": f"{base}/{name}/mcp",
            "headers": {"Authorization": "Bearer {env:SFAI_MCP_TOKEN}"},
            "enabled": True,
        }
        for name in MCP_TOOLS[agent]
    }


def mcp_token(settings: Settings, req: RunIds, agent: McpAgent, ttl_s: int) -> str:
    """Signed here, on the platform side; the sandbox only carries it (ADR 17)."""
    if settings.mcp_token_secret is None or req.run_id is None:
        raise ValueError("an MCP token needs the secret and a booked run")
    claims = RunClaims(run_id=req.run_id, workitem_id=req.workitem_id,
                       tenant_id=req.tenant_id, repo=req.repo, agent=agent)  # fmt: skip
    return mint(claims, settings.mcp_token_secret.get_secret_value(), ttl_s)


def _basic(token: str) -> str:
    return base64.b64encode(f"x:{token}".encode()).decode()


def _git_auth_env(token: str) -> dict[str, str]:
    return {
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.extraHeader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {_basic(token)}",
    }


def _setup_repo(branch: str, report: str) -> str:
    """Check out the run's branch. The test report and installed packages stay out of commits."""
    return f"""cd /work/repo
if git rev-parse --verify --quiet origin/{branch} >/dev/null; then
  git checkout --quiet -b {branch} origin/{branch}
else
  git checkout --quiet -b {branch}
fi
git config user.name "SFAI Developer Agent"
git config user.email "developer-agent@sfai.invalid"
if [ -d {DEPS} ]; then
  ln -s {DEPS} node_modules
  printf 'node_modules\\ntest-results/\\nplaywright-report/\\n' >> .git/info/exclude
fi
printf '%s\\n' {shlex.quote("/" + report)} >> .git/info/exclude
"""


def _prepare_script(clone_url: str, branch: str, report: str) -> str:
    return f"set -e\ngit clone --quiet {clone_url} /work/repo\n" + _setup_repo(branch, report)


def _prepare_local_script(branch: str, report: str) -> str:
    clone = "set -e\ngit clone --quiet /work/run/repo.bundle /work/repo\n"
    return clone + _setup_repo(branch, report)


RESET = "git reset --quiet --hard && git clean --quiet -fd"


def _host_checkout(settings: Settings, run: ProxyRun, base_branch: str, dest: Path) -> None:
    """The platform's own copy of the base branch, for the Expander. Read-only use."""
    path = urlsplit(run.clone_url).path
    subprocess.run(  # noqa: S603  # argument list, no shell
        [  # noqa: S607
            "git", "-c", f"http.extraHeader=Authorization: Basic {_basic(run.token)}",
            "clone", "--quiet", "--depth", "1", "--branch", base_branch,
            settings.git_proxy_url.rstrip("/") + path, str(dest),
        ],
        check=True,
        capture_output=True,
        timeout=300,
    )  # fmt: skip


class Developer:
    def __init__(
        self,
        settings: Settings,
        *,
        llm: LiteLLM,
        proxy: GitProxy | None,
        blocked: list[str],
        expander: ExpanderLike | None = None,
        classifier: ClassifierLike | None = None,
        sandbox_factory: SandboxFactory | None = None,
        opencode_factory: OpenCodeFactory | None = None,
    ):
        self.settings = settings
        self.llm = llm
        self.proxy = proxy
        self.blocked = blocked
        self.expander = expander
        self.classifier = classifier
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
        attributes: dict[str, str | int | bool] = {
            "workitem_id": str(req.workitem_id),
            "tenant_id": str(req.tenant_id),
            "agent": "developer",
            "iteration": req.iteration,
            "requested_tier": req.tier or "auto",
            "pipeline.expand": req.expand,
            "pipeline.classify": req.classify,
            "pipeline.cascade": req.cascade,
        }
        with tracer.start_as_current_span(
            "developer.run", context=work_item_context(req.trace_id), attributes=attributes
        ) as span:
            result = self._run(req)
            span.set_attribute("outcome", result.outcome.value)
            span.set_attribute("model_tier", result.model_tier)
            span.set_attribute("attempts", len(result.attempts))
            span.set_attribute("cost_usd", float(result.usage.cost_usd))
            span.set_attribute(
                "langfuse.observation.output", result.model_dump_json(exclude={"patch"})
            )
            return result

    def plan(self, req: RunRequest, checkout: Path | None) -> Plan:
        """Expander and Classifier. Either may fail: the run goes on without it."""
        plan = Plan(tiers=[])
        if req.expand and self.expander is not None and checkout is not None:
            try:
                plan.pack = self.expander.expand(req.tenant_id, req.repo, checkout, req.spec)
            except Exception as exc:  # context is an aid, not a requirement
                trace.get_current_span().record_exception(exc)
                plan.notes.append(f"expander failed: {exc}")
        tier: RunTier = req.tier or "small"
        if req.classify and self.classifier is not None:
            plan.classification = self.classifier.classify(req.spec, plan.pack)
            if req.tier is None:
                tier = plan.classification.model_tier
        if req.max_tier is not None and tier in TIER_ORDER:
            cap = TIER_ORDER.index(req.max_tier)
            if TIER_ORDER.index(tier) > cap:
                plan.notes.append(f"tier {tier} capped at {req.max_tier}")
                tier = req.max_tier
        plan.tiers = [tier]
        nxt = NEXT_TIER.get(tier)
        capped = (
            req.max_tier is not None
            and nxt is not None
            and TIER_ORDER.index(nxt) > TIER_ORDER.index(req.max_tier)
        )
        if req.cascade and nxt is not None and not capped:
            plan.tiers.append(nxt)
        return plan

    def _run(self, req: RunRequest) -> DeveloperResult:
        key: VirtualKey | None = None
        registered = False
        sandbox: SandboxLike | None = None
        run_dir = Path(tempfile.mkdtemp(prefix="sfai-run-"))
        run_dir.chmod(0o755)
        work = Path(tempfile.mkdtemp(prefix="sfai-checkout-"))
        plan = Plan(tiers=[req.tier or "small"])
        attempts: list[Attempt] = []
        tests: TestSummary | None = None
        summary = ""
        made: list[DeveloperResult] = []

        def result(outcome: RunOutcome, **extra: Any) -> DeveloperResult:
            usage = Usage(
                input_tokens=sum(a.usage.input_tokens for a in attempts),
                output_tokens=sum(a.usage.output_tokens for a in attempts),
            )
            made.append(
                DeveloperResult(
                    outcome=outcome,
                    model_tier=attempts[-1].tier if attempts else plan.tiers[0],
                    usage=usage,
                    tests=tests,
                    summary=summary,
                    classification=plan.classification,
                    attempts=attempts,
                    context_files=plan.pack.paths if plan.pack else [],
                    **extra,
                )
            )
            return made[-1]

        try:
            proxy_run: ProxyRun | None = None
            if req.local_repo is not None:
                checkout: Path | None = req.local_repo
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
                checkout = None
                if req.expand and self.expander is not None:
                    checkout = work / "repo"
                    with suppress(subprocess.SubprocessError):
                        _host_checkout(self.settings, proxy_run, req.base_branch, checkout)

            with tracer.start_as_current_span("developer.plan") as plan_span:
                plan = self.plan(req, checkout if checkout and checkout.exists() else None)
                plan_span.set_attribute("tiers", ", ".join(plan.tiers))
                if plan.pack:
                    plan_span.set_attribute("context_files", ", ".join(plan.pack.paths))

            key = self.llm.create_key(
                alias=f"wi-{req.workitem_id}-dev-{req.iteration}-{secrets.token_hex(3)}",
                tiers=list(plan.tiers),
                budget_usd=req.budget_usd,
                minutes=len(plan.tiers) * self.settings.run_timeout_s // 60 + 30,
                metadata={
                    "workitem_id": str(req.workitem_id),
                    "tenant_id": str(req.tenant_id),
                    "agent": "developer",
                },
            )
            password = secrets.token_urlsafe(24)
            name = f"sfai-dev-{str(req.workitem_id)[:8]}-{req.iteration}-{secrets.token_hex(2)}"
            sandbox = self.sandbox_factory(
                name, {"sfai.workitem": str(req.workitem_id), "sfai.agent": "developer"}
            )
            with tracer.start_as_current_span("sandbox.prepare"):
                env = {
                    "SFAI_LLM_KEY": key.key,
                    "OPENCODE_CONFIG": "/work/run/opencode.json",
                    "OPENCODE_SERVER_PASSWORD": password,
                }
                if proxy_run is not None:
                    env |= _git_auth_env(proxy_run.token)
                minutes = len(plan.tiers) * self.settings.run_timeout_s // 60 + 30
                if uses_mcp(self.settings, req):
                    env["SFAI_MCP_TOKEN"] = mcp_token(self.settings, req, "developer", minutes * 60)
                sandbox.start(env, run_dir)
                with tracer.start_as_current_span("opencode.session") as oc_span:
                    parent = traceparent(oc_span)
                config = opencode_config(self.settings, plan.tiers, parent)
                if uses_mcp(self.settings, req):
                    config["mcp"] = mcp_servers(self.settings, "developer")
                (run_dir / "opencode.json").write_text(json.dumps(config, indent=2))
                if proxy_run is not None:
                    sandbox.exec(
                        _prepare_script(proxy_run.clone_url, branch, req.tests.report),
                        timeout=300,
                    )
                else:
                    sandbox.exec(_prepare_local_script(branch, req.tests.report), timeout=300)
                sandbox.exec_detached(
                    f"exec opencode serve --port {OPENCODE_PORT} --hostname 0.0.0.0 "
                    "> /tmp/opencode.log 2>&1"
                )
                agent = self.opencode_factory(f"http://{sandbox.ip()}:{OPENCODE_PORT}", password)
                agent.wait_ready()

            # The commit whose tests are the suite: where this run starts. Later iterations
            # start from the branch, so the tests QA added there are protected too (ADR 15).
            base_ref = sandbox.exec("git rev-parse HEAD").out.strip() or "HEAD"
            feedback: TestSummary | None = None
            for number, tier in enumerate(plan.tiers, 1):
                if number > 1:
                    if self.llm.spend(key) >= req.budget_usd:
                        break
                    sandbox.exec(f"{RESET}")
                attempt, turn = self._attempt(
                    req, plan, agent, sandbox, tier, number, feedback, base_ref
                )
                attempts.append(attempt)
                summary = turn.text
                tests = attempt.tests
                if attempt.outcome is not RunOutcome.collected:  # the tests did not run
                    break
                if tests is not None and tests.green:
                    break
                feedback = tests

            last = attempts[-1]
            if last.outcome is not RunOutcome.collected:
                return result(last.outcome, error=last.error)

            if proxy_run is None:
                with tracer.start_as_current_span("patch.collect"):
                    sandbox.exec("git add --all")
                    patch = sandbox.exec("git diff --cached --binary HEAD").out
                    changed = sandbox.exec("git diff --cached --name-only HEAD").out.split()
                return result(RunOutcome.collected, patch=patch, changed_files=changed)
            return self._push(
                req, plan, sandbox, proxy_run, run_dir, summary, tests, attempts, key, result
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
            if registered and self.proxy is not None:
                self.proxy.revoke(req.workitem_id)
            if key is not None:
                # Read the spend last: it covers every call, even when the run failed.
                with suppress(Exception):
                    spent = self.llm.spend(key)
                    for r in made:
                        r.usage = r.usage.model_copy(update={"cost_usd": spent})
                self.llm.delete_key(key)
            shutil.rmtree(run_dir, ignore_errors=True)
            shutil.rmtree(work, ignore_errors=True)

    def _attempt(
        self,
        req: RunRequest,
        plan: Plan,
        agent: OpenCode,
        sandbox: SandboxLike,
        tier: RunTier,
        number: int,
        feedback: TestSummary | None,
        base_ref: str,
    ) -> tuple[Attempt, Turn]:
        """One OpenCode session on one tier, then the tests.

        The attempt's outcome is `collected` when it left changes and the tests ran on them.
        """
        with tracer.start_as_current_span(
            "developer.attempt", attributes={"tier": tier, "attempt": number}
        ) as span:
            session = agent.create_session(f"{req.spec.title} ({tier})")
            prompt = build_prompt(
                req.spec,
                test_command=req.tests.command,
                test_paths=req.tests.paths,
                blocked=self.blocked,
                pack=plan.pack,
                previous_failures=feedback,
                qa_report=req.qa_report,
                tools=uses_mcp(self.settings, req),
            )
            span.set_attribute("langfuse.observation.input", prompt)
            agent.prompt(session, prompt, provider=PROVIDER, model=tier)
            finished = agent.wait(session, timeout_s=self.settings.run_timeout_s)
            turn = agent.turn(session)
            span.set_attribute("langfuse.observation.output", turn.text)
            usage = Usage(input_tokens=turn.input_tokens, output_tokens=turn.output_tokens)

            def done(outcome: RunOutcome, **extra: Any) -> tuple[Attempt, Turn]:
                span.set_attribute("outcome", outcome.value)
                return Attempt(tier=tier, outcome=outcome, usage=usage, **extra), turn

            if not finished:
                return done(RunOutcome.timed_out, error="the agent ran out of time")
            if any(token in e.lower() for e in turn.errors for token in BUDGET_ERRORS):
                return done(RunOutcome.budget_exceeded, error="; ".join(turn.errors))
            if not sandbox.exec("git status --porcelain").out.strip():
                error = "; ".join(turn.errors) or None
                return done(RunOutcome.error if error else RunOutcome.no_changes, error=error)
            with tracer.start_as_current_span("tests.run") as test_span:
                # The base branch's suite as it is: changes to existing tests are undone.
                restored = restore_tests(sandbox, req.tests.paths, base_ref)
                if restored:
                    test_span.set_attribute("restored_tests", ", ".join(restored))
                tests = run_tests(sandbox, req.tests, self.settings.test_timeout_s)
                test_span.set_attribute("passed", tests.passed)
                test_span.set_attribute("failed", tests.failed)
            return done(RunOutcome.collected, tests=tests, restored_tests=restored)

    def _push(
        self,
        req: RunRequest,
        plan: Plan,
        sandbox: SandboxLike,
        proxy_run: ProxyRun,
        run_dir: Path,
        summary: str,
        tests: TestSummary | None,
        attempts: list[Attempt],
        key: VirtualKey,
        result: Callable[..., DeveloperResult],
    ) -> DeveloperResult:
        assert self.proxy is not None  # noqa: S101  # checked by the caller
        tier = attempts[-1].tier
        with tracer.start_as_current_span("git.push"):
            message = (
                f"{req.spec.title}\n\nWork Item: {req.workitem_id}\nDeveloper Agent, tier {tier}"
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
            changed = sandbox.exec(f"git diff --name-only {proxy_run.base_sha} HEAD").out.split()
            commits = sandbox.exec(f"git rev-list {proxy_run.base_sha}..HEAD").out.split()

        with tracer.start_as_current_span("pr.open"):
            pr_url = self.proxy.open_draft_pr(
                req.workitem_id,
                pr_title(req.spec),
                pr_body(
                    spec=req.spec,
                    workitem_id=str(req.workitem_id),
                    summary=summary,
                    tests=tests or TestSummary(passed=0, failed=0),
                    tier=tier,
                    cost=self.llm.spend(key),
                    trace_url=f"{self.settings.langfuse_public_url}/traces/{req.trace_id}",
                    changed_files=changed,
                    classification=plan.classification,
                    attempts=attempts,
                    context_files=plan.pack.paths if plan.pack else [],
                ),
            )
        return result(
            RunOutcome.pushed,
            branch=proxy_run.branch,
            commits=commits,
            pr_url=pr_url,
            changed_files=changed,
        )
