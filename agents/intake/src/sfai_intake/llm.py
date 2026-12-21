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
        max_tokens: int = 1200,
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
        max_tokens: int = 1200,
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
        with tracer.start_as_current_span(f"intake.llm {name}", attributes={"tier": self.tier}):
            try:
                r = self.http.post("/v1/chat/completions", json=body)
                r.raise_for_status()
                content = r.json()["choices"][0]["message"]["content"] or ""
                answer = json.loads(_strip_fence(content))
            except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
                raise ModelError(f"{name}: {type(exc).__name__}: {exc}"[:500]) from exc
        if not isinstance(answer, dict):
            raise ModelError(f"{name}: the answer is not a JSON object")
        return answer


def _strip_fence(text: str) -> str:
    """Some models wrap JSON in a ```json fence even when asked for a schema."""
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    return text.strip()
