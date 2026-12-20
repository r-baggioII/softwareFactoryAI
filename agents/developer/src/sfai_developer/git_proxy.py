"""Client for the Git proxy's admin API. The runner never talks to GitHub itself."""

from dataclasses import dataclass
from uuid import UUID

import httpx


@dataclass(frozen=True)
class ProxyRun:
    token: str
    clone_url: str
    branch: str
    base_sha: str


class GitProxy:
    def __init__(self, url: str, admin_token: str, transport: httpx.BaseTransport | None = None):
        self._http = httpx.Client(
            base_url=url,
            transport=transport,
            timeout=120,
            headers={"Authorization": f"Bearer {admin_token}"},
        )

    def register(self, workitem_id: UUID, repo: str, base_branch: str) -> ProxyRun:
        response = self._http.post(
            "/runs",
            json={"workitem_id": str(workitem_id), "repo": repo, "base_branch": base_branch},
        )
        response.raise_for_status()
        return ProxyRun(**response.json())

    def open_draft_pr(self, workitem_id: UUID, title: str, body: str) -> str:
        response = self._http.post(
            f"/runs/{workitem_id}/pull-request", json={"title": title, "body": body}
        )
        response.raise_for_status()
        return str(response.json()["url"])

    def revoke(self, workitem_id: UUID) -> None:
        self._http.delete(f"/runs/{workitem_id}").raise_for_status()

    def mark_ready(self, repo: str, branch: str) -> str:
        """Take the branch's PR out of draft. Only the Orchestrator calls this, after QA."""
        response = self._http.post("/pull-requests/ready", json={"repo": repo, "branch": branch})
        response.raise_for_status()
        return str(response.json()["url"])

    def archive(self, repo: str, branch: str) -> tuple[bytes, str]:
        """An agent branch's tree as a tar, and its commit: what a preview serves."""
        response = self._http.get("/archive", params={"repo": repo, "branch": branch})
        response.raise_for_status()
        return response.content, response.headers["x-commit"]

    def read_file(self, repo: str, branch: str, path: str) -> bytes | None:
        """One file of a branch (at most 1 MB), or None if it has no such file or branch."""
        response = self._http.get("/file", params={"repo": repo, "branch": branch, "path": path})
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.content
