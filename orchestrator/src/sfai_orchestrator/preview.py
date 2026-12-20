"""Preview environments for agent branches, on the Compose host (spec §7.9, ADR 14).

A preview serves an agent's branch so a reviewer, and from slice 4 the QA Agent, can use it.
It runs agent code, so it gets the sandbox's hardening and the internal ``preview`` network:
no internet, no secrets, the branch mounted read-only. People reach it only through the
preview gateway, at ``http://<id>.preview.localhost:18090``.
"""

import io
import shutil
import tarfile
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import httpx
from sfai_developer.sandbox import ExecResult, SandboxError, _docker
from sfai_schemas import PreviewConfig

PORT = 8080
USER = "1001:1001"


class PreviewError(RuntimeError):
    pass


@dataclass(frozen=True)
class PreviewSettings:
    image: str
    network: str
    directory: Path  # where branches are unpacked; must be visible to the Docker daemon
    tools: Path  # platform/preview, mounted at /opt/sfai/preview
    gateway: str  # the gateway as the worker reaches it
    public_url: str  # as a reviewer's browser reaches it; {key} is the Work Item id
    cpus: float = 0.5
    memory: str = "512m"
    ready_timeout_s: float = 60


@dataclass(frozen=True)
class Preview:
    url: str  # for people, through the gateway
    internal_url: str  # for the QA Agent's sandbox, on the preview network
    commit: str


def key(workitem_id: UUID) -> str:
    return workitem_id.hex


def container(workitem_id: UUID) -> str:
    return f"sfai-preview-{key(workitem_id)}"


Docker = Callable[..., ExecResult]
Archive = Callable[[str, str], tuple[bytes, str]]


class Previews:
    def __init__(
        self,
        settings: PreviewSettings,
        archive: Archive,
        docker: Docker = _docker,
        http: httpx.Client | None = None,
    ) -> None:
        self.settings = settings
        self.archive = archive
        self.docker = docker
        self.http = http or httpx.Client(timeout=5)

    def deploy(self, workitem_id: UUID, repo: str, branch: str, config: PreviewConfig) -> Preview:
        """Serve the branch's current commit, replacing an earlier preview of the item."""
        data, commit = self.archive(repo, branch)
        self.remove(workitem_id)
        tree = self.settings.directory / str(workitem_id)
        tree.mkdir(parents=True)
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            tar.extractall(tree, filter="data")  # no links or paths out of the tree
        name = container(workitem_id)
        self.docker(
            *("run", "-d", "--name", name, "--hostname", "preview"),
            *("--network", self.settings.network, "--user", USER, "--read-only"),
            *("--cap-drop", "ALL", "--security-opt", "no-new-privileges"),
            *("--cpus", str(self.settings.cpus), "--memory", self.settings.memory),
            *("--pids-limit", "256", "--tmpfs", "/tmp:rw,size=64m"),  # noqa: S108  # its own /tmp
            *("-e", f"PORT={PORT}", "-w", "/srv/app"),
            *("-v", f"{tree}:/srv/app:ro", "-v", f"{self.settings.tools}:/opt/sfai/preview:ro"),
            *("--label", f"sfai.preview={workitem_id}", "--label", f"sfai.commit={commit}"),
            self.settings.image,
            *("sh", "-c", config.command),
        )
        try:
            self._wait_ready(workitem_id, config.ready_path)
        except PreviewError:
            logs = self.docker("logs", "--tail", "40", name, check=False)
            self.remove(workitem_id)
            raise PreviewError(
                f"the preview did not answer: {(logs.out + logs.err)[-1500:]}"
            ) from None
        return Preview(
            url=self.settings.public_url.format(key=key(workitem_id)),
            internal_url=f"http://{name}:{PORT}",
            commit=commit,
        )

    def _wait_ready(self, workitem_id: UUID, path: str) -> None:
        host = f"{key(workitem_id)}.preview.localhost"
        deadline = time.monotonic() + self.settings.ready_timeout_s
        while time.monotonic() < deadline:
            try:
                answer = self.http.get(self.settings.gateway + path, headers={"Host": host})
                if answer.status_code < 500:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        raise PreviewError("timed out")

    def remove(self, workitem_id: UUID) -> None:
        with suppress(SandboxError):
            self.docker("rm", "-f", container(workitem_id), check=False)
        shutil.rmtree(self.settings.directory / str(workitem_id), ignore_errors=True)
