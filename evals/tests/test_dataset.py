import re

import pytest
from sfai_evals.dataset import load_expected, load_tasks

TASKS = load_tasks("medusa-v1")
ENTERPRISE = ("modules/rbac/", "modules/audit/", "providers/auth-oidc/")


def test_dataset_has_the_size_the_spec_asks_for() -> None:
    assert 20 <= len(TASKS) <= 40
    assert len({task.id for task in TASKS}) == len(TASKS)


def test_every_task_was_validated() -> None:
    expected = load_expected("medusa-v1")
    assert expected.keys() == {task.id for task in TASKS}
    assert all(result.fail_to_pass for result in expected.values())


@pytest.mark.parametrize("task", TASKS, ids=lambda task: task.id)
def test_spec_does_not_leak_the_solution(task) -> None:
    text = task.spec.model_dump_json()
    assert "TODO" not in text
    assert "packages/" not in text
    assert not re.search(r"\.(tsx?|jsx?|mjs)\b", text)
    for path in task.relevant_files:
        assert path.rsplit("/", 1)[-1].split(".")[0] not in text.split()


@pytest.mark.parametrize("task", TASKS, ids=lambda task: task.id)
def test_task_avoids_enterprise_licensed_code(task) -> None:
    paths = [task.package + "/", *task.relevant_files, *task.hidden_tests.files]
    assert not any(part in path for part in ENTERPRISE for path in paths)
