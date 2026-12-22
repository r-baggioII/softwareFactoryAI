import json
import socket
import subprocess
import threading
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
import uvicorn
from sfai_git_proxy.app import create_app
from sfai_git_proxy.github import GitHub
from sfai_git_proxy.rules import blocked_globs, blocked_paths
from sfai_git_proxy.settings import Settings

REPO = "acme/board"
ADMIN = "a" * 40
RULES = Path(__file__).parents[1] / "rules.yaml"


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


def try_git(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)


class FakeGitHub:
    def __init__(self) -> None:
        self.prs: list[dict[str, object]] = []
        self.calls: list[tuple[str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path))
        assert request.headers["authorization"] == "Bearer gh-token"
        if request.url.path == "/graphql":
            body = json.loads(request.content)
            assert "markPullRequestReadyForReview" in body["query"]
            pr = next(p for p in self.prs if p["node_id"] == body["variables"]["id"])
            pr["draft"] = False
            return httpx.Response(200, json={"data": {}})
        if request.method == "GET":
            head = request.url.params["head"].split(":", 1)[1]
            return httpx.Response(200, json=[p for p in self.prs if p["head"] == head])
        body = json.loads(request.content)
        if request.method == "POST":
            pr = {
                "number": len(self.prs) + 1,
                "html_url": f"https://gh/pr/{len(self.prs) + 1}",
                "node_id": f"PR_{len(self.prs) + 1}",
                **body,
            }
            self.prs.append(pr)
            return httpx.Response(201, json=pr)
        number = int(request.url.path.rsplit("/", 1)[1])
        pr = self.prs[number - 1]
        pr.update(body)
        return httpx.Response(200, json=pr)


@pytest.fixture
def upstream(tmp_path: Path) -> Path:
    bare = tmp_path / "upstream" / f"{REPO}.git"
    bare.mkdir(parents=True)
    git("init", "--quiet", "--bare", "--initial-branch=main", cwd=bare)
    work = tmp_path / "seed"
    git("clone", "--quiet", str(bare), str(work), cwd=tmp_path)
    (work / "web").mkdir()
    (work / "web" / "app.js").write_text("console.log(1)\n")
    (work / ".github").mkdir()
    (work / ".github" / "ci.yml").write_text("on: push\n")
    git("add", ".", cwd=work)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init", cwd=work)
    git("push", "-q", "origin", "HEAD:main", cwd=work)
    return bare


@pytest.fixture
def proxy(tmp_path: Path, upstream: Path):
    port = _free_port()
    settings = Settings(
        admin_token=ADMIN,
        github_token="gh-token",
        upstream_url=f"file://{tmp_path}/upstream/{{repo}}.git",
        public_url=f"http://127.0.0.1:{port}",
        data_dir=tmp_path / "data",
        rules_file=RULES,
    )
    fake = FakeGitHub()
    app = create_app(
        settings, GitHub("gh-token", "https://api.test", httpx.MockTransport(fake.handler))
    )
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    client = httpx.Client(
        base_url=settings.public_url, headers={"Authorization": f"Bearer {ADMIN}"}
    )
    yield client, fake
    server.should_exit = True
    thread.join(5)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _clone(client: httpx.Client, tmp_path: Path, workitem_id=None) -> tuple[Path, dict[str, str]]:
    run = client.post("/runs", json={"workitem_id": str(workitem_id or uuid4()), "repo": REPO})
    assert run.status_code == 201, run.text
    data = run.json()
    url = data["clone_url"].replace("http://", f"http://x:{data['token']}@")
    dest = tmp_path / f"clone-{data['branch'][3:11]}"
    git("clone", "--quiet", url, str(dest), cwd=tmp_path)
    git("checkout", "-qb", data["branch"], cwd=dest)
    return dest, data


def _commit(repo: Path, path: str, text: str) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)
    git("add", "-A", cwd=repo)
    git("-c", "user.name=a", "-c", "user.email=a@a", "commit", "-qm", f"edit {path}", cwd=repo)


def test_push_to_own_branch_reaches_upstream_and_opens_a_draft(proxy, tmp_path, upstream) -> None:
    client, fake = proxy
    repo, run = _clone(client, tmp_path)
    _commit(repo, "web/app.js", "console.log(2)\n")
    git("push", "-q", "origin", f"HEAD:refs/heads/{run['branch']}", cwd=repo)
    assert (
        git("rev-parse", run["branch"], cwd=upstream).strip()
        == git("rev-parse", "HEAD", cwd=repo).strip()
    )

    wid = run["branch"][3:]
    pr = client.post(f"/runs/{wid}/pull-request", json={"title": "Fix", "body": "Spec"})
    assert pr.json() == {"number": 1, "url": "https://gh/pr/1", "draft": True}
    assert fake.prs[0]["draft"] is True and fake.prs[0]["base"] == "main"
    again = client.post(f"/runs/{wid}/pull-request", json={"title": "Fix v2", "body": "Spec"})
    assert again.json()["number"] == 1 and len(fake.prs) == 1
    assert fake.prs[0]["title"] == "Fix v2"


