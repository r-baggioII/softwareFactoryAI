"""The mirror's pre-receive hook: the last word on what an agent may push.

The proxy runs ``git http-backend`` with the run's limits in the environment. Git runs
this hook before it updates any ref, with the new objects still in quarantine.
"""

import json
import os
import subprocess
import sys

from sfai_git_proxy.rules import ZERO_SHA, blocked_paths


def _git(*args: str) -> str:
    return subprocess.run(  # noqa: S603  # fixed arguments, no shell
        ["git", *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def changed_files(base_ref: str, new: str) -> list[str]:
    try:
        base = _git("merge-base", base_ref, new).strip()
    except subprocess.CalledProcessError:
        base = ""
    if base:
        out = _git("diff", "--name-only", "-z", base, new)
    else:  # no shared history: every file of the pushed tree counts
        out = _git("ls-tree", "-r", "--name-only", "-z", new)
    return [path for path in out.split("\0") if path]


def check(lines: list[str], allowed_ref: str, base_ref: str, globs: list[str]) -> list[str]:
    errors = []
    for line in lines:
        if not line.strip():
            continue
        _old, new, ref = line.split()
        if ref != allowed_ref:
            errors.append(f"refused {ref}: this run may push only to {allowed_ref}")
            continue
        if new == ZERO_SHA:
            errors.append(f"refused deleting {ref}")
            continue
        blocked = blocked_paths(changed_files(base_ref, new), globs)
        if blocked:
            errors.append("refused: these paths need a human: " + ", ".join(blocked))
    return errors


def main() -> None:
    allowed = os.environ.get("SFAI_ALLOWED_REF", "")
    base = os.environ.get("SFAI_BASE_REF", "refs/heads/main")
    globs = json.loads(os.environ.get("SFAI_BLOCKED", "[]"))
    if not allowed:
        print("refused: pushes are accepted only through the Git proxy", file=sys.stderr)
        sys.exit(1)
    errors = check(sys.stdin.read().splitlines(), allowed, base, globs)
    for error in errors:
        print(error, file=sys.stderr)
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
