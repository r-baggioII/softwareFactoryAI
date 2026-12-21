"""The demo's fault injection (ADR 18) with real git: a bare repository plays the Git proxy."""

import subprocess
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sfai_developer.git_proxy import ProxyRun
from sfai_orchestrator.fault import MESSAGE, inject, undo_code_changes


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd, check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip


def write(root: Path, files: dict[str, str]) -> None:
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)


@pytest.fixture
def upstream(tmp_path: Path) -> tuple[Path, UUID]:
    """main, then the Developer's branch: code changed, added and deleted; a test added."""
    item = uuid4()
    bare = tmp_path / "upstream.git"
    git(tmp_path, "init", "--quiet", "--bare", "--initial-branch=main", str(bare))
    work = tmp_path / "work"
    git(tmp_path, "clone", "--quiet", str(bare), str(work))
    write(work, {"web/app.js": "v1\n", "web/old.js": "old\n", "tests/a.spec.mjs": "a\n"})
    git(work, "add", ".")
    git(work, "commit", "--quiet", "-m", "base")
    git(work, "push", "--quiet", "origin", "HEAD:main")
    git(work, "checkout", "--quiet", "-b", f"ai/{item}")
    write(work, {"web/app.js": "v2: search\n", "web/search.js": "new\n",
                 "tests/search.spec.mjs": "checks search\n"})  # fmt: skip
    (work / "web" / "old.js").unlink()
    git(work, "add", "-A")
    git(work, "commit", "--quiet", "-m", "the Developer's change")
    git(work, "push", "--quiet", "origin", f"HEAD:ai/{item}")
    return bare, item


class FakeProxy:
    def __init__(self, bare: Path) -> None:
        self.bare = bare
        self.revoked: list[UUID] = []

    def register(self, workitem_id: UUID, repo: str, base_branch: str) -> ProxyRun:
        return ProxyRun(token="t", clone_url=f"http://proxy{self.bare}", branch=f"ai/{workitem_id}",
                        base_sha="x")  # fmt: skip

    def revoke(self, workitem_id: UUID) -> None:
        self.revoked.append(workitem_id)


def test_inject_undoes_the_code_keeps_the_tests_and_pushes(
    upstream: tuple[Path, UUID], tmp_path: Path
) -> None:
    bare, item = upstream
    proxy = FakeProxy(bare)
    fault = inject(proxy, "file://localhost", item, "acme/board", "main", ["tests"])
    assert fault.undone == ["web/app.js", "web/old.js", "web/search.js"]
    assert proxy.revoked == [item]  # the run's token is revoked, whatever happens
    check = tmp_path / "check"
    git(tmp_path, "clone", "--quiet", "--branch", f"ai/{item}", str(bare), str(check))
    assert git(check, "rev-parse", "HEAD").strip() == fault.commit
    assert (check / "web" / "app.js").read_text() == "v1\n"  # modified: back to main's
    assert (check / "web" / "old.js").read_text() == "old\n"  # deleted: back
    assert not (check / "web" / "search.js").exists()  # added: removed
    assert (check / "tests" / "search.spec.mjs").exists()  # the Developer's test stays
    assert git(check, "log", "-1", "--format=%B").strip() == MESSAGE.strip()


def test_a_second_injection_finds_nothing_to_undo(upstream: tuple[Path, UUID]) -> None:
    bare, item = upstream
    inject(FakeProxy(bare), "file://localhost", item, "acme/board", "main", ["tests"])
    again = inject(FakeProxy(bare), "file://localhost", item, "acme/board", "main", ["tests"])
    assert again.undone == [] and again.commit is None


def test_undo_respects_every_test_path(tmp_path: Path) -> None:
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "--quiet", "--initial-branch=main")
    write(repo, {"app.js": "1\n", "playwright.config.mjs": "a\n"})
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "base")
    write(repo, {"app.js": "2\n", "playwright.config.mjs": "b\n", "testsuite/x.js": "x\n"})
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", "change")
    base = git(repo, "rev-parse", "HEAD~1").strip()
    undone = undo_code_changes(repo, base, ["tests", "playwright.config.mjs"])
    # `testsuite/` is not under `tests`: a prefix of a name is not a folder.
    assert undone == ["app.js", "testsuite/x.js"]
