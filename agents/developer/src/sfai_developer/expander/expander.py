"""The Expander: from a Spec to a ranked context pack (spec §7.5, step 2).

Three retrievers rank files, and reciprocal rank fusion merges their rankings:

- semantic: the Spec's embedding against the chunks' embeddings (pgvector);
- text: words and phrases of the Spec found verbatim in files, weighted by rarity, as
  ripgrep would find them (a Python scan: the repositories are small; see ADR 9);
- symbol: identifiers written in the Spec that name a function, class or method.
"""

import math
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

from opentelemetry import trace
from sfai_api.db import CodeChunk
from sfai_schemas import ContextFile, ContextPack, ContextSnippet, Spec

from sfai_developer.expander.index import Index, source_files

tracer = trace.get_tracer("sfai.developer.expander")

RRF_K = 60  # the usual constant of reciprocal rank fusion
WEIGHTS = {"semantic": 1.0, "text": 1.0, "symbol": 1.5}
CHARS_PER_TOKEN = 4
STOPWORDS = set(
    [
        "a",
        "al",
        "algo",
        "algun",
        "alguna",
        "algunas",
        "alguno",
        "algunos",
        "ante",
        "antes",
        "aun",
        "asi",
        "cada",
        "como",
        "con",
        "contra",
        "cual",
        "cuando",
        "de",
        "del",
        "desde",
        "donde",
        "dos",
        "el",
        "ella",
        "ellas",
        "ellos",
        "en",
        "entre",
        "era",
        "es",
        "esa",
        "ese",
        "eso",
        "esta",
        "este",
        "esto",
        "estos",
        "estas",
        "fue",
        "ha",
        "hace",
        "hay",
        "la",
        "las",
        "le",
        "les",
        "lo",
        "los",
        "mas",
        "me",
        "mi",
        "mis",
        "mismo",
        "muy",
        "nada",
        "ni",
        "no",
        "nos",
        "o",
        "otra",
        "otro",
        "para",
        "pero",
        "poco",
        "por",
        "porque",
        "puede",
        "pueden",
        "que",
        "quiero",
        "se",
        "sea",
        "ser",
        "si",
        "sin",
        "sobre",
        "solo",
        "su",
        "sus",
        "tambien",
        "tan",
        "tanto",
        "te",
        "tiene",
        "todo",
        "todos",
        "tu",
        "un",
        "una",
        "uno",
        "unos",
        "y",
        "ya",
        "yo",
        "deberia",
        "debe",
        "cuantos",
        "cuantas",
        "vez",
        "veces",
        "hacer",
        "quiere",
        "quieren",
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "is",
        "are",
        "be",
        "it",
        "this",
        "that",
        "as",
        "at",
        "by",
        "from",
        "not",
        "should",
        "when",
        "then",
        "given",
    ]
)
IDENTIFIER = re.compile(
    r"\b(?:[a-z]+[A-Z][A-Za-z0-9]*|[A-Za-z]+_[A-Za-z0-9_]+|[A-Z][a-z]+[A-Z]\w*)\b"
)
QUOTED = re.compile(r"[\"'«“`]([^\"'»”`]{3,60})[\"'»”`]")
SELECTOR = re.compile(r"(?<![\w/])[#.][a-z][\w-]{2,}")
WORD = re.compile(r"[^\W\d_]{4,}", re.UNICODE)


def spec_text(spec: Spec) -> str:
    parts = [spec.title, spec.description]
    if spec.affected_area:
        parts.append(spec.affected_area)
    parts += spec.reproduction_steps
    for c in spec.acceptance_criteria:
        parts += [p for p in (c.given, c.when, c.then) if p]
    return "\n".join(parts)


def fold(text: str) -> str:
    """Lowercase without accents, so `sesión` finds `sesion` and the other way round."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


@dataclass
class Terms:
    phrases: list[str] = field(default_factory=list)  # quoted text, CSS selectors
    identifiers: list[str] = field(default_factory=list)
    words: list[str] = field(default_factory=list)


def extract_terms(spec: Spec) -> Terms:
    text = spec_text(spec)
    phrases = [m.strip() for m in QUOTED.findall(text)] + SELECTOR.findall(text)
    identifiers = sorted(set(IDENTIFIER.findall(text)))
    seen: set[str] = set()
    words: list[str] = []
    for w in WORD.findall(text):
        f = fold(w)
        if f not in STOPWORDS and f not in seen:
            seen.add(f)
            words.append(f)
    return Terms(sorted(set(phrases)), identifiers, words)


def _rank(scores: dict[str, float]) -> list[str]:
    return [p for p, s in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0])) if s > 0]


@dataclass
class Retrieval:
    """Every retriever's ranking, kept for the evals (recall@k per retriever)."""

    semantic: list[str]
    text: list[str]
    symbol: list[str]
    fused: list[str]
    reasons: dict[str, list[str]]
    chunks: dict[str, list[CodeChunk]]


