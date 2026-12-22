"""HTTP API: run registration for the platform, git smart HTTP for sandboxes."""

import asyncio
import base64
import hashlib
import hmac
import json
import os
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from sfai_git_proxy.github import GitHub
from sfai_git_proxy.mirror import (
    FileTooLarge,
    GitError,
    archive,
    ensure_mirror,
    mirror_path,
    push_upstream,
    read_blob,
    ref_sha,
    set_head,
)
from sfai_git_proxy.rules import blocked_globs, branch_for
from sfai_git_proxy.settings import Settings, get_settings

Repo = Annotated[str, StringConstraints(pattern=r"^[\w.-]+/[\w.-]+$")]
GIT_SERVICES = {"git-upload-pack", "git-receive-pack"}


@dataclass
class Run:
    workitem_id: UUID
    repo: str
    base_branch: str
    expires_at: datetime
    pushed_sha: str | None = None
    token_hash: str = ""
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def branch(self) -> str:
        return branch_for(str(self.workitem_id))


class RunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workitem_id: UUID
    repo: Repo
    base_branch: str = "main"


# Only agent branches: a human's branch is not the Orchestrator's to touch.
AgentBranch = Annotated[str, StringConstraints(pattern=r"^ai/[0-9a-f-]{36}$")]


def _branch(value: str) -> str:
    """Any branch, for reads: no `..`, no leading `-` or `/`, no ref syntax (`~^:@{`)."""
    if ".." in value or value.startswith(("-", "/")):
        raise ValueError("not a branch name")
    return value


def _tree_path(value: str) -> str:
    """A path inside the tree: relative, no `..` segment, no leading `-`."""
    if value.startswith(("-", "/")) or ".." in value.split("/"):
        raise ValueError("not a path inside the repository")
    return value


Branch = Annotated[
    str, StringConstraints(pattern=r"^[\w./-]+$", max_length=200), AfterValidator(_branch)
]
TreePath = Annotated[
    str, StringConstraints(pattern=r"^[\w .@+/-]+$", max_length=500), AfterValidator(_tree_path)
]
MAX_FILE_BYTES = 1_000_000


class ReadyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo: Repo
    branch: AgentBranch


class RunCreated(BaseModel):
    token: str
    clone_url: str
    branch: str
    base_sha: str


class PullRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, StringConstraints(min_length=1, max_length=256)]
    body: Annotated[str, StringConstraints(max_length=60000)]


