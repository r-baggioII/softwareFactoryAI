"""One LiteLLM tier, asked for JSON that matches a schema (ADR 19: one model for intake)."""

import json
from typing import Any, Protocol

import httpx
from opentelemetry import trace

tracer = trace.get_tracer("sfai.intake")


class ModelError(RuntimeError):
    """The model did not answer, or answered something that is not the JSON asked for."""


class ChatModel(Protocol):
    def complete_json(
        self,
        messages: list[dict[str, str]],
        *,
        name: str,
        schema: dict[str, Any],
        max_tokens: int = 4000,
    ) -> dict[str, Any]: ...


class LiteLLMChat:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        tier: str = "medium",
        timeout_s: float = 120,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.tier = tier
        self.http = httpx.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout_s,
            transport=transport,
        )

    def complete_json(
        self,
        messages: list[dict[str, str]],
        *,
        name: str,
        schema: dict[str, Any],
        max_tokens: int = 4000,
    ) -> dict[str, Any]:
        body = {
            "model": self.tier,
            "temperature": 0.2,
            "max_tokens": max_tokens,
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": name, "schema": schema},
            },
        }
        error: Exception | None = None
        # Two tries: a model now and then cuts its JSON short or breaks it, even under a schema.
        for _ in range(2):
            with tracer.start_as_current_span(f"intake.llm {name}", attributes={"tier": self.tier}):
                try:
                    r = self.http.post("/v1/chat/completions", json=body)
                    r.raise_for_status()
                    choice = r.json()["choices"][0]
                    if choice.get("finish_reason") == "length":
                        # A reasoning model can spend the whole budget thinking.
                        raise ValueError(f"the answer was cut at max_tokens={max_tokens}")
                    answer = json.loads(_strip_fence(choice["message"]["content"] or ""))
                except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
                    error = exc
                    continue
            if isinstance(answer, dict):
                return answer
            error = ValueError("the answer is not a JSON object")
        raise ModelError(f"{name}: {type(error).__name__}: {error}"[:500]) from error


def _strip_fence(text: str) -> str:
    """Some models wrap JSON in a ```json fence even when asked for a schema."""
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    return text.strip()
