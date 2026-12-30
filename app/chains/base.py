"""Common interface every chain adapter implements."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from typing import Any

import httpx

from app.models import ChainError, WalletSnapshot


class ChainAdapter(ABC):
    id: str
    name: str
    native_asset: str
    address_pattern: re.Pattern[str]
    address_hint: str
    explorer_tx_url: str = ""  # with a {tx} placeholder
    explorer_address_url: str = ""  # with an {address} placeholder

    def available(self) -> tuple[bool, str]:
        """Whether this chain can be scanned with the current configuration."""
        return True, ""

    def normalize_address(self, address: str) -> str:
        return address.strip()

    def validate_address(self, address: str) -> str:
        address = self.normalize_address(address)
        if not self.address_pattern.fullmatch(address):
            raise ChainError(f"That doesn't look like a {self.name} address. {self.address_hint}", 400)
        return address

    @abstractmethod
    async def fetch(self, client: httpx.AsyncClient, address: str, limit: int) -> WalletSnapshot:
        """Fetch up to `limit` recent activities and the current native balance."""

    def describe(self) -> dict[str, Any]:
        ok, reason = self.available()
        return {
            "id": self.id,
            "name": self.name,
            "asset": self.native_asset,
            "available": ok,
            "reason": reason,
            "address_hint": self.address_hint,
            "explorer_tx_url": self.explorer_tx_url,
            "explorer_address_url": self.explorer_address_url,
        }


async def get_json(client: httpx.AsyncClient, url: str, params: dict[str, Any] | None = None,
                   source: str = "the data source") -> Any:
    """GET a JSON document, turning transport and HTTP failures into ChainError."""
    try:
        response = await client.get(url, params=params)
    except httpx.TimeoutException as exc:
        raise ChainError(f"{source} did not answer in time. Try again in a moment.") from exc
    except httpx.HTTPError as exc:
        raise ChainError(f"Could not reach {source}: {exc.__class__.__name__}.") from exc
    if response.status_code == 404:
        raise ChainError(f"{source} has no record of this address (HTTP 404).", 404)
    if response.status_code == 429:
        raise ChainError(f"{source} is rate limiting requests. Wait a minute and try again.", 429)
    if response.status_code >= 400:
        raise ChainError(f"{source} returned HTTP {response.status_code}.")
    try:
        return response.json()
    except ValueError as exc:
        raise ChainError(f"{source} returned something that isn't JSON.") from exc
