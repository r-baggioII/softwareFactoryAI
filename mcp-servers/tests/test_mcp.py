"""The MCP servers on a free port, on the test database, with a fake embedder and Git proxy.

The client is the MCP SDK's own, over Streamable HTTP, as OpenCode is in a sandbox.
"""

import asyncio
import hashlib
import re
import socket
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import httpx2
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError
from sfai_api import audit
from sfai_api.db import (
    EMBEDDING_DIMENSIONS,
    AgentRunRow,
    ChunkEmbedding,
    CodeChunk,
    CodeSnapshot,
    Repository,
    Tenant,
    WorkItemNoteRow,
    WorkItemRow,
    get_engine,
)
from sfai_api.run_tokens import mint
from sfai_mcp.app import build_app
from sfai_mcp.gateway import Platform
from sfai_schemas import RunClaims
from sqlalchemy.orm import Session

ROOT = Path(__file__).parents[2]
SECRET = "mcp-test-secret-that-is-at-least-32-chars"
REPO = "acme/board"
SPEC = {
    "type": "bug",
    "title": "Zoom has no limit",
    "description": "Zooming in never stops.",
    "acceptance_criteria": [{"id": "AC1", "then": "zoom stays between 10% and 600%"}],
}
CHUNKS = [
    (
        "web/js/zoom.js",
        "function",
        "clampZoom",
        "function clampZoom(level) {\n  return Math.min(6, Math.max(0.1, level)); // zoom limit\n}",
    ),
    (
        "web/js/board.js",
        "class",
        "Board",
        "class Board {\n  count() { return this.elements.length; }\n}",
    ),
    ("web/js/board.js", "method", "Board.zoomTo", "zoomTo(level) {\n  this.zoom = level;\n}"),
    ("docs/zoom.md", "block", None, "# Zoom\n\nThe zoom goes from 10% to 600%."),
    ("README.md", "block", None, "# Whiteboard\n\nDraw elements on a board."),
]
FILES = {
    ("main", "web/js/zoom.js"): b"function clampZoom(level) {}\n",
    ("main", "docs/zoom.md"): b"# Zoom\n\nThe zoom goes from 10% to 600%.\n",
    ("main", "logo.png"): b"\x89PNG\r\n\x1a\n\xff\xfe",
}


class FakeEmbedder:
    model_id = "fake-words-v1"

    def __init__(self) -> None:
        self.down = False

    def vector(self, text: str) -> list[float]:
        v = [0.0] * EMBEDDING_DIMENSIONS
        for word in re.findall(r"[a-z]{3,}", text.lower()):
            v[int(hashlib.sha256(word.encode()).hexdigest(), 16) % EMBEDDING_DIMENSIONS] += 1.0
        return v

    def embed_query(self, text: str) -> list[float]:
        if self.down:
            raise httpx.ConnectError("the embedder is off")
        return self.vector(text)


class FakeFiles:
    def __init__(self) -> None:
        self.files = dict(FILES)
        self.reads: list[tuple[str, str, str]] = []

    def read_file(self, repo: str, branch: str, path: str) -> bytes | None:
        self.reads.append((repo, branch, path))
        return self.files.get((branch, path))


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def platform() -> Platform:
    command.upgrade(Config(ROOT / "apps/api/alembic.ini"), "head")
    return Platform(
        engine=get_engine(), embedder=FakeEmbedder(), files=FakeFiles(), token_secret=SECRET
    )


@pytest.fixture(scope="module")
def url(platform: Platform) -> Iterator[str]:
    port = _free_port()
    app = build_app(platform, ["127.0.0.1:*"])
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(5)


def _tenant(platform: Platform, *, indexed: bool = True) -> tuple[UUID, UUID]:
    tenant_id, item_id = uuid4(), uuid4()
    embedder = platform.embedder
    assert isinstance(embedder, FakeEmbedder)
    with Session(platform.engine) as db:
        db.add(Tenant(id=tenant_id, name=f"tenant-{tenant_id}"))
        db.flush()
        db.add(
            Repository(
                tenant_id=tenant_id,
                full_name=REPO,
                default_branch="main",
                test_command="true",
                test_report="junit.xml",
            )
        )
        db.flush()
        db.add(
            WorkItemRow(
                id=item_id,
                tenant_id=tenant_id,
                repo=REPO,
                created_by=uuid4(),
                state="developing",
                spec=SPEC,
                budget_usd=2,
                trace_id="cd" * 16,
            )
        )
        if indexed:
            snapshot = CodeSnapshot(
                tenant_id=tenant_id, repo=REPO, commit_sha="c1", files=4, chunks=len(CHUNKS)
            )
            db.add(snapshot)
            db.flush()
            for i, (path, kind, symbol, text) in enumerate(CHUNKS):
                digest = hashlib.sha256(f"{tenant_id}{i}".encode()).hexdigest()
                db.add(
                    CodeChunk(
                        tenant_id=tenant_id,
                        snapshot_id=snapshot.id,
                        path=path,
                        start_line=1,
                        end_line=text.count("\n") + 1,
                        kind=kind,
                        symbol=symbol,
                        content_hash=digest,
                        text=text,
                    )
                )
                db.add(
                    ChunkEmbedding(
                        tenant_id=tenant_id,
                        model=embedder.model_id,
                        content_hash=digest,
                        embedding=embedder.vector(f"{path} {symbol} {text}"),
                    )
                )
        db.commit()
    return tenant_id, item_id


