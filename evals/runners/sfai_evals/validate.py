"""Prove that every eval task is sound by replaying it in the sandbox image.

At the base commit every hidden test must pass. With the task's setup applied, at least
one hidden test must fail and the repo's own tests must still pass, so the problem can
only be found from the Spec. The result is ``expected.json``.
"""

import argparse
import sys

from sfai_evals.dataset import (
    EvalTask,
    Expected,
    load_expected,
    load_target,
    load_tasks,
    save_expected,
)
from sfai_evals.tests_run import SEP, run_tests
from sfai_evals.workspace import (
    HIDDEN_PREFIX,
    WORK,
    add_hidden_tests,
    apply_setup,
    ensure_commit,
    export_commit,
    target_clone,
)


def _is_hidden(name: str, task: EvalTask | None = None) -> bool:
    prefix = f"{HIDDEN_PREFIX}{task.id}-" if task else HIDDEN_PREFIX
    return name.split(SEP, 1)[0].startswith(prefix)


def validate(dataset: str, only: set[str] | None = None) -> int:
    target = load_target(dataset)
    tasks = [t for t in load_tasks(dataset) if not only or t.id in only]
    clone = target_clone(target)
    work = WORK / "validate" / dataset
    expected = load_expected(dataset)
    problems = 0

    # One run at each base commit with every hidden test: the reference solution.
    reference: dict[str, bool] = {}
    for base in sorted({t.base_commit for t in tasks}):
        ensure_commit(clone, base)
        tree = work / f"base-{base[:12]}"
        export_commit(clone, base, tree)
        for task in tasks:
            if task.base_commit == base:
                add_hidden_tests(task, dataset, tree)
        statuses, log = run_tests(tree, target.image, target.tests)
        if not statuses:
            print(f"base {base[:12]}: no test results\n{log[-3000:]}")
            return 1
        reference |= statuses

    for task in tasks:
        tree = work / task.id
        export_commit(clone, task.base_commit, tree)
        apply_setup(task, tree)
        add_hidden_tests(task, dataset, tree)
        statuses, log = run_tests(tree, target.image, target.tests)
        (work / f"{task.id}.log").write_text(log)
        hidden = {n: ok for n, ok in statuses.items() if _is_hidden(n, task)}
        visible = {n: ok for n, ok in statuses.items() if not _is_hidden(n)}
        broken_reference = [n for n in hidden if not reference.get(n)]
        fail_to_pass = sorted(n for n, ok in hidden.items() if not ok and reference.get(n))
        visible_failing = sorted(n for n, ok in visible.items() if not ok)
        issues = []
        if not statuses:
            issues.append("no test results")
        if broken_reference:
            issues.append(f"hidden tests fail at the base commit: {broken_reference}")
        if not fail_to_pass:
            issues.append("no hidden test fails after setup")
        if visible_failing:
            issues.append(f"repo tests fail after setup: {visible_failing}")
        if issues:
            problems += 1
            print(f"{task.id}: INVALID: " + "; ".join(issues))
            expected.pop(task.id, None)
            continue
        pass_to_pass = sorted(n for n, ok in statuses.items() if ok and n not in fail_to_pass)
        expected[task.id] = Expected(fail_to_pass=fail_to_pass, pass_to_pass=pass_to_pass)
        print(f"{task.id}: ok, {len(fail_to_pass)} fail to pass, {len(pass_to_pass)} pass to pass")
    save_expected(dataset, expected)
    return 1 if problems else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default="whiteboard-v1")
    parser.add_argument("--only", nargs="*", help="task ids")
    args = parser.parse_args()
    sys.exit(validate(args.dataset, set(args.only) if args.only else None))


if __name__ == "__main__":
    main()
