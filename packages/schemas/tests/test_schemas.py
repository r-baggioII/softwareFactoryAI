from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sfai_schemas import Spec, TestConfig, WorkItem, WorkItemCreate
from sfai_schemas.export import bundle

CHANGE = {
    "type": "change",
    "title": "Rename button",
    "description": "The label is confusing.",
    "acceptance_criteria": [{"id": "AC1", "then": "the button says Save"}],
}


def test_minimal_spec_uses_defaults() -> None:
    spec = Spec.model_validate(CHANGE)
    assert spec.language == "en"
    assert spec.out_of_scope == []


@pytest.mark.parametrize(
    "override",
    [
        {"acceptance_criteria": []},
        {"acceptance_criteria": [{"id": "AC1", "then": "a"}, {"id": "AC1", "then": "b"}]},
        {"acceptance_criteria": [{"id": "first", "then": "a"}]},
        {"acceptance_criteria": [{"id": "AC1", "then": "   "}]},
        {"title": ""},
        {"type": "refactor"},
        {"unknown": 1},
    ],
)
def test_invalid_specs_are_rejected(override: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Spec.model_validate(CHANGE | override)


def test_bug_requires_reproduction_steps() -> None:
    with pytest.raises(ValidationError, match="reproduction_steps"):
        Spec.model_validate(CHANGE | {"type": "bug", "reproduction_steps": [" "]})
    Spec.model_validate(CHANGE | {"type": "bug", "reproduction_steps": ["Open the page"]})


def test_tenant_cannot_be_sent_by_the_client() -> None:
    with pytest.raises(ValidationError):
        WorkItemCreate.model_validate({"repo": "a/b", "spec": CHANGE, "tenant_id": str(uuid4())})


def test_work_item_round_trips_as_json() -> None:
    now = datetime.now(UTC)
    item = WorkItem.model_validate(
        {
            "id": uuid4(),
            "tenant_id": uuid4(),
            "repo": "a/b",
            "created_by": uuid4(),
            "state": "draft",
            "spec": CHANGE,
            "spec_version": 1,
            "budget_usd": "2.00",
            "trace_id": "0" * 31 + "1",
            "created_at": now,
            "updated_at": now,
        }
    )
    assert WorkItem.model_validate_json(item.model_dump_json()) == item


def test_bundle_contains_every_contract() -> None:
    definitions = bundle()["$defs"]
    assert isinstance(definitions, dict)
    assert {"Spec", "WorkItem", "AuditEvent", "Classification"} <= definitions.keys()


@pytest.mark.parametrize(
    "report", ["/etc/junit.xml", "../junit.xml", "a/../../b.xml", "out dir/j.xml", "$(x).xml"]
)
def test_test_report_stays_inside_the_repository(report: str) -> None:
    with pytest.raises(ValidationError):
        TestConfig(command="pytest", report=report)


def test_test_config_accepts_a_relative_report() -> None:
    config = TestConfig(command="pytest --junitxml=out/junit.xml", report="out/junit.xml")
    assert config.report == "out/junit.xml"