def test_push_to_main_or_another_branch_is_refused(proxy, tmp_path, upstream) -> None:
    client, _ = proxy
    repo, _ = _clone(client, tmp_path)
    _commit(repo, "web/app.js", "console.log(3)\n")
    for ref in ("refs/heads/main", f"refs/heads/ai/{uuid4()}", "refs/tags/v1"):
        result = try_git("push", "origin", f"HEAD:{ref}", cwd=repo)
        assert result.returncode != 0
        assert "may push only to" in result.stderr
    assert "console.log(1)" in git("show", "main:web/app.js", cwd=upstream)


def test_blocked_paths_are_refused(proxy, tmp_path, upstream) -> None:
    client, _ = proxy
    repo, run = _clone(client, tmp_path)
    _commit(repo, ".github/ci.yml", "on: [push, pull_request]\n")
    result = try_git("push", "origin", f"HEAD:refs/heads/{run['branch']}", cwd=repo)
    assert result.returncode != 0
    assert "need a human: .github/ci.yml" in result.stderr
    assert try_git("rev-parse", "--verify", run["branch"], cwd=upstream).returncode != 0


def test_credentials_are_checked(proxy, tmp_path) -> None:
    client, _ = proxy
    _, run = _clone(client, tmp_path)
    bad = run["clone_url"].replace("http://", "http://x:wrong@")
    assert try_git("ls-remote", bad, cwd=tmp_path).returncode != 0
    assert try_git("ls-remote", run["clone_url"], cwd=tmp_path).returncode != 0
    other = (
        run["clone_url"].replace(REPO, "acme/other").replace("http://", f"http://x:{run['token']}@")
    )
    assert try_git("ls-remote", other, cwd=tmp_path).returncode != 0

    assert client.delete(f"/runs/{run['branch'][3:]}").status_code == 204
    revoked = run["clone_url"].replace("http://", f"http://x:{run['token']}@")
    assert try_git("ls-remote", revoked, cwd=tmp_path).returncode != 0


def test_admin_api_needs_the_admin_token(proxy) -> None:
    client, _ = proxy
    body = {"workitem_id": str(uuid4()), "repo": REPO}
    assert (
        client.post("/runs", json=body, headers={"Authorization": "Bearer nope"}).status_code == 401
    )
    assert (
        client.post(f"/runs/{uuid4()}/pull-request", json={"title": "t", "body": ""}).status_code
        == 404
    )


def test_pull_request_needs_a_push_first(proxy, tmp_path) -> None:
    client, _ = proxy
    _, run = _clone(client, tmp_path)
    pr = client.post(f"/runs/{run['branch'][3:]}/pull-request", json={"title": "t", "body": ""})
    assert pr.status_code == 409


@pytest.mark.parametrize(
    ("path", "blocked"),
    [
        (".github/workflows/ci.yml", True),
        ("package.json", True),
        ("web/package.json", True),
        ("web/js/config.js", True),
        ("realtime/src/index.js", True),
        ("install.sh", True),
        ("scripts/x.sh", False),
        ("web/js/app.js", False),
        ("tests/app.spec.mjs", False),
        (".env.local", True),
        ("api/migrations/0001.sql", True),
    ],
)
def test_rules_for_whiteboard(path: str, blocked: bool) -> None:
    globs = blocked_globs(RULES, "r-baggioII/whiteabord")
    assert bool(blocked_paths([path], globs)) is blocked


def test_the_orchestrator_marks_an_agent_pr_ready(proxy, tmp_path) -> None:
    client, fake = proxy
    repo, run = _clone(client, tmp_path)
    _commit(repo, "web/app.js", "fixed\n")
    git("push", "-q", "origin", f"HEAD:refs/heads/{run['branch']}", cwd=repo)
    workitem = run["branch"][3:]
    client.post(f"/runs/{workitem}/pull-request", json={"title": "t", "body": "b"})
    ready = client.post("/pull-requests/ready", json={"repo": REPO, "branch": run["branch"]})
    assert ready.status_code == 200, ready.text
    assert ready.json()["draft"] is False
    assert fake.prs[0]["draft"] is False
    # Again: already ready, no second mutation.
    calls = len(fake.calls)
    assert (
        client.post("/pull-requests/ready", json={"repo": REPO, "branch": run["branch"]}).json()[
            "draft"
        ]
        is False
    )
    assert ("POST", "/graphql") not in fake.calls[calls:]


@pytest.mark.parametrize("branch", ["main", "feature/x", "ai/not-a-uuid"])
def test_only_agent_branches_can_be_marked_ready(proxy, branch: str) -> None:
    client, _ = proxy
    response = client.post("/pull-requests/ready", json={"repo": REPO, "branch": branch})
    assert response.status_code == 422


def test_ready_needs_an_open_pr_and_the_admin_token(proxy) -> None:
    client, _ = proxy
    body = {"repo": REPO, "branch": f"ai/{uuid4()}"}
    assert client.post("/pull-requests/ready", json=body).status_code == 404
    denied = client.post("/pull-requests/ready", json=body, headers={"Authorization": "Bearer x"})
    assert denied.status_code == 401


