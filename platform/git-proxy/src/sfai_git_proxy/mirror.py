"""Bare mirrors of the target repos. Sandboxes clone and push here, never to GitHub."""

import base64
import os
import subprocess
import sys
from pathlib import Path

from sfai_git_proxy.settings import Settings

HOOK = """#!/bin/sh
exec '{python}' -m sfai_git_proxy.hook
"""


class GitError(RuntimeError):
    pass


def _auth_env(settings: Settings) -> dict[str, str]:
    """Credentials for upstream, passed in the environment: never in argv or on disk."""
    env = {"GIT_TERMINAL_PROMPT": "0"}
    if settings.github_token is not None and settings.upstream_url.startswith("https://"):
        pair = f"x-access-token:{settings.github_token.get_secret_value()}".encode()
        env |= {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.extraHeader",
            "GIT_CONFIG_VALUE_0": "Authorization: Basic " + base64.b64encode(pair).decode(),
        }
    return env


def git(*args: str, cwd: Path, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(  # noqa: S603  # fixed arguments, no shell
        ["git", *args],  # noqa: S607
        cwd=cwd,
        env={**os.environ, **(env or {})},
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        raise GitError(result.stderr.strip() or f"git {args[0]} failed")
    return result.stdout


def mirror_path(settings: Settings, repo: str) -> Path:
    return settings.data_dir / "repos" / f"{repo}.git"


def ensure_mirror(settings: Settings, repo: str) -> Path:
    """Create the mirror if needed, then fetch the upstream branches."""
    path = mirror_path(settings, repo)
    if not (path / "HEAD").exists():
        path.mkdir(parents=True, exist_ok=True)
        git("init", "--quiet", "--bare", cwd=path)
        git("config", "http.receivepack", "true", cwd=path)
        git("config", "receive.denyDeletes", "true", cwd=path)
        git("remote", "add", "upstream", settings.upstream_url.format(repo=repo), cwd=path)
        hook = path / "hooks" / "pre-receive"
        hook.write_text(HOOK.format(python=sys.executable))
        hook.chmod(0o755)
    git(
        *("fetch", "--quiet", "--prune", "upstream", "+refs/heads/*:refs/heads/*"),
        cwd=path,
        env=_auth_env(settings),
    )
    return path


def ref_sha(path: Path, ref: str) -> str | None:
    try:
        return git("rev-parse", "--verify", "--quiet", ref, cwd=path).strip() or None
    except GitError:
        return None


def set_head(path: Path, branch: str) -> None:
    """The branch a clone checks out."""
    git("symbolic-ref", "HEAD", f"refs/heads/{branch}", cwd=path)


def archive(path: Path, sha: str) -> bytes:
    """The tree at a commit, as a tar: what a preview serves (ADR 14)."""
    result = subprocess.run(  # noqa: S603  # fixed arguments, no shell
        ["git", "archive", "--format=tar", sha],  # noqa: S607
        cwd=path,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise GitError(result.stderr.decode(errors="replace").strip() or "git archive failed")
    return result.stdout


class FileTooLarge(GitError):
    pass


def read_blob(path: Path, sha: str, file: str, limit: int) -> bytes | None:
    """One file at a commit, or None if the commit has no such file (MCP read_file, ADR 17)."""
    spec = f"{sha}:{file}"
    kind = subprocess.run(  # noqa: S603  # fixed arguments, no shell
        ["git", "cat-file", "-t", spec],  # noqa: S607
        cwd=path, capture_output=True, text=True, check=False,
    )  # fmt: skip
    if kind.returncode or kind.stdout.strip() != "blob":
        return None
    size = int(git("cat-file", "-s", spec, cwd=path).strip())
    if size > limit:
        raise FileTooLarge(f"{file} has {size} bytes; the limit is {limit}")
    result = subprocess.run(  # noqa: S603  # fixed arguments, no shell
        ["git", "cat-file", "blob", spec],  # noqa: S607
        cwd=path, capture_output=True, check=False,
    )  # fmt: skip
    if result.returncode:
        raise GitError(result.stderr.decode(errors="replace").strip() or "git cat-file failed")
    return result.stdout


def push_upstream(settings: Settings, repo: str, ref: str) -> None:
    git(
        *("push", "--quiet", "upstream", f"+{ref}:{ref}"),
        cwd=mirror_path(settings, repo),
        env=_auth_env(settings),
    )
