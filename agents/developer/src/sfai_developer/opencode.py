"""Client for `opencode serve`, the executor that runs inside the sandbox."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx


class OpenCodeError(RuntimeError):
    pass


@dataclass(frozen=True)
class Turn:
    """What the agent did in reply to one prompt."""

    text: str
    input_tokens: int
    output_tokens: int
    errors: list[str]


class OpenCode:
    def __init__(self, base_url: str, password: str, transport: httpx.BaseTransport | None = None):
        self._http = httpx.Client(
            base_url=base_url, transport=transport, timeout=60, auth=("opencode", password)
        )

    def wait_ready(
        self, timeout_s: float = 120, sleep: Callable[[float], None] = time.sleep
    ) -> None:
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                # A short timeout per probe: a request that arrives while the server is
                # still starting can hang, and one hung probe must not use the whole wait.
                if self._http.get("/global/health", timeout=3).status_code == 200:
                    return
            except httpx.TransportError:
                pass
            if time.monotonic() > deadline:
                raise OpenCodeError("opencode serve did not start")
            sleep(1)

    def create_session(self, title: str) -> str:
        response = self._http.post("/session", json={"title": title})
        response.raise_for_status()
        return str(response.json()["id"])

    def prompt(self, session: str, text: str, *, provider: str, model: str) -> None:
        """Send a prompt and return at once; the agent keeps working in the background."""
        response = self._http.post(
            f"/session/{session}/prompt_async",
            json={
                "model": {"providerID": provider, "modelID": model},
                "parts": [{"type": "text", "text": text}],
            },
        )
        response.raise_for_status()

    def busy(self, session: str) -> bool:
        response = self._http.get("/session/status")
        response.raise_for_status()
        status = response.json().get(session) or {"type": "idle"}
        return status.get("type") != "idle"

    def abort(self, session: str) -> None:
        self._http.post(f"/session/{session}/abort")

    def messages(self, session: str) -> list[dict[str, Any]]:
        response = self._http.get(f"/session/{session}/message")
        response.raise_for_status()
        return list(response.json())

    def wait(
        self,
        session: str,
        *,
        timeout_s: float,
        poll_s: float = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> bool:
        """Wait until the agent stops. Returns False if it had to be aborted."""
        deadline = time.monotonic() + timeout_s
        sleep(poll_s)
        while self.busy(session):
            if time.monotonic() > deadline:
                self.abort(session)
                return False
            sleep(poll_s)
        return True

    def turn(self, session: str) -> Turn:
        texts: list[str] = []
        errors: list[str] = []
        tokens_in = tokens_out = 0
        for message in self.messages(session):
            info = message.get("info", {})
            if info.get("role") != "assistant":
                continue
            tokens = info.get("tokens") or {}
            tokens_in += int(tokens.get("input") or 0)
            tokens_out += int(tokens.get("output") or 0) + int(tokens.get("reasoning") or 0)
            if info.get("error"):
                error = info["error"]
                errors.append(str(error.get("data", {}).get("message") or error.get("name")))
            text = "".join(
                p.get("text", "") for p in message.get("parts", []) if p.get("type") == "text"
            )
            if text.strip():
                texts.append(text.strip())
        return Turn(texts[-1] if texts else "", tokens_in, tokens_out, errors)
