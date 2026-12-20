"""Pull requests through the GitHub API: open drafts, mark them ready. Never merge."""

from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class PullRequest:
    number: int
    url: str
    draft: bool


class GitHub:
    def __init__(self, token: str, api: str, transport: httpx.BaseTransport | None = None):
        self._client = httpx.Client(
            base_url=api,
            transport=transport,
            timeout=30,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )

    @staticmethod
    def _pr(data: dict[str, object]) -> PullRequest:
        return PullRequest(
            number=int(str(data["number"])), url=str(data["html_url"]), draft=bool(data["draft"])
        )

    def open_or_update_draft(
        self, repo: str, branch: str, base: str, title: str, body: str
    ) -> PullRequest:
        owner = repo.split("/", 1)[0]
        found = self._client.get(
            f"/repos/{repo}/pulls", params={"head": f"{owner}:{branch}", "state": "open"}
        )
        found.raise_for_status()
        existing = found.json()
        if existing:
            number = existing[0]["number"]
            response = self._client.patch(
                f"/repos/{repo}/pulls/{number}", json={"title": title, "body": body}
            )
        else:
            response = self._client.post(
                f"/repos/{repo}/pulls",
                json={"title": title, "body": body, "head": branch, "base": base, "draft": True},
            )
        response.raise_for_status()
        return self._pr(response.json())

    def mark_ready(self, repo: str, branch: str) -> PullRequest:
        """Take the branch's open PR out of draft (spec §11: the Orchestrator, after QA).

        REST cannot do it; GraphQL's `markPullRequestReadyForReview` can. Nothing here merges.
        """
        owner = repo.split("/", 1)[0]
        found = self._client.get(
            f"/repos/{repo}/pulls", params={"head": f"{owner}:{branch}", "state": "open"}
        )
        found.raise_for_status()
        existing = found.json()
        if not existing:
            raise LookupError(f"no open pull request for {branch}")
        pr = existing[0]
        if pr["draft"]:
            response = self._client.post(
                "/graphql",
                json={
                    "query": (
                        "mutation($id: ID!) { markPullRequestReadyForReview("
                        "input: {pullRequestId: $id}) { pullRequest { isDraft } } }"
                    ),
                    "variables": {"id": pr["node_id"]},
                },
            )
            response.raise_for_status()
            errors = response.json().get("errors")
            if errors:
                raise RuntimeError(f"GitHub refused: {errors}")
            pr = {**pr, "draft": False}
        return self._pr(pr)
