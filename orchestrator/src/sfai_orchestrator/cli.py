"""`sfai-orchestrator`: the worker, and the signals a factory_dev sends by hand (ADR 13).

Until the portal (M4) exists, a person asks for changes, reports merges and acceptance
here, and gives the QA verdict for workflows started with `qa="human"` (ADR 15). The
workflow records who sent each signal in the audit log when it acts on it.
"""

import argparse
import asyncio
import getpass
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from uuid import UUID

from sfai_a2a import get_settings as a2a_settings
from sfai_api.db import get_engine
from sfai_api.settings import get_settings as api_settings
from sfai_api.telemetry import configure_telemetry
from sfai_developer.classifier import Classifier
from sfai_developer.git_proxy import GitProxy
from sfai_developer.settings import get_settings as developer_settings
from sfai_schemas import TASK_QUEUE, HumanAction, QAReport, Signal, workflow_id
from sqlalchemy.orm import Session
from temporalio.client import Client
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.worker import Worker

from sfai_orchestrator.activities import Activities, as_list
from sfai_orchestrator.agents import RemoteDeveloper, RemoteQA
from sfai_orchestrator.fault import inject
from sfai_orchestrator.preview import Previews, PreviewSettings
from sfai_orchestrator.settings import ROOT, get_settings
from sfai_orchestrator.workflows import WorkItemWorkflow


async def connect() -> Client:
    settings = get_settings()
    return await Client.connect(
        settings.temporal_address,
        namespace=settings.temporal_namespace,
        data_converter=pydantic_data_converter,
    )


def build_activities() -> Activities:
    dev = developer_settings()
    master = dev.litellm_master_key.get_secret_value()
    proxy = GitProxy(dev.git_proxy_url, dev.git_proxy_admin_token.get_secret_value())
    s = get_settings()
    previews = Previews(
        PreviewSettings(
            image=s.preview_image,
            network=s.preview_network,
            directory=s.preview_dir,
            tools=ROOT / "platform" / "preview",
            gateway=s.preview_gateway,
            public_url=s.preview_public_url,
        ),
        archive=proxy.archive,
    )
    a2a = a2a_settings()
    token = a2a.a2a_token.get_secret_value()
    return Activities(
        sessions=lambda: Session(get_engine(), expire_on_commit=False),
        developer=RemoteDeveloper(a2a.developer_agent_url, token, a2a.a2a_poll_s),
        classifier=Classifier(dev.litellm_url, master),
        proxy=proxy,
        previews=previews,
        qa=RemoteQA(a2a.qa_agent_url, token, a2a.a2a_poll_s),
        sandboxes=s.max_concurrent_runs,
        injector=partial(inject, proxy, dev.git_proxy_url),
    )


async def run_worker() -> None:
    provider = configure_telemetry(api_settings(), service_name="sfai-orchestrator")
    settings = get_settings()
    client = await connect()
    # The laptop runs one sandbox at a time (CLAUDE.md): one agent run per worker.
    with ThreadPoolExecutor(max_workers=settings.max_concurrent_runs + 4) as pool:
        worker = Worker(
            client,
            task_queue=TASK_QUEUE,
            workflows=[WorkItemWorkflow],
            activities=as_list(build_activities()),
            activity_executor=pool,
            max_concurrent_activities=settings.max_concurrent_runs + 4,
        )
        print(f"worker on {settings.temporal_address}, queue {TASK_QUEUE}")
        try:
            await worker.run()
        finally:
            provider.shutdown()


async def send(workitem_id: UUID, name: str, arg: object) -> None:
    client = await connect()
    await client.get_workflow_handle(workflow_id(workitem_id)).signal(name, arg)
    print(f"sent {name} to {workflow_id(workitem_id)}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("worker", help="run the workflow worker")
    qa = sub.add_parser("qa", help="give the QA verdict (until the QA Agent exists)")
    qa.add_argument("workitem_id", type=UUID)
    qa.add_argument("verdict", choices=["pass", "fail"])
    qa.add_argument("--failure", action="append", default=[], help="what is wrong; repeatable")
    for name, help_text in [
        ("request-changes", "a reviewer wants changes on the ready PR"),
        ("merged", "the PR was merged"),
        ("accept", "the client accepted the result"),
        ("approve-scope", "a factory_dev approves a large feature"),
        ("cancel", "cancel the Work Item"),
    ]:
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("workitem_id", type=UUID)
        cmd.add_argument("--note", default="")
    args = parser.parse_args(argv)

    if args.command == "worker":
        asyncio.run(run_worker())
        return
    who = HumanAction(by=f"factory_dev:{getpass.getuser()}", note=args.__dict__.get("note", ""))
    if args.command == "qa":
        report = QAReport(verdict=args.verdict, failures=args.failure, source="human")
        asyncio.run(send(args.workitem_id, Signal.QA_VERDICT, report))
        return
    names = {
        "request-changes": Signal.REQUEST_CHANGES,
        "merged": Signal.MERGED,
        "accept": Signal.ACCEPTED,
        "approve-scope": Signal.APPROVE_SCOPE,
        "cancel": Signal.CANCEL,
    }
    asyncio.run(send(args.workitem_id, names[args.command], who))
