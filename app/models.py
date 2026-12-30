"""Chain-neutral data model shared by every chain adapter and every rule."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

Direction = Literal["in", "out", "self", "none"]
Kind = Literal["transfer", "account_change", "approval", "contract_call", "other"]
Severity = Literal["info", "low", "medium", "high"]

SEVERITY_WEIGHT: dict[str, int] = {"info": 0, "low": 5, "medium": 15, "high": 35}


@dataclass
class Activity:
    """One wallet-relevant event: a transfer, an account change, an approval...

    Several activities can share one transaction id (a Stellar/Pi transaction can
    hold many operations).
    """

    id: str  # unique per activity (operation id, tx hash, ...)
    tx_id: str  # transaction hash, used for explorer links
    timestamp: datetime  # timezone-aware, UTC
    direction: Direction
    kind: Kind
    amount: Decimal = Decimal(0)
    asset: str = ""
    counterparties: list[str] = field(default_factory=list)
    successful: bool = True
    description: str = ""
    # Kind-specific details, e.g. {"change": "signer_added"} or {"unlimited": True}.
    details: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["timestamp"] = self.timestamp.isoformat()
        data["amount"] = format_amount(self.amount)
        return data


@dataclass
class WalletSnapshot:
    chain: str
    address: str
    native_asset: str
    balance: Decimal | None  # native balance now; None if the chain could not say
    activities: list[Activity]  # oldest first
    truncated: bool = False  # True when more history exists than was fetched
    notes: list[str] = field(default_factory=list)


@dataclass
class Finding:
    rule: str
    severity: Severity
    title: str
    explanation: str
    activity_ids: list[str] = field(default_factory=list)
    tx_ids: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def format_amount(value: Decimal) -> str:
    """Render a Decimal without exponent notation or trailing zeros."""
    text = format(value.normalize(), "f") if value else "0"
    return text


class ChainError(Exception):
    """A problem talking to a chain's data source, safe to show to the user."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status
