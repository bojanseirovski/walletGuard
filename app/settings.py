"""Rule settings and address lists, edited in the app and saved to the data volume."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator

RULES: dict[str, dict[str, str]] = {
    "blocklist": {"name": "Blocklisted address",
                  "help": "Any transaction with an address on your blocklist."},
    "lookalike_address": {"name": "Lookalike address (address poisoning)",
                          "help": "An address that starts and ends like one you've paid before, "
                                  "but is a different address."},
    "new_counterparty": {"name": "Payment to a new address",
                         "help": "The first payment to an address this wallet has never dealt with, "
                                 "after the learning period."},
    "large_outflow": {"name": "Large outgoing amount",
                      "help": "An outgoing payment at or above the large-payment threshold for its asset."},
    "amount_outlier": {"name": "Unusually large for this wallet",
                       "help": "An outgoing payment far above this wallet's typical (median) payment."},
    "wallet_drain": {"name": "Wallet drained",
                     "help": "A payment that empties most of the wallet's balance at once."},
    "burst": {"name": "Burst of outgoing payments",
              "help": "Many outgoing payments in a short time window."},
    "quiet_hours": {"name": "Activity at unusual hours",
                    "help": "Outgoing payments or account changes during your quiet hours."},
    "dust": {"name": "Dust / spam payments",
             "help": "Tiny incoming payments, often used for spam or to plant lookalike addresses."},
    "account_change": {"name": "Account security changes",
                       "help": "Signers, master key weight or thresholds changed, account merged, "
                               "or a new trustline added."},
    "token_approval": {"name": "Token spending approvals",
                       "help": "EVM chains: a contract was allowed to spend your tokens, "
                               "especially without a limit."},
}

DEFAULT_LARGE_OUTFLOW = {"Pi": 1000, "Test-Pi": 1000, "XLM": 5000, "BTC": 0.1,
                         "ETH": 1, "POL": 2000, "BNB": 2}
DEFAULT_DUST = {"Pi": 0.01, "Test-Pi": 0.01, "XLM": 0.01, "BTC": 0.00001,
                "ETH": 0.0001, "POL": 0.01, "BNB": 0.0001}


class AddressEntry(BaseModel):
    address: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=200)

    @field_validator("address")
    @classmethod
    def strip(cls, value: str) -> str:
        return value.strip()


class Settings(BaseModel):
    enabled: dict[str, bool] = Field(default_factory=lambda: {rule: True for rule in RULES})
    large_outflow: dict[str, float] = Field(default_factory=lambda: dict(DEFAULT_LARGE_OUTFLOW))
    dust_threshold: dict[str, float] = Field(default_factory=lambda: dict(DEFAULT_DUST))
    outlier_multiplier: float = Field(default=5.0, ge=1.0, le=1000)
    outlier_min_history: int = Field(default=5, ge=1, le=1000)
    drain_percent: float = Field(default=90.0, ge=1, le=100)
    burst_count: int = Field(default=4, ge=2, le=1000)
    burst_window_minutes: int = Field(default=15, ge=1, le=10080)
    quiet_hours_start: int = Field(default=0, ge=0, le=23)
    quiet_hours_end: int = Field(default=6, ge=0, le=23)
    baseline_days: int = Field(default=14, ge=0, le=3650)
    lookalike_chars: int = Field(default=4, ge=2, le=12)
    history_limit: int = Field(default=500, ge=10, le=2000)
    blocklist: list[AddressEntry] = Field(default_factory=list, max_length=5000)
    trusted: list[AddressEntry] = Field(default_factory=list, max_length=5000)

    @field_validator("enabled")
    @classmethod
    def known_rules(cls, value: dict[str, bool]) -> dict[str, bool]:
        merged = {rule: True for rule in RULES}
        merged.update({k: bool(v) for k, v in value.items() if k in RULES})
        return merged

    @field_validator("large_outflow", "dust_threshold")
    @classmethod
    def non_negative(cls, value: dict[str, float]) -> dict[str, float]:
        if any(v < 0 for v in value.values()):
            raise ValueError("thresholds can't be negative")
        return {k.strip(): v for k, v in value.items() if k.strip()}


class SettingsStore:
    def __init__(self, data_dir: Path):
        self.path = data_dir / "settings.json"
        self.history_path = data_dir / "history.json"
        data_dir.mkdir(parents=True, exist_ok=True)

    def load(self) -> Settings:
        try:
            return Settings.model_validate(json.loads(self.path.read_text()))
        except FileNotFoundError:
            return Settings()
        except (ValueError, OSError):
            # A damaged file shouldn't take the app down; start from defaults.
            return Settings()

    def save(self, settings: Settings) -> None:
        _atomic_write(self.path, settings.model_dump_json(indent=2))

    def history(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.history_path.read_text())
            return data if isinstance(data, list) else []
        except (FileNotFoundError, ValueError, OSError):
            return []

    def add_history(self, entry: dict[str, Any], keep: int = 25) -> None:
        items = [h for h in self.history()
                 if not (h.get("chain") == entry["chain"] and h.get("address") == entry["address"])]
        items.insert(0, entry)
        _atomic_write(self.history_path, json.dumps(items[:keep], indent=2))


def _atomic_write(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
