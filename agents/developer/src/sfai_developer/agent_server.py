"""`sfai-developer-agent`: the Developer Agent as an A2A server (spec §7.5, §10, ADR 16).

The Orchestrator books the run (``service.prepare``) and sends its ``RunRequest``; this
server runs the whole M2 pipeline in a sandbox and returns the ``DeveloperResult``. It does
not change the Work Item: the Orchestrator records the result (``service.finish``).
"""

from sfai_a2a import Rejected, Skill, agent_card, build_app, serve
from sfai_a2a import get_settings as a2a_settings
from sfai_api.settings import get_settings as api_settings
from sfai_api.telemetry import configure_telemetry
from sfai_git_proxy.rules import blocked_globs
from sfai_schemas import DeveloperResult

from sfai_developer.cli import RULES, build_developer
from sfai_developer.run import RunRequest

DESCRIPTION = (
    "Implements a confirmed Spec on the branch ai/<workitem_id> of the target repository: "
    "gathers context, picks a model tier, runs OpenCode in a sandbox, runs the repository's "
    "tests, pushes through the Git proxy and opens a draft pull request."
)


def check(req: RunRequest) -> None:
    if req.local_repo is not None:
        raise Rejected("local_repo is for evals on this machine, not for A2A callers")


def run(req: RunRequest) -> DeveloperResult:
    return build_developer(blocked_globs(RULES, req.repo)).run(req)


SKILL = Skill(
    id="develop",
    name="Develop a Spec",
    description=DESCRIPTION,
    input_type=RunRequest,
    output_type=DeveloperResult,
    run=run,
    check=check,
    tags=["code", "tests", "pull-request"],
)


def main() -> None:
    settings = a2a_settings()
    url = settings.developer_agent_url
    card = agent_card(SKILL, name="Developer Agent", description=DESCRIPTION, url=url)
    app = build_app(SKILL, card, settings.a2a_token.get_secret_value())
    provider = configure_telemetry(api_settings(), service_name="sfai-developer-agent")
    try:
        serve(app, url)
    finally:
        provider.shutdown()
