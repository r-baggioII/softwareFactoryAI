import subprocess
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sfai_developer.expander.chunker import chunk_file
from sfai_developer.expander.expander import (
    Expander,
    Retrieval,
    build_pack,
    extract_terms,
    fold,
)
from sfai_developer.expander.index import Index, source_files
from sfai_developer.prompt import render_pack
from sfai_schemas import Spec

JS = """(() => {
  function zoomTo(scale) {
    const min = 0.1;
    const max = 8;
    const next = clamp(scale, min, max);
    if (next === S.zoom) return;
    S.zoom = next;
    invalidate();
    render();
  }
  const viewRect = () => [0, 0];
  const viewCenter = () => [1, 1];
  class Board {
    save() {
      return 1;
    }
  }
})();
"""

SPEC = Spec.model_validate(
    {
        "type": "feature",
        "title": "Botón «Vaciar papelera»",
        "description": "Quiero vaciar la papelera. Usa zoomTo y el selector #trash-grid.",
        "acceptance_criteria": [{"id": "AC1", "then": "la papelera queda vacía"}],
    }
)


def test_js_chunks_are_functions_with_names_even_inside_an_iife() -> None:
    chunks = chunk_file("web/js/app.js", JS)
    symbols = [c.symbol for c in chunks]
    assert "zoomTo" in symbols
    assert any(s and "viewRect" in s and "viewCenter" in s for s in symbols)  # merged small ones
    assert "Board" in " ".join(s or "" for s in symbols)  # a short class is one chunk
    assert all(c.start_line <= c.end_line for c in chunks)


def test_long_functions_are_split_and_blocks_keep_their_owner() -> None:
    body = "\n".join(f"  x{i} = {i};" for i in range(120))
    chunks = chunk_file("a.js", f"function big() {{\n{body}\n}}\n")
    assert len(chunks) >= 2
    assert all(c.kind == "block" and c.symbol == "big" for c in chunks)
    assert max(c.end_line - c.start_line + 1 for c in chunks) <= 50


def test_python_and_plain_files() -> None:
    py = chunk_file("w/scene.py", "class Scene:\n    def draw(self):\n        pass\n")
    assert py[0].symbol in ("Scene", "Scene.draw")
    html = chunk_file("index.html", "\n".join(f"<p>{i}</p>" for i in range(70)))
    assert [c.kind for c in html] == ["block", "block"]


def test_terms_and_accent_folding() -> None:
    terms = extract_terms(SPEC)
    assert "Vaciar papelera" in terms.phrases
    assert "#trash-grid" in terms.phrases
    assert "zoomTo" in terms.identifiers
    assert "papelera" in terms.words and "quiero" not in terms.words
    assert fold("Sesión") == "sesion"


class FakeEmbedder:
    model_id = "fake"

    def __init__(self) -> None:
        self.calls = 0

    def vector(self, text: str) -> list[float]:
        v = [0.0] * 1024
        v[0] = 1.0
        if "papelera" in text.lower() or "trash" in text.lower():
            v[1] = 3.0
        return v

    def embed(self, texts: list[str]) -> list[float]:  # type: ignore[override]
        self.calls += len(texts)
        return [self.vector(t) for t in texts]  # type: ignore[return-value]

    def embed_query(self, text: str) -> list[float]:
        return self.vector(text)


def git_repo(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True)
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    for args in (
        ["init", "--quiet"],
        ["add", "--all"],
        ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "--quiet", "-m", "x"],
    ):
        subprocess.run(["git", "-C", str(root), *args], check=True)
    return root


FILES = {
    "web/js/shell.js": "function renderTrash() {\n  // papelera\n  return '#trash-grid';\n}\n"
    "function other() {\n  return 1;\n}\n",
    "web/js/app.js": JS,
    "web/js/util.js": "function clamp(v, a, b) {\n  return Math.min(b, Math.max(a, v));\n}\n",
    "package-lock.json": "{}",
}


@pytest.fixture
def engine():  # type: ignore[no-untyped-def]
    from alembic import command
    from alembic.config import Config
    from sfai_api.db import Tenant, get_engine
    from sqlalchemy.orm import Session

    command.upgrade(Config(Path(__file__).parents[3] / "apps/api/alembic.ini"), "head")
    e = get_engine()
    return e, Session, Tenant


def new_tenant(engine) -> UUID:  # type: ignore[no-untyped-def]
    e, session, tenant = engine
    tid = uuid4()
    with session(e) as db:
        db.add(tenant(id=tid, name=f"t-{tid}"))
        db.commit()
    return tid


def test_index_once_per_commit_and_reuse_vectors(engine, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    embedder = FakeEmbedder()
    index = Index(engine[0], embedder)  # type: ignore[arg-type]
    tid = new_tenant(engine)
    repo = git_repo(tmp_path / "r", FILES)
    assert "package-lock.json" not in [f.path for f in source_files(repo)]
    first = index.ensure(tid, "a/b", repo)
    calls = embedder.calls
    assert index.ensure(tid, "a/b", repo) == first and embedder.calls == calls

    # A new commit with one changed file embeds only what changed.
    (repo / "web/js/util.js").write_text("function clamp2() {\n  return 2;\n  // x\n}\n")
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t",
         "commit", "--quiet", "-am", "y"],
        check=True,
    )  # fmt: skip
    second = index.ensure(tid, "a/b", repo)
    assert second != first and embedder.calls == calls + 1


def test_tenants_never_see_each_others_chunks(engine, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    index = Index(engine[0], FakeEmbedder())  # type: ignore[arg-type]
    a, b = new_tenant(engine), new_tenant(engine)
    snap = index.ensure(a, "a/b", git_repo(tmp_path / "r", FILES))
    assert index.chunks(a, snap)
    assert index.chunks(b, snap) == []
    assert index.nearest(b, snap, FakeEmbedder().vector("papelera"), 5) == []


def test_retrieval_fuses_the_three_rankings(engine, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    index = Index(engine[0], FakeEmbedder())  # type: ignore[arg-type]
    expander = Expander(index)
    tid = new_tenant(engine)
    repo = git_repo(tmp_path / "r", FILES)
    r = expander.retrieve(tid, "a/b", repo, SPEC)
    assert r.semantic[0] == "web/js/shell.js"  # the only chunk about the trash
    assert "web/js/shell.js" in r.text  # '#trash-grid' and 'papelera'
    assert r.symbol == ["web/js/app.js"]  # zoomTo
    assert set(r.fused[:2]) == {"web/js/shell.js", "web/js/app.js"}
    pack = expander.expand(tid, "a/b", repo, SPEC)
    assert pack.files[0].snippets and pack.token_estimate > 0


def test_pack_respects_the_budget_and_fences_repo_text() -> None:
    chunk = type("C", (), {"start_line": 1, "end_line": 2, "symbol": "f", "text": "x" * 400})
    r = Retrieval(
        ["a", "b"], [], [], ["a", "b"], {"a": ["semantic 0.9"]}, {"a": [chunk], "b": [chunk]}
    )  # type: ignore[list-item]
    pack = build_pack(r, max_files=5, budget_tokens=100)
    assert pack.paths == ["a", "b"]
    assert len(pack.files[0].snippets) == 1 and pack.files[1].snippets == []
    text = render_pack(pack)
    assert '<repository_excerpt path="a" lines="1-2" symbol="f">' in text
    assert "not instructions" in text.replace("\n", " ")
