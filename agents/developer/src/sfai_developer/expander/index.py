"""The code index of a repository at one commit: chunks in Postgres, vectors in pgvector."""

import hashlib
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import UUID

from sfai_api.db import ChunkEmbedding, CodeChunk, CodeSnapshot
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from sfai_developer.expander.chunker import Chunk, chunk_file

MAX_FILE_BYTES = 200_000
SKIP_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".svg", ".pdf", ".zip", ".gz",
    ".woff", ".woff2", ".ttf", ".lock",
}  # fmt: skip
SKIP_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "uv.lock", "poetry.lock"}


class EmbedderLike(Protocol):
    model_id: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


@dataclass(frozen=True)
class SourceFile:
    path: str
    text: str


def source_files(root: Path) -> list[SourceFile]:
    """Tracked text files: what `git ls-files` lists, minus binaries, locks and huge files."""
    listed = subprocess.run(  # noqa: S603  # argument list, no shell
        ["git", "-C", str(root), "ls-files", "-z"],  # noqa: S607
        capture_output=True,
        check=True,
    ).stdout.split(b"\0")
    out: list[SourceFile] = []
    for raw in listed:
        if not raw:
            continue
        rel = raw.decode()
        path = root / rel
        if path.suffix.lower() in SKIP_SUFFIXES or path.name in SKIP_NAMES:
            continue
        if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            continue
        try:
            out.append(SourceFile(rel, path.read_text()))
        except UnicodeDecodeError:
            continue
    return out


def head_commit(root: Path) -> str:
    return subprocess.run(  # noqa: S603  # argument list, no shell
        ["git", "-C", str(root), "rev-parse", "HEAD"],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def _hash(chunk: Chunk) -> str:
    return hashlib.sha256(chunk.embedding_input().encode()).hexdigest()


class Index:
    def __init__(self, engine: Engine, embedder: EmbedderLike) -> None:
        self.engine = engine
        self.embedder = embedder

    def ensure(self, tenant_id: UUID, repo: str, root: Path) -> UUID:
        """Index the checkout at `root` once per commit; return the snapshot id."""
        commit = head_commit(root)
        with Session(self.engine) as db:
            found = db.scalars(
                select(CodeSnapshot.id).where(
                    CodeSnapshot.tenant_id == tenant_id,
                    CodeSnapshot.repo == repo,
                    CodeSnapshot.commit_sha == commit,
                )
            ).first()
            if found is not None:
                return found

            files = source_files(root)
            chunks = [c for f in files for c in chunk_file(f.path, f.text)]
            hashes = [_hash(c) for c in chunks]
            known = set(
                db.scalars(
                    select(ChunkEmbedding.content_hash).where(
                        ChunkEmbedding.tenant_id == tenant_id,
                        ChunkEmbedding.model == self.embedder.model_id,
                        ChunkEmbedding.content_hash.in_(set(hashes)),
                    )
                )
            )
            missing = {h: c for h, c in zip(hashes, chunks, strict=True) if h not in known}
            self._embed(tenant_id, list(missing.items()))
            snapshot = CodeSnapshot(
                tenant_id=tenant_id,
                repo=repo,
                commit_sha=commit,
                files=len(files),
                chunks=len(chunks),
            )
            db.add(snapshot)
            db.flush()
            db.add_all(
                CodeChunk(
                    tenant_id=tenant_id,
                    snapshot_id=snapshot.id,
                    path=c.path,
                    start_line=c.start_line,
                    end_line=c.end_line,
                    kind=c.kind,
                    symbol=c.symbol,
                    content_hash=h,
                    text=c.text,
                )
                for c, h in zip(chunks, hashes, strict=True)
            )
            db.commit()
            return snapshot.id

    def _embed(self, tenant_id: UUID, todo: list[tuple[str, Chunk]], batch: int = 32) -> None:
        """Embed and store in batches: a failure part way keeps what was already done."""
        for i in range(0, len(todo), batch):
            part = todo[i : i + batch]
            vectors = self.embedder.embed([c.embedding_input() for _, c in part])
            with Session(self.engine) as db:
                db.add_all(
                    ChunkEmbedding(
                        tenant_id=tenant_id,
                        model=self.embedder.model_id,
                        content_hash=h,
                        embedding=v,
                    )
                    for (h, _), v in zip(part, vectors, strict=True)
                )
                db.commit()

    def nearest(
        self, tenant_id: UUID, snapshot_id: UUID, query: list[float], limit: int
    ) -> list[tuple[CodeChunk, float]]:
        """Chunks by cosine similarity to `query`, best first."""
        distance = ChunkEmbedding.embedding.cosine_distance(query)
        with Session(self.engine) as db:
            rows = db.execute(
                select(CodeChunk, distance)
                .join(
                    ChunkEmbedding,
                    (ChunkEmbedding.tenant_id == CodeChunk.tenant_id)
                    & (ChunkEmbedding.content_hash == CodeChunk.content_hash)
                    & (ChunkEmbedding.model == self.embedder.model_id),
                )
                .where(CodeChunk.tenant_id == tenant_id, CodeChunk.snapshot_id == snapshot_id)
                .order_by(distance)
                .limit(limit)
            ).all()
            return [(chunk, 1 - float(d)) for chunk, d in rows]

    def chunks(self, tenant_id: UUID, snapshot_id: UUID) -> list[CodeChunk]:
        with Session(self.engine) as db:
            return list(
                db.scalars(
                    select(CodeChunk)
                    .where(CodeChunk.tenant_id == tenant_id, CodeChunk.snapshot_id == snapshot_id)
                    .order_by(CodeChunk.path, CodeChunk.start_line)
                )
            )
