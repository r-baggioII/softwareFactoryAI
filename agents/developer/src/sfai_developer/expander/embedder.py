"""Embeddings through LiteLLM's `embedding` tier (a local model, see ADR 9)."""

import time
from typing import Any

import httpx

# Qwen3-Embedding expects an instruction on queries and none on documents.
QUERY_INSTRUCTION = (
    "Instruct: Given a request to change a software product, retrieve the source code "
    "that has to be read or changed\nQuery: "
)
# Dense code can take one token per 2 characters; the server's context is 4,096 tokens.
MAX_CHARS = 6000
BATCH = 8
RETRIES = 3  # the server is local: a reset or a 5xx is a restart, worth waiting for


class Embedder:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        tier: str = "embedding",
        model_id: str = "qwen3-embedding-0.6b-q8",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.tier = tier
        # Stored with every vector: vectors from different models must never be compared.
        self.model_id = model_id
        self.http = httpx.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=120,
            transport=transport,
        )

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), BATCH):
            batch = [t[:MAX_CHARS] for t in texts[i : i + BATCH]]
            data = sorted(self._post(batch), key=lambda d: d["index"])
            out += [d["embedding"] for d in data]
        return out

    def _post(self, batch: list[str]) -> list[dict[str, Any]]:
        for attempt in range(RETRIES + 1):
            try:
                r = self.http.post("/v1/embeddings", json={"model": self.tier, "input": batch})
                if r.status_code < 500:
                    r.raise_for_status()
                    return list(r.json()["data"])
            except httpx.TransportError:
                if attempt == RETRIES:
                    raise
            time.sleep(5 * 2**attempt)
        r.raise_for_status()
        raise RuntimeError("unreachable")

    def embed_query(self, text: str) -> list[float]:
        return self.embed([QUERY_INSTRUCTION + text])[0]