def test_an_agent_branch_comes_back_as_a_tar_for_its_preview(proxy, tmp_path) -> None:
    import io
    import tarfile

    client, _ = proxy
    repo, run = _clone(client, tmp_path)
    _commit(repo, "web/index.html", "<h1>preview</h1>\n")
    git("push", "-q", "origin", f"HEAD:refs/heads/{run['branch']}", cwd=repo)
    response = client.get("/archive", params={"repo": REPO, "branch": run["branch"]})
    assert response.status_code == 200, response.text
    assert response.headers["x-commit"] == git("rev-parse", "HEAD", cwd=repo).strip()
    with tarfile.open(fileobj=io.BytesIO(response.content)) as tar:
        member = tar.extractfile("web/index.html")
        assert member is not None and member.read() == b"<h1>preview</h1>\n"


def test_archive_is_for_agent_branches_and_admins_only(proxy) -> None:
    client, _ = proxy
    assert client.get("/archive", params={"repo": REPO, "branch": "main"}).status_code == 422
    missing = client.get("/archive", params={"repo": REPO, "branch": f"ai/{uuid4()}"})
    assert missing.status_code == 404
    denied = client.get(
        "/archive",
        params={"repo": REPO, "branch": f"ai/{uuid4()}"},
        headers={"Authorization": "Bearer x"},
    )
    assert denied.status_code == 401


def test_file_reads_one_file_of_any_branch(proxy, tmp_path: Path) -> None:
    client, _ = proxy
    main = client.get("/file", params={"repo": REPO, "branch": "main", "path": ".github/ci.yml"})
    assert main.status_code == 200, main.text
    assert main.content == b"on: push\n"
    repo, run = _clone(client, tmp_path)
    _commit(repo, "web/app.js", "export const x = 1;\n")
    git("push", "-q", "origin", f"HEAD:refs/heads/{run['branch']}", cwd=repo)
    mine = client.get("/file", params={"repo": REPO, "branch": run["branch"], "path": "web/app.js"})
    assert mine.content == b"export const x = 1;\n"
    assert mine.headers["x-commit"] == git("rev-parse", "HEAD", cwd=repo).strip()
    for path in ["web/nope.js", ".github"]:  # missing, or a directory
        response = client.get("/file", params={"repo": REPO, "branch": "main", "path": path})
        assert response.status_code == 404, path


@pytest.mark.parametrize(
    ("branch", "path"),
    [
        ("main", "../etc/passwd"), ("main", "web/../../x"), ("main", "/etc/passwd"),
        ("main", "-p"), ("main..ai", "x"), ("HEAD~1", "x"), ("-main", "x"), ("main", ""),
    ],
)  # fmt: skip
def test_file_refuses_odd_paths_and_refs(proxy, branch: str, path: str) -> None:
    client, _ = proxy
    response = client.get("/file", params={"repo": REPO, "branch": branch, "path": path})
    assert response.status_code == 422


def test_file_is_for_admins_only(proxy) -> None:
    client, _ = proxy
    response = client.get(
        "/file", params={"repo": REPO, "branch": "main", "path": "README.md"},
        headers={"Authorization": "Bearer x"},
    )  # fmt: skip
    assert response.status_code == 401


def test_with_an_admin_port_each_surface_answers_on_its_own_port(tmp_path) -> None:
    from fastapi.testclient import TestClient

    settings = Settings(
        admin_token=ADMIN, data_dir=tmp_path, rules_file=RULES, port=8080, admin_port=8081
    )
    app = create_app(settings, GitHub("gh-token", "https://github.invalid"))
    admin = {"Authorization": f"Bearer {ADMIN}"}
    on_git = TestClient(app, base_url="http://git-proxy:8080")
    on_admin = TestClient(app, base_url="http://git-proxy:8081")

    # The admin endpoints are not there on the git port, even with the admin token.
    assert on_git.delete(f"/runs/{uuid4()}", headers=admin).status_code == 404
    assert on_admin.delete(f"/runs/{uuid4()}", headers=admin).status_code == 204
    # Git is not there on the admin port.
    path = f"/git/{REPO}.git/info/refs?service=git-upload-pack"
    assert on_admin.get(path).status_code == 404
    assert on_git.get(path).status_code == 401  # reached the route: no run token
    # Health on both, for the probes.
    assert on_git.get("/healthz").status_code == on_admin.get("/healthz").status_code == 200


def test_without_an_admin_port_one_port_serves_both(tmp_path) -> None:
    from fastapi.testclient import TestClient

    settings = Settings(admin_token=ADMIN, data_dir=tmp_path, rules_file=RULES)
    app = create_app(settings, GitHub("gh-token", "https://github.invalid"))
    client = TestClient(app, base_url="http://git-proxy:8080")
    assert (
        client.delete(f"/runs/{uuid4()}", headers={"Authorization": f"Bearer {ADMIN}"}).status_code
        == 204
    )
