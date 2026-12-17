"""Which refs and paths an agent's push may touch."""

import re
from functools import lru_cache
from pathlib import Path

import yaml

ZERO_SHA = "0" * 40


def branch_for(workitem_id: str) -> str:
    return f"ai/{workitem_id}"


def _glob_to_regex(glob: str) -> re.Pattern[str]:
    out = []
    i = 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif glob.startswith("**", i):
            out.append(".*")
            i += 2
        elif glob[i] == "*":
            out.append("[^/]*")
            i += 1
        elif glob[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(glob[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def blocked_globs(rules_file: Path, repo: str) -> list[str]:
    data = yaml.safe_load(rules_file.read_text()) or {}
    repo_rules = (data.get("repos") or {}).get(repo) or {}
    return [*data.get("blocked", []), *repo_rules.get("blocked", [])]


@lru_cache(maxsize=256)
def _compiled(globs: tuple[str, ...]) -> list[re.Pattern[str]]:
    return [_glob_to_regex(glob) for glob in globs]


def blocked_paths(paths: list[str], globs: list[str]) -> list[str]:
    patterns = _compiled(tuple(globs))
    return [path for path in paths if any(p.match(path) for p in patterns)]