class PullRequestOut(BaseModel):
    number: int
    url: str
    draft: bool


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_app(settings: Settings | None = None, github: GitHub | None = None) -> FastAPI:
    app = FastAPI(title="SFAI Git proxy", docs_url=None, redoc_url=None)
    runs: dict[str, Run] = {}  # token hash -> run
    by_item: dict[UUID, Run] = {}

    def conf() -> Settings:
        return settings or get_settings()

    def gh() -> GitHub:
        if github is not None:
            return github
        token = conf().github_token
        if token is None:
            raise HTTPException(503, "no GitHub credential configured")
        return GitHub(token.get_secret_value(), conf().github_api)

    def require_admin(authorization: Annotated[str, Header()] = "") -> None:
        expected = f"Bearer {conf().admin_token.get_secret_value()}"
        if not hmac.compare_digest(authorization.encode(), expected.encode()):
            raise HTTPException(401, "admin token required")

    @app.middleware("http")
    async def one_surface_per_port(request: Request, call_next):  # type: ignore[no-untyped-def]
        """With an admin port, git is served only on `port` and the rest only on the admin
        port: a caller that can reach one port cannot use the other's endpoints."""
        admin_port = conf().admin_port
        if admin_port is not None and request.url.path != "/healthz":
            server = request.scope.get("server") or (None, None)
            on_admin = server[1] == admin_port
            if request.url.path.startswith("/git/") == on_admin:
                return Response(status_code=404)
        return await call_next(request)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/runs", status_code=201, dependencies=[Depends(require_admin)])
    async def create_run(body: RunCreate) -> RunCreated:
        s = conf()
        old = by_item.pop(body.workitem_id, None)
        if old:
            runs.pop(old.token_hash, None)
        try:
            path = await run_in_threadpool(ensure_mirror, s, body.repo)
        except GitError as exc:
            raise HTTPException(502, f"could not fetch {body.repo}: {exc}") from exc
        base_sha = ref_sha(path, f"refs/heads/{body.base_branch}")
        if base_sha is None:
            raise HTTPException(404, f"{body.repo} has no branch {body.base_branch}")
        set_head(path, body.base_branch)
        token = secrets.token_urlsafe(32)
        run = Run(
            workitem_id=body.workitem_id,
            repo=body.repo,
            base_branch=body.base_branch,
            expires_at=datetime.now(UTC) + timedelta(minutes=s.run_ttl_minutes),
            token_hash=_hash(token),
        )
        runs[run.token_hash] = run
        by_item[run.workitem_id] = run
        return RunCreated(
            token=token,
            clone_url=f"{s.public_url}/git/{body.repo}.git",
            branch=run.branch,
            base_sha=base_sha,
        )

    @app.delete("/runs/{workitem_id}", status_code=204, dependencies=[Depends(require_admin)])
    def revoke_run(workitem_id: UUID) -> None:
        run = by_item.pop(workitem_id, None)
        if run:
            runs.pop(run.token_hash, None)

    @app.post("/runs/{workitem_id}/pull-request", dependencies=[Depends(require_admin)])
    async def pull_request(workitem_id: UUID, body: PullRequestBody) -> PullRequestOut:
        run = by_item.get(workitem_id)
        if run is None:
            raise HTTPException(404, "unknown run")
        if run.pushed_sha is None:
            raise HTTPException(409, "nothing pushed yet")
        pr = await run_in_threadpool(
            gh().open_or_update_draft, run.repo, run.branch, run.base_branch, body.title, body.body
        )
        return PullRequestOut(number=pr.number, url=pr.url, draft=pr.draft)

    @app.get("/archive", dependencies=[Depends(require_admin)])
    async def branch_archive(repo: Repo, branch: AgentBranch) -> Response:
        """An agent branch's tree as a tar, for its preview (ADR 14). Read only."""
        s = conf()
        path = mirror_path(s, repo)
        sha = ref_sha(path, f"refs/heads/{branch}") if (path / "HEAD").exists() else None
        if sha is None:  # pushed before the mirror existed, or from elsewhere: fetch once
            try:
                path = await run_in_threadpool(ensure_mirror, s, repo)
            except GitError as exc:
                raise HTTPException(502, f"could not fetch {repo}: {exc}") from exc
            sha = ref_sha(path, f"refs/heads/{branch}")
        if sha is None:
            raise HTTPException(404, f"{repo} has no branch {branch}")
        content = await run_in_threadpool(archive, path, sha)
        return Response(content, media_type="application/x-tar", headers={"X-Commit": sha})

    @app.get("/file", dependencies=[Depends(require_admin)])
    async def read_file(repo: Repo, branch: Branch, path: TreePath) -> Response:
        """One file of a branch, for the MCP servers (ADR 17). Read only, from the mirror."""
        s = conf()
        mirror = mirror_path(s, repo)
        sha = ref_sha(mirror, f"refs/heads/{branch}") if (mirror / "HEAD").exists() else None
        if sha is None:
            try:
                mirror = await run_in_threadpool(ensure_mirror, s, repo)
            except GitError as exc:
                raise HTTPException(502, f"could not fetch {repo}: {exc}") from exc
            sha = ref_sha(mirror, f"refs/heads/{branch}")
        if sha is None:
            raise HTTPException(404, f"{repo} has no branch {branch}")
        try:
            content = await run_in_threadpool(read_blob, mirror, sha, path, MAX_FILE_BYTES)
        except FileTooLarge as exc:
            raise HTTPException(413, str(exc)) from exc
        if content is None:
            raise HTTPException(404, f"{branch} has no file {path}")
        return Response(content, media_type="application/octet-stream", headers={"X-Commit": sha})

    @app.post("/pull-requests/ready", dependencies=[Depends(require_admin)])
    async def mark_ready(body: ReadyBody) -> PullRequestOut:
        """The Orchestrator marks an agent's PR ready after QA passes. No run needed."""
        try:
            pr = await run_in_threadpool(gh().mark_ready, body.repo, body.branch)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        return PullRequestOut(number=pr.number, url=pr.url, draft=pr.draft)

    def sandbox_run(repo: str, authorization: str) -> Run:
        challenge = {"WWW-Authenticate": 'Basic realm="sfai"'}
        if not authorization.lower().startswith("basic "):
            raise HTTPException(401, "credentials required", headers=challenge)
        try:
            _, _, password = base64.b64decode(authorization[6:]).decode().partition(":")
        except ValueError as exc:
            raise HTTPException(401, "bad credentials", headers=challenge) from exc
        run = runs.get(_hash(password))
        if run is None or run.expires_at < datetime.now(UTC):
            raise HTTPException(401, "unknown or expired run", headers=challenge)
        if run.repo != repo:
            raise HTTPException(403, "this run is for another repository")
        return run

    async def http_backend(
        request: Request, repo: str, path_info: str, run: Run, body: bytes
    ) -> Response:
        s = conf()
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "GIT_PROJECT_ROOT": str(s.data_dir / "repos"),
            "GIT_HTTP_EXPORT_ALL": "1",
            "PATH_INFO": f"/{repo}.git{path_info}",
            "REQUEST_METHOD": request.method,
            "QUERY_STRING": request.url.query,
            "CONTENT_TYPE": request.headers.get("content-type", ""),
            "CONTENT_LENGTH": str(len(body)),
            "REMOTE_USER": f"run-{run.workitem_id}",
            "REMOTE_ADDR": request.client.host if request.client else "",
            "GIT_PROTOCOL": request.headers.get("git-protocol", ""),
            "HTTP_CONTENT_ENCODING": request.headers.get("content-encoding", ""),
            # Read by the pre-receive hook.
            "SFAI_ALLOWED_REF": f"refs/heads/{run.branch}",
            "SFAI_BASE_REF": f"refs/heads/{run.base_branch}",
            "SFAI_BLOCKED": json.dumps(blocked_globs(s.rules_file, repo)),
        }
        proc = await asyncio.create_subprocess_exec(
            *("git", "http-backend"),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        out, _err = await proc.communicate(body)
        head, sep, payload = out.partition(b"\r\n\r\n")
        if not sep:
            head, _, payload = out.partition(b"\n\n")
        status = 200
        headers: dict[str, str] = {}
        for raw in head.decode("latin-1").splitlines():
            name, _, value = raw.partition(":")
            if name.lower() == "status":
                status = int(value.strip().split()[0])
            elif name:
                headers[name.strip()] = value.strip()
        return Response(content=payload, status_code=status, headers=headers)

    @app.get("/git/{owner}/{name}.git/info/refs")
    async def info_refs(
        owner: str,
        name: str,
        service: str,
        request: Request,
        authorization: Annotated[str, Header()] = "",
    ) -> Response:
        if service not in GIT_SERVICES:
            raise HTTPException(403, "smart HTTP only")
        repo = f"{owner}/{name}"
        run = sandbox_run(repo, authorization)
        return await http_backend(request, repo, "/info/refs", run, b"")

    @app.post("/git/{owner}/{name}.git/{service}")
    async def service_rpc(
        owner: str,
        name: str,
        service: str,
        request: Request,
        authorization: Annotated[str, Header()] = "",
    ) -> Response:
        if service not in GIT_SERVICES:
            raise HTTPException(404, "unknown service")
        repo = f"{owner}/{name}"
        run = sandbox_run(repo, authorization)
        body = await request.body()
        if len(body) > conf().max_push_bytes:
            raise HTTPException(413, "push too large")
        if service == "git-upload-pack":
            return await http_backend(request, repo, f"/{service}", run, body)
        async with run.lock:
            response = await http_backend(request, repo, f"/{service}", run, body)
            path = mirror_path(conf(), repo)
            sha = ref_sha(path, f"refs/heads/{run.branch}")
            if sha and sha != run.pushed_sha:
                try:
                    await run_in_threadpool(push_upstream, conf(), repo, f"refs/heads/{run.branch}")
                except GitError as exc:
                    raise HTTPException(502, f"accepted here but GitHub refused: {exc}") from exc
                run.pushed_sha = sha
            return response

    return app
