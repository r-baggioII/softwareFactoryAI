import re

import pytest
from sfai_evals.dataset import DATASETS, load_expected, load_target, load_tasks

DATASET = "whiteboard-v1"
TASKS = load_tasks(DATASET)


def test_dataset_has_the_size_the_spec_asks_for() -> None:
    assert 20 <= len(TASKS) <= 30
    assert len({task.id for task in TASKS}) == len(TASKS)


def test_target_is_described() -> None:
    target = load_target(DATASET)
    assert target.clone_url.endswith(f"{target.repo}.git")


def test_every_task_was_validated() -> None:
    expected = load_expected(DATASET)
    assert expected.keys() == {task.id for task in TASKS}
    assert all(result.fail_to_pass for result in expected.values())
    assert all(
        name.startswith(f"hidden-{task_id}-")
        for task_id, result in expected.items()
        for name in result.fail_to_pass
    )


@pytest.mark.parametrize("task", TASKS, ids=lambda task: task.id)
def test_hidden_tests_exist(task) -> None:
    for path in task.hidden_test_paths(DATASET):
        assert path.is_file()
        assert path.is_relative_to(DATASETS / DATASET)


@pytest.mark.parametrize("task", TASKS, ids=lambda task: task.id)
def test_spec_does_not_leak_the_solution(task) -> None:
    text = task.spec.model_dump_json()
    assert "TODO" not in text
    assert not re.search(r"\.(js|mjs|html|css|py)\b", text)
    assert "web/" not in text
    for edit in task.setup:
        for line in filter(None, (s.strip() for s in edit.old.splitlines())):
            assert len(line) < 25 or line not in text


@pytest.mark.parametrize("task", TASKS, ids=lambda task: task.id)
def test_bugs_and_features_match_their_spec(task) -> None:
    assert task.spec.type.value == task.kind
    assert task.spec.language == "es"
    assert {edit.file for edit in task.setup} <= set(task.relevant_files)
