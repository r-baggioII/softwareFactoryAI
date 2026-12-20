import pytest
from sfai_api.dev import WHITEABORD_TESTS
from sfai_evals.dataset import load_target, load_tasks
from sfai_evals.tests_run import SEP, parse_junit
from sfai_evals.workspace import apply_setup

REPORT = """<testsuites>
<testsuite name="app.spec.mjs">
<testcase name="passes" classname="app.spec.mjs"/>
<testcase name="fails" classname="app.spec.mjs"><failure message="x"/></testcase>
<testcase name="skipped" classname="app.spec.mjs"><skipped/></testcase>
<testcase name="group \u203a inner" classname="app.spec.mjs"/>
</testsuite>
</testsuites>
"""


def test_report_maps_full_names_to_results() -> None:
    assert parse_junit(REPORT) == {
        f"app.spec.mjs{SEP}passes": True,
        f"app.spec.mjs{SEP}fails": False,
        f"app.spec.mjs{SEP}group{SEP}inner": True,
    }


def test_the_dataset_matches_the_seeded_repository() -> None:
    target = load_target("whiteboard-v1")
    assert target.tests == WHITEABORD_TESTS
    assert target.tests.paths == ["tests", "playwright.config.mjs"]


def test_setup_needs_exactly_one_match(tmp_path) -> None:
    task = load_tasks("whiteboard-v1")[0]
    edit = task.setup[0]
    target = tmp_path / edit.file
    target.parent.mkdir(parents=True)
    target.write_text(f"{edit.old}\n")
    apply_setup(task, tmp_path)
    assert target.read_text() == f"{edit.new}\n"
    target.write_text(f"{edit.old}\n{edit.old}\n")
    with pytest.raises(ValueError, match="2 times"):
        apply_setup(task, tmp_path)
