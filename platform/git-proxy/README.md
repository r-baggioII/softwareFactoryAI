# Git proxy

The only service with a GitHub credential (spec §7.8). Sandboxes clone and push here over
HTTP; the proxy pushes accepted branches to GitHub and opens draft PRs.

- `POST /runs` (admin token): registers a run for a Work Item and returns a token valid for
  one repository and the branch `ai/<workitem-id>`.
- `/git/<owner>/<repo>.git` (run token as the HTTP password): git smart HTTP over a bare
  mirror. The mirror's pre-receive hook refuses other refs, deletions and blocked paths
  ([rules.yaml](rules.yaml)).
- `POST /runs/<id>/pull-request` (admin token): opens or updates the draft PR.
- `DELETE /runs/<id>` (admin token): revokes the run's token.

- `GET /archive?repo=…&branch=ai/<uuid>` (admin token): the branch's tree as a tar, for its
  preview (ADR 14).
- `POST /pull-requests/ready` (admin token): the Orchestrator takes an `ai/<uuid>` branch's PR
  out of draft after QA passes (ADR 13).

There is no call to merge.

Configuration, from the environment: `SFAI_GIT_PROXY_ADMIN_TOKEN` and
`SFAI_GIT_PROXY_GITHUB_TOKEN` (in Compose it reads `SFAI_GITHUB_TOKEN` from `.env`). The
token is a fine-grained one limited to the target repos, with Contents and Pull requests
set to read and write.

```bash
docker compose up -d --build git-proxy
.tools/bin/uv run pytest platform/git-proxy   # uses local repos and a fake GitHub
```
