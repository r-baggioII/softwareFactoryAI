"""Notes agents leave through MCP (ADR 17), as the API shows them."""

from uuid import UUID

from sfai_api.db import WorkItemNoteRow, get_engine
from sqlalchemy.orm import Session

BODY = {
    "repo": "acme/shop",
    "spec": {
        "type": "bug",
        "title": "Total is wrong",
        "description": "The cart total ignores the discount.",
        "acceptance_criteria": [{"id": "AC1", "then": "the total includes the discount"}],
        "reproduction_steps": ["Add an item"],
    },
}


def test_notes_are_listed_oldest_first_for_the_owner_only(
    client, tenant, other_tenant, auth
) -> None:
    created = client.post("/workitems", json=BODY, headers=auth(tenant)).json()
    item = UUID(created["id"])
    with Session(get_engine()) as db:
        for text in ["first", "second"]:
            db.add(WorkItemNoteRow(tenant_id=tenant, workitem_id=item, author="agent:developer",
                                   text=text))  # fmt: skip
            db.commit()
    notes = client.get(f"/workitems/{item}/notes", headers=auth(tenant)).json()
    assert [(n["author"], n["text"]) for n in notes] == [
        ("agent:developer", "first"),
        ("agent:developer", "second"),
    ]
    assert client.get(f"/workitems/{item}/notes", headers=auth(other_tenant)).status_code == 404
