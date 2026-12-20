"""`sfai-qa-agent`: the QA Agent as an A2A server (spec §7.6, §10, ADR 16).

The Orchestrator books the run (``service.prepare``) and sends its ``QARequest``; this
server judges the branch in its own sandbox and returns the ``QAResult``. It does not
change the Work Item: the Orchestrator records the result (``service.finish``).
"""

from sfai_a2a import Rejected, Skill, agent_card, build_app, serve
from sfai_a2a import get_settings as a2a_settings
from sfai_api.settings import get_settings as api_settings
from sfai_api.telemetry import configure_telemetry
from sfai_developer.git_proxy import GitProxy
from sfai_developer.llm_keys import LiteLLM
from sfai_developer.settings import get_settings
from sfai_schemas import QAResult

from sfai_qa.run import QAAgent, QARequest

DESCRIPTION = (
    "Judges the branch ai/<workitem_id> against its Spec, without the Developer's reasoning: "
    "writes tests from the acceptance criteria, runs them with the repository's suite, checks "
    "the preview in a headless browser, and returns pass or fail with the evidence."
)


def check(req: QARequest) -> None:
    if req.local_repo is not None:
        raise Rejected("local_repo is for evals on this machine, not for A2A callers")


def build_qa() -> QAAgent:
    settings = get_settings()
    master = settings.litellm_master_key.get_secret_value()
    return QAAgent(
        settings,
        llm=LiteLLM(settings.litellm_url, master),
        proxy=GitProxy(settings.git_proxy_url, settings.git_proxy_admin_token.get_secret_value()),
        preview_network=settings.preview_network,
    )


def run(req: QARequest) -> QAResult:
    return build_qa().run(req)


SKILL = Skill(
    id="judge",
    name="Judge a branch",
    description=DESCRIPTION,
    input_type=QARequest,
    output_type=QAResult,
    run=run,
    check=check,
    tags=["qa", "tests", "playwright"],
)


def main() -> None:
    settings = a2a_settings()
    url = settings.qa_agent_url
    card = agent_card(SKILL, name="QA Agent", description=DESCRIPTION, url=url)
    app = build_app(SKILL, card, settings.a2a_token.get_secret_value())
    provider = configure_telemetry(api_settings(), service_name="sfai-qa-agent")
    try:
        serve(app, url)
    finally:
        provider.shutdown()
