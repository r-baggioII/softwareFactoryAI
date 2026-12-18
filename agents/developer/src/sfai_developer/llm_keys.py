"""Per-run virtual keys on the LLM gateway: the run's tiers, a budget and an expiry."""

from dataclasses import dataclass
from decimal import Decimal

import httpx


@dataclass(frozen=True)
class VirtualKey:
    key: str
    alias: str


class LiteLLM:
    def __init__(self, url: str, master_key: str, transport: httpx.BaseTransport | None = None):
        self._http = httpx.Client(
            base_url=url,
            transport=transport,
            timeout=30,
            headers={"Authorization": f"Bearer {master_key}"},
        )

    def create_key(
        self,
        *,
        alias: str,
        tiers: list[str],
        budget_usd: Decimal,
        minutes: int,
        metadata: dict[str, str],
    ) -> VirtualKey:
        response = self._http.post(
            "/key/generate",
            json={
                "key_alias": alias,
                "models": tiers,
                "max_budget": float(budget_usd),
                "duration": f"{minutes}m",
                "metadata": metadata,
            },
        )
        response.raise_for_status()
        return VirtualKey(key=response.json()["key"], alias=alias)

    def spend(self, key: VirtualKey) -> Decimal:
        response = self._http.get("/key/info", params={"key": key.key})
        response.raise_for_status()
        return Decimal(str(response.json()["info"].get("spend") or 0))

    def delete_key(self, key: VirtualKey) -> None:
        self._http.post("/key/delete", json={"keys": [key.key]}).raise_for_status()
