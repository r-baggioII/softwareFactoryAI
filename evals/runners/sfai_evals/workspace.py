"""Build the working trees a task needs: the starting point an agent sees, and test runs."""

import shutil
import subprocess
from pathlib import Path

from sfai_evals.dataset import EvalTask, Target

ROOT = Path(__file__).parents[3]
WORK = ROOT / ".work"
HIDDEN_PREFIX = "hidden-"


def _git(*args: str, cwd: Path | None = None) -> str:
    result = subprocess.run(  # noqa: S603  # fixed arguments, no shell
        ["git", *args],  # noqa: S607
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def target_clone(target: Target) -> Path:
    """A local clone of the target repo, used only to read commits."""
    path = WORK / "targets" / target.repo.replace("/", "__")
    if not (path / ".git").exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        _git("clone", "--quiet", "--no-checkout", target.clone_url, str(path))
    return path


def ensure_commit(clone: Path, sha: str) -> None:
    try:
        _git("cat-file", "-e", f"{sha}^{{commit}}", cwd=clone)
    except subprocess.CalledProcessError:
        _git("fetch", "--quiet", "origin", sha, cwd=clone)


def export_commit(clone: Path, sha: str, dest: Path) -> None:
    """Write the files of ``sha`` into an empty ``dest``, without git history."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    archive = subprocess.run(  # noqa: S603
        ["git", "archive", sha],  # noqa: S607
        cwd=clone,
        check=True,
        capture_output=True,
    )
    subprocess.run(["tar", "-x", "-C", str(dest)], input=archive.stdout, check=True)  # noqa: S603, S607


def apply_setup(task: EvalTask, tree: Path) -> None:
    for edit in task.setup:
        path = tree / edit.file
        text = path.read_text()
        count = text.count(edit.old)
        if count != 1:
            raise ValueError(f"{task.id}: setup text occurs {count} times in {edit.file}")
        path.write_text(text.replace(edit.old, edit.new))


def add_hidden_tests(task: EvalTask, dataset: str, tree: Path) -> list[str]:
    """Copy the hidden tests next to the repo's tests. Returns their paths in the tree."""
    added = []
    for source in task.hidden_test_paths(dataset):
        rel = f"tests/{HIDDEN_PREFIX}{task.id}-{source.name}"
        shutil.copyfile(source, tree / rel)
        added.append(rel)
    return added


def starting_tree(task: EvalTask, target: Target, dest: Path) -> None:
    """The code an agent starts from: setup applied, one commit, no history to dig in."""
    clone = target_clone(target)
    ensure_commit(clone, task.base_commit)
    export_commit(clone, task.base_commit, dest)
    apply_setup(task, dest)
    _git("init", "--quiet", "--initial-branch=main", cwd=dest)
    _git("add", "--all", cwd=dest)
    _git(
        *("-c", "user.name=sfai", "-c", "user.email=sfai@localhost"),
        *("commit", "--quiet", "-m", "Starting point"),
        cwd=dest,
    )


def reference_tree(task: EvalTask, target: Target, dest: Path) -> None:
    """The reference solution, shaped like the starting tree: the base commit, no history."""
    clone = target_clone(target)
    ensure_commit(clone, task.base_commit)
    export_commit(clone, task.base_commit, dest)
    _git("init", "--quiet", "--initial-branch=main", cwd=dest)
    _git("add", "--all", cwd=dest)
    _git(
        *("-c", "user.name=sfai", "-c", "user.email=sfai@localhost"),
        *("commit", "--quiet", "-m", "Starting point"),
        cwd=dest,
    )
