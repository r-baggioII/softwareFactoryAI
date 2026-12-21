"""What the portal needs from the API (ADR 21): runs with QA's evidence, live events, CORS."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from sfai_api.db import AgentRunRow, get_engine
from sfai_api.settings import get_settings
from sqlalchemy.orm import Session

BODY = {
    "repo": "acme/shop",
    "spec": {
        "type": "change",
        "title": "Save, not Submit",
        "description": "The button should say Save.",
        "acceptance_criteria": [{"id": "AC1", "then": "the button says Save"}],
    },
}


def _item(client, headers) -> str:
    response = client.post("/workitems", json=BODY, headers=headers)
    assert response.status_code == 201
    return str(response.json()["id"])


def test_runs_show_the_developers_summary_and_qas_evidence(client, tenant, other_tenant, auth):
    me = auth(tenant)
    item = _item(client, me)
    with Session(get_engine()) as db:
        db.add_all(
            [
                AgentRunRow(
                    tenant_id=tenant,
                    workitem_id=UUID(item),
                    agent="developer",
                    iteration=1,
                    started_at=datetime(2026, 12, 21, 10, 0, tzinfo=UTC),
                    model_tier="medium",
                    outcome="pushed",
                    cost_usd=Decimal("0.01"),
                    result={
                        "summary": "Renamed the button.",
                        "tests": {"passed": 3, "failed": 0, "failures": []},
                    },
                ),
                AgentRunRow(
                    tenant_id=tenant,
                    workitem_id=UUID(item),
                    agent="qa",
                    iteration=1,
                    started_at=datetime(2026, 12, 21, 10, 5, tzinfo=UTC),
                    model_tier="medium",
                    outcome="reported",
                    result={
                        "report": {
                            "verdict": "pass",
                            "failures": [],
                            "criteria": [
                                {"id": "AC1", "status": "pass", "evidence": "the button says Save"}
                            ],
                        }
                    },
                ),
            ]
        )
        db.commit()
    runs = client.get(f"/workitems/{item}/runs", headers=me).json()
    assert [r["agent"] for r in runs] == ["developer", "qa"]
    assert runs[0]["summary"] == "Renamed the button." and runs[0]["tests"]["passed"] == 3
    assert runs[1]["verdict"] == "pass"
    assert runs[1]["criteria"] == [
        {"id": "AC1", "status": "pass", "evidence": "the button says Save"}
    ]
    assert client.get(f"/workitems/{item}/runs", headers=auth(other_tenant)).status_code == 404


def test_events_stream_the_work_item_and_its_audit_events(client, tenant, auth, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "events_poll_s", 0.05)
    monkeypatch.setattr(settings, "events_max_s", 0.3)  # it ends, as every 10 min
    me = auth(tenant)
    item = _item(client, me)
    with client.stream("GET", f"/workitems/{item}/events", headers=me) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        text = "".join(response.iter_text())
    blocks = [b for b in text.split("\n\n") if b.startswith("event:")]
    kinds = [b.split("\n")[0] for b in blocks]
    assert kinds.count("event: workitem") == 1  # sent once, then only when it changes
    audit = [json.loads(b.split("data: ", 1)[1]) for b in blocks if b.startswith("event: audit")]
    assert [e["action"] for e in audit] == ["workitem.created"]


def test_events_need_the_owners_tenant(client, tenant, other_tenant, auth):
    item = _item(client, auth(tenant))
    assert client.get(f"/workitems/{item}/events", headers=auth(other_tenant)).status_code == 404


def test_only_the_portals_origin_gets_cors(client):
    asked = {
        "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "authorization",
    }
    ok = client.options("/workitems", headers={"Origin": "http://localhost:13100", **asked})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:13100"
    other = client.options("/workitems", headers={"Origin": "http://evil.test", **asked})
    assert "access-control-allow-origin" not in other.headers


def test_repositories_are_the_tenants(client, tenant, other_tenant, auth):
    assert client.get("/repositories", headers=auth(tenant)).json() == ["acme/shop"]
    assert client.get("/repositories").status_code == 401