def _run(
    platform: Platform,
    tenant_id: UUID,
    item_id: UUID,
    agent: str = "developer",
    *,
    finished: bool = False,
) -> str:
    """An agent run on the Work Item, and its MCP token."""
    with Session(platform.engine) as db:
        row = AgentRunRow(
            tenant_id=tenant_id,
            workitem_id=item_id,
            agent=agent,
            iteration=1,
            model_tier="small",
            finished_at=datetime.now(UTC) if finished else None,
        )
        db.add(row)
        db.commit()
        run_id = row.id
    claims = RunClaims(
        run_id=run_id, workitem_id=item_id, tenant_id=tenant_id, repo=REPO, agent=agent
    )  # type: ignore[arg-type]
    return mint(claims, SECRET, 600)


def session[T](url: str, token: str, server: str, fn: Callable[[Client], Awaitable[T]]) -> T:
    async def go() -> T:
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx2.AsyncClient(headers=headers) as http:
            transport = streamable_http_client(f"{url}/{server}/mcp", http_client=http)
            async with Client(transport) as client:
                return await fn(client)

    try:
        return asyncio.run(go())
    except BaseExceptionGroup as group:  # the client's task group wraps what the server said
        leaf: BaseException = group
        while isinstance(leaf, BaseExceptionGroup):
            leaf = leaf.exceptions[0]
        raise leaf from None


def tools(url: str, token: str, server: str) -> list[str]:
    async def names(c: Client) -> list[str]:
        return sorted(t.name for t in (await c.list_tools()).tools)

    return session(url, token, server, names)


def call(url: str, token: str, server: str, tool: str, args: dict[str, Any] | None = None) -> Any:
    async def go(c: Client) -> Any:
        result = await c.call_tool(tool, args or {})
        if result.is_error:
            return {"error": " ".join(getattr(p, "text", "") for p in result.content)}
        structured = result.structured_content
        return structured.get("result", structured) if isinstance(structured, dict) else structured

    return session(url, token, server, go)


def test_each_agent_sees_only_its_tools(platform: Platform, url: str) -> None:
    tenant, item = _tenant(platform)
    dev, qa = _run(platform, tenant, item), _run(platform, tenant, item, "qa")
    assert tools(url, dev, "workitems") == ["append_note", "get_spec", "related_work_items"]
    assert tools(url, dev, "code-search") == ["find_symbol", "read_file", "semantic_search"]
    assert tools(url, dev, "docs") == ["get_doc", "search_docs"]
    assert tools(url, qa, "workitems") == ["append_note", "get_spec"]
    assert tools(url, qa, "code-search") == ["find_symbol", "read_file", "semantic_search"]
    assert tools(url, qa, "docs") == []


def test_a_tool_outside_the_table_is_refused_and_audited(platform: Platform, url: str) -> None:
    tenant, item = _tenant(platform)
    qa = _run(platform, tenant, item, "qa")
    with pytest.raises(MCPError, match=r"qa agent may not call workitems\.related_work_items"):
        call(url, qa, "workitems", "related_work_items", {"query": "zoom"})
    with Session(platform.engine) as db:
        (event,) = audit.events_for(db, tenant, f"workitem:{item}")
    assert event.action == "mcp.call" and event.actor_id == "qa"
    assert event.payload["ok"] is False and event.payload["tool"] == "related_work_items"