class Expander:
    def __init__(self, index: Index, *, semantic_chunks: int = 40) -> None:
        self.index = index
        self.semantic_chunks = semantic_chunks

    def retrieve(self, tenant_id: UUID, repo: str, root: Path, spec: Spec) -> Retrieval:
        with tracer.start_as_current_span("expander.index"):
            snapshot = self.index.ensure(tenant_id, repo, root)
        terms = extract_terms(spec)
        reasons: dict[str, list[str]] = defaultdict(list)
        chunk_hits: dict[str, list[CodeChunk]] = defaultdict(list)

        with tracer.start_as_current_span("expander.semantic"):
            query = self.index.embedder.embed_query(spec_text(spec))
            semantic: dict[str, float] = {}
            for chunk, similarity in self.index.nearest(
                tenant_id, snapshot, query, self.semantic_chunks
            ):
                if chunk.path not in semantic:
                    semantic[chunk.path] = similarity
                    reasons[chunk.path].append(f"semantic {similarity:.2f}")
                chunk_hits[chunk.path].append(chunk)

        with tracer.start_as_current_span("expander.text"):
            text_scores = self._text_scores(root, terms, reasons)

        with tracer.start_as_current_span("expander.symbol"):
            symbol_scores: dict[str, float] = defaultdict(float)
            wanted = {i.lower() for i in terms.identifiers}
            for chunk in self.index.chunks(tenant_id, snapshot) if wanted else []:
                names = {n.strip().split(".")[-1].lower() for n in (chunk.symbol or "").split(",")}
                if names & wanted:
                    symbol_scores[chunk.path] += 1
                    reasons[chunk.path].append(f"symbol {chunk.symbol}")
                    chunk_hits[chunk.path].insert(0, chunk)

        rankings = {
            "semantic": _rank(semantic),
            "text": _rank(text_scores),
            "symbol": _rank(symbol_scores),
        }
        fused: dict[str, float] = defaultdict(float)
        for name, ranking in rankings.items():
            for position, path in enumerate(ranking):
                fused[path] += WEIGHTS[name] / (RRF_K + position + 1)
        return Retrieval(
            rankings["semantic"],
            rankings["text"],
            rankings["symbol"],
            _rank(fused),
            dict(reasons),
            dict(chunk_hits),
        )

    @staticmethod
    def _text_scores(root: Path, terms: Terms, reasons: dict[str, list[str]]) -> dict[str, float]:
        files = {f.path: f.text for f in source_files(root)}
        folded = {p: fold(t) for p, t in files.items()}
        queries = [(t, fold(t), 3.0) for t in terms.phrases]
        queries += [(t, fold(t), 2.0) for t in terms.identifiers]
        queries += [(t, t, 1.0) for t in terms.words]
        scores: dict[str, float] = defaultdict(float)
        n = len(files) or 1
        for shown, needle, weight in queries:
            hits = {p: t.count(needle) for p, t in folded.items() if needle in t}
            if not hits or len(hits) > n / 2:  # in most files: says nothing
                continue
            idf = math.log(n / len(hits))
            for path, count in hits.items():
                scores[path] += weight * idf * (1 + math.log(count))
                if weight > 1:
                    reasons[path].append(f"text '{shown}'")
        return scores

    def expand(
        self,
        tenant_id: UUID,
        repo: str,
        root: Path,
        spec: Spec,
        *,
        max_files: int = 6,
        budget_tokens: int = 6000,
    ) -> ContextPack:
        with tracer.start_as_current_span("expander.expand") as span:
            r = self.retrieve(tenant_id, repo, root, spec)
            pack = build_pack(r, max_files=max_files, budget_tokens=budget_tokens)
            span.set_attribute("files", ", ".join(pack.paths))
            span.set_attribute("token_estimate", pack.token_estimate)
            return pack


def build_pack(r: Retrieval, *, max_files: int, budget_tokens: int) -> ContextPack:
    """Top files, each with its best chunks, until the token budget is spent."""
    files: list[ContextFile] = []
    used = 0
    budget_chars = budget_tokens * CHARS_PER_TOKEN
    for rank, path in enumerate(r.fused[:max_files]):
        snippets: list[ContextSnippet] = []
        seen: set[tuple[int, int]] = set()
        for chunk in r.chunks.get(path, [])[:3]:
            span = (chunk.start_line, chunk.end_line)
            if span in seen or used + len(chunk.text) > budget_chars:
                continue
            seen.add(span)
            used += len(chunk.text)
            snippets.append(
                ContextSnippet(
                    start_line=chunk.start_line,
                    end_line=chunk.end_line,
                    symbol=chunk.symbol,
                    text=chunk.text,
                )
            )
        files.append(
            ContextFile(
                path=path,
                score=round(1 / (rank + 1), 3),
                reasons=sorted(set(r.reasons.get(path, [])))[:6],
                snippets=snippets,
            )
        )
    return ContextPack(files=files, token_estimate=used // CHARS_PER_TOKEN)
