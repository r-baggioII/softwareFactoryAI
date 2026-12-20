"""`sfai-dev-run <workitem-id>`: run the Developer Agent on a Work Item by hand.

The Orchestrator's workflow runs the Developer and owns the states (ADR 13). This command
is for manual runs outside a workflow: on a draft, an escalated or a failed Work Item.
"""

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from sfai_api.db import WorkItemRow, get_engine
from sfai_api.settings import get_settings as api_settings
from sfai_api.states import change_state
from sfai_api.telemetry import configure_telemetry
from sfai_git_proxy.rules import blocked_globs
from sfai_schemas import WorkItemState
from sqlalchemy.orm import Session

from sfai_developer import service
from sfai_developer.classifier import Classifier
from sfai_developer.expander.embedder import Embedder
from sfai_developer.expander.expander import Expander
from sfai_developer.expander.index import Index
from sfai_developer.git_proxy import GitProxy
from sfai_developer.llm_keys import LiteLLM
from sfai_developer.run import Developer
from sfai_developer.settings import get_settings

# Work Items no workflow is driving: the CLI may run the Developer on these by hand.
MANUAL = {WorkItemState.draft, WorkItemState.escalated, WorkItemState.failed}
RULES = Path(__file__).parents[4] / "platform/git-proxy/rules.yaml"
ACTOR = "sfai-dev-run"


def build_developer(blocked: list[str]) -> Developer:
    """The Developer with the whole M2 pipeline; a request can still turn parts off."""
    settings = get_settings()
    master = settings.litellm_master_key.get_secret_value()
    return Developer(
        settings,
        llm=LiteLLM(settings.litellm_url, master),
        proxy=GitProxy(settings.git_proxy_url, settings.git_proxy_admin_token.get_secret_value()),
        blocked=blocked,
        expander=Expander(Index(get_engine(), Embedder(settings.litellm_url, master))),
        classifier=Classifier(settings.litellm_url, master),
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workitem_id", type=UUID)
    parser.add_argument(
        "--tier", choices=["small", "medium", "frontier"], help="default: the Classifier picks"
    )
    parser.add_argument(
        "--baseline",
        action="store_true",
        help="plain OpenCode: no Expander, no Classifier, no cascade (needs --tier)",
    )
    parser.add_argument("--base-branch", help="defaults to the repository's default branch")
    parser.add_argument("--budget", type=Decimal, help="USD cap for this run")
    args = parser.parse_args(argv)
    if args.baseline and args.tier is None:
        parser.error("--baseline needs --tier")

    provider = configure_telemetry(api_settings(), service_name="sfai-developer")
    with Session(get_engine(), expire_on_commit=False) as db:
        item = db.get(WorkItemRow, args.workitem_id)
        if item is None:
            sys.exit(f"no Work Item {args.workitem_id}")
        if WorkItemState(item.state) not in MANUAL:
            sys.exit(
                f"Work Item is {item.state}: the Orchestrator drives it (manual runs start from "
                + ", ".join(sorted(MANUAL))
                + ")"
            )
        try:
            prepared = service.prepare(
                db, item, tier=args.tier, baseline=args.baseline, budget=args.budget,
                base_branch=args.base_branch,
            )  # fmt: skip
        except service.NoBudget as exc:
            sys.exit(str(exc))
        # From a draft this skips confirmation and triage on purpose: a manual run.
        change_state(
            db, item, WorkItemState.developing, actor_type="system", actor_id=ACTOR,
            check=item.state != WorkItemState.draft.value, manual=True,
        )  # fmt: skip
        db.commit()

    request = prepared.request
    result = build_developer(blocked_globs(RULES, request.repo)).run(request)
    provider.force_flush()

    with Session(get_engine()) as db:
        item = service.finish(db, prepared, result)
        change_state(
            db, item, service.next_state(result), actor_type="system", actor_id=ACTOR,
            manual=True,
        )  # fmt: skip
        db.commit()
    provider.shutdown()
    print(json.dumps(result.model_dump(mode="json", exclude={"summary"}), indent=2))
    # stdout is the result alone, so callers can parse it; the state goes to stderr.
    print(f"Work Item {request.workitem_id}: {service.next_state(result).value}", file=sys.stderr)