@pytest.mark.parametrize("case", ["none", "garbage", "other_secret", "finished", "other_tenant"])
def test_only_a_running_run_gets_in(platform: Platform, url: str, case: str) -> None:
    tenant, item = _tenant(platform)
    token = {
        "none": "",
        "garbage": "not-a-jwt",
        "other_secret": mint(
            RunClaims(
                run_id=uuid4(), workitem_id=item, tenant_id=tenant, repo=REPO, agent="developer"
            ),
            "x" * 40,
            600,
        ),
        "finished": _run(platform, tenant, item, finished=True),
        # A real run, but the token names another tenant: no such run there.
        "other_tenant": "",
    }[case]
    if case == "other_tenant":
        other, _ = _tenant(platform, indexed=False)
        with Session(platform.engine) as db:
            row = AgentRunRow(
                tenant_id=tenant,
                workitem_id=item,
                agent="developer",
                iteration=1,
                model_tier="small",
            )
            db.add(row)
            db.commit()
            token = mint(
                RunClaims(
                    run_id=row.id, workitem_id=item, tenant_id=other, repo=REPO, agent="developer"
                ),
                SECRET,
                600,
            )
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    response = httpx.post(
        f"{url}/workitems/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert response.status_code == 401


def test_workitems_tools_act_on_the_callers_work_item(platform: Platform, url: str) -> None:
    tenant, item = _tenant(platform)
    dev = _run(platform, tenant, item)
    got = call(url, dev, "workitems", "get_spec")
    assert got["workitem_id"] == str(item) and got["spec"]["title"] == "Zoom has no limit"
    note = call(url, dev, "workitems", "append_note", {"text": "AC1 needs a design decision"})
    with Session(platform.engine) as db:
        row = db.get_one(WorkItemNoteRow, UUID(note["id"]))
        assert (row.tenant_id, row.workitem_id, row.author) == (tenant, item, "agent:developer")
        events = audit.events_for(db, tenant, f"workitem:{item}")
    assert [e.payload["tool"] for e in events] == ["get_spec", "append_note"]
    assert all(e.payload["ok"] for e in events)


def test_related_work_items_stay_in_the_tenant(platform: Platform, url: str) -> None:
    tenant, item = _tenant(platform)
    other_tenant, _ = _tenant(platform)  # its "Zoom has no limit" must not show
    with Session(platform.engine) as db:
        older = WorkItemRow(
            tenant_id=tenant,
            repo=REPO,
            created_by=uuid4(),
            state="done",
            spec={**SPEC, "title": "Zoom resets on reload"},
            budget_usd=2,
            trace_id="ef" * 16,
            pr_url="https://github.com/acme/board/pull/3",
        )
        db.add(older)
        db.commit()
        older_id = older.id
    found = call(
        url,
        _run(platform, tenant, item),
        "workitems",
        "related_work_items",
        {"query": "zoom reload"},
    )
    assert [f["id"] for f in found] == [str(older_id)]
    assert other_tenant != tenant


def test_semantic_search_finds_by_meaning_and_falls_back_to_words(
    platform: Platform, url: str
) -> None:
    tenant, item = _tenant(platform)
    dev = _run(platform, tenant, item)
    hits = call(url, dev, "code-search", "semantic_search", {"query": "level math min max"})
    assert hits[0]["path"] == "web/js/zoom.js" and hits[0]["match"] == "meaning"
    embedder = platform.embedder
    assert isinstance(embedder, FakeEmbedder)
    embedder.down = True
    try:
        hits = call(url, dev, "code-search", "semantic_search", {"query": "elements count"})
    finally:
        embedder.down = False
    assert hits[0]["symbol"] == "Board" and hits[0]["match"] == "words"


def test_find_symbol_puts_exact_names_first(platform: Platform, url: str) -> None:
    tenant, item = _tenant(platform)
    hits = call(url, _run(platform, tenant, item), "code-search", "find_symbol", {"name": "Board"})
    assert [h["symbol"] for h in hits] == ["Board", "Board.zoomTo"]


def test_an_unindexed_repository_says_so(platform: Platform, url: str) -> None:
    tenant, item = _tenant(platform, indexed=False)
    got = call(
        url, _run(platform, tenant, item), "code-search", "semantic_search", {"query": "zoom"}
    )
    assert "has not been indexed yet" in got["error"]


def test_read_file_reads_the_base_or_the_work_items_branch(platform: Platform, url: str) -> None:
    tenant, item = _tenant(platform)
    dev = _run(platform, tenant, item)
    files = platform.files
    assert isinstance(files, FakeFiles)
    files.files[(f"ai/{item}", "web/js/zoom.js")] = b"// the agent's version\n"
    base = call(url, dev, "code-search", "read_file", {"path": "web/js/zoom.js"})
    assert base["text"] == "function clampZoom(level) {}\n" and base["branch"] == "main"
    mine = call(
        url, dev, "code-search", "read_file", {"path": "web/js/zoom.js", "branch": "work_item"}
    )
    assert mine["text"] == "// the agent's version\n"
    for path, error in [
        ("../secrets", "inside the repository"),
        ("logo.png", "not a text"),
        ("nope.js", "has no file"),
    ]:
        assert error in call(url, dev, "code-search", "read_file", {"path": path})["error"]
    assert all(repo == REPO for repo, _, _ in files.reads)  # never another repository


def test_docs_are_only_documents(platform: Platform, url: str) -> None:
    tenant, item = _tenant(platform)
    dev = _run(platform, tenant, item)
    hits = call(url, dev, "docs", "search_docs", {"query": "zoom percent"})
    assert {h["path"] for h in hits} <= {"docs/zoom.md", "README.md"}
    assert hits[0]["path"] == "docs/zoom.md"
    assert call(url, dev, "docs", "get_doc", {"path": "docs/zoom.md"})["text"].startswith("# Zoom")
    assert (
        "not a document" in call(url, dev, "docs", "get_doc", {"path": "web/js/zoom.js"})["error"]
    )


def test_health_needs_no_token(url: str) -> None:
    assert httpx.get(f"{url}/healthz").json()["servers"] == ["code-search", "docs", "workitems"]
