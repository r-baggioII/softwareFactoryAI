"""The demo's fault injection (ADR 18): a known bug for QA to catch, once per Work Item.

After the Developer's first green run, the platform undoes the Developer's changes outside
the repository's test paths and pushes that as a commit of its own on `ai/<id>`, through the
Git proxy like any push. The Developer's tests stay, so the suite and QA have something to
fail on; the next Developer iteration gets QA's report and has to put the code back.
Only when the workflow's input asks for it (`demo_fault`), which the API allows only off
production.
"""

import base64
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit
from uuid import UUID

from sfai_developer.git_proxy import ProxyRun

from sfai_orchestrator.types import Fault

AUTHOR = ["-c", "user.name=SFAI demo", "-c", "user.email=demo@sfai.invalid"]
MESSAGE = (
    "Demo: undo the Developer's code changes (fault injection, ADR 18)\n\n"
    "The platform injected this bug on purpose for the M3 demo: QA must catch it."
)


class FaultError(RuntimeError):
    pass


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(  # noqa: S603  # argument list, no shell
        ["git", *args],  # noqa: S607
        cwd=repo, env={**os.environ, **(env or {})}, capture_output=True, text=True,
        check=False, timeout=300,
    )  # fmt: skip
    if result.returncode:
        raise FaultError(f"git {args[0]}: {result.stderr.strip()[:500]}")
    return result.stdout


def _under(path: str, roots: list[str]) -> bool:
    return any(path == r.rstrip("/") or path.startswith(r.rstrip("/") + "/") for r in roots)


def undo_code_changes(repo: Path, base: str, test_paths: list[str]) -> list[str]:
    """Put every file changed since `base`, outside the test paths, back as it was."""
    out = _git(repo, "diff", "--name-status", "-z", "--no-renames", base, "HEAD")
    fields = [f for f in out.split("\0") if f]
    undone: list[str] = []
    for status, path in zip(fields[::2], fields[1::2], strict=True):
        if _under(path, test_paths):
            continue
        if status == "A":
            _git(repo, "rm", "--quiet", "--", path)
        else:  # modified, deleted, type changed: the base's version comes back
            _git(repo, "checkout", base, "--", path)
        undone.append(path)
    return sorted(undone)


class RunProxy(Protocol):
    def register(self, workitem_id: UUID, repo: str, base_branch: str) -> ProxyRun: ...

    def revoke(self, workitem_id: UUID) -> None: ...


def inject(
    proxy: RunProxy,
    git_proxy_url: str,
    workitem_id: UUID,
    repo: str,
    base_branch: str,
    test_paths: list[str],
) -> Fault:
    """Clone the Work Item's branch through the Git proxy, undo, commit and push."""
    run = proxy.register(workitem_id, repo, base_branch)
    branch = f"ai/{workitem_id}"
    basic = base64.b64encode(f"x:{run.token}".encode()).decode()
    env = {
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.extraHeader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
    }
    url = git_proxy_url.rstrip("/") + urlsplit(run.clone_url).path
    try:
        with tempfile.TemporaryDirectory(prefix="sfai-fault-") as tmp:
            repo_dir = Path(tmp) / "repo"
            _git(Path(tmp), "clone", "--quiet", url, str(repo_dir), env=env)
            _git(repo_dir, "checkout", "--quiet", "-B", branch, f"origin/{branch}")
            base = _git(repo_dir, "merge-base", f"origin/{base_branch}", "HEAD").strip()
            undone = undo_code_changes(repo_dir, base, test_paths)
            if not undone:
                return Fault(undone=[])
            _git(repo_dir, *AUTHOR, "commit", "--quiet", "-m", MESSAGE)
            _git(repo_dir, "push", "--quiet", "origin", f"HEAD:refs/heads/{branch}", env=env)
            return Fault(undone=undone, commit=_git(repo_dir, "rev-parse", "HEAD").strip())
    finally:
        proxy.revoke(workitem_id)
