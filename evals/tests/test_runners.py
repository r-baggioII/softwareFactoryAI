import pytest
from sfai_evals.dataset import load_tasks
from sfai_evals.tests_run import SEP, parse_report
from sfai_evals.workspace import apply_setup

REPORT = {
    "suites": [
        {
            "title": "app.spec.mjs",
            "specs": [
                {"title": "passes", "tests": [{"status": "expected"}]},
                {"title": "flaky", "tests": [{"status": "flaky"}]},
                {"title": "fails", "tests": [{"status": "unexpected"}]},
                {"title": "skipped", "tests": [{"status": "skipped"}]},
            ],
            "suites": [
                {"title": "group", "specs": [{"title": "inner", "tests": [{"status": "expected"}]}]}
            ],
        }
    ]
}


def test_report_maps_full_names_to_results() -> None:
    assert parse_report(REPORT) == {
        f"app.spec.mjs{SEP}passes": True,
        f"app.spec.mjs{SEP}flaky": True,
        f"app.spec.mjs{SEP}fails": False,
        f"app.spec.mjs{SEP}group{SEP}inner": True,
    }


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

