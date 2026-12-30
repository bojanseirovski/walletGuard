"""Horizon adapter: Pi Network (Mainnet/Testnet) and Stellar.

Pi's blockchain is built on Stellar Core, so both expose the same Horizon REST API.
"""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.chains.base import ChainAdapter, get_json
from app.models import Activity, ChainError, WalletSnapshot

STELLAR_ADDRESS = re.compile(r"G[A-Z2-7]{55}")
PAGE_SIZE = 200


def _dec(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError):
        return Decimal(0)


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class HorizonAdapter(ChainAdapter):
    address_pattern = STELLAR_ADDRESS
    address_hint = "Addresses start with G and are 56 characters long."

    def __init__(self, chain_id: str, name: str, native_asset: str, base_url: str,
                 explorer_tx_url: str = "", explorer_address_url: str = ""):
        self.id = chain_id
        self.name = name
        self.native_asset = native_asset
        self.base_url = base_url.rstrip("/")
        self.explorer_tx_url = explorer_tx_url
        self.explorer_address_url = explorer_address_url

    def normalize_address(self, address: str) -> str:
        return address.strip().upper()

    async def fetch(self, client: httpx.AsyncClient, address: str, limit: int) -> WalletSnapshot:
        source = f"{self.name} Horizon ({self.base_url})"
        notes: list[str] = []
        try:
            account = await get_json(client, f"{self.base_url}/accounts/{address}", source=source)
        except ChainError as exc:
            if exc.status == 404:
                raise ChainError(
                    f"This address has no account on {self.name}. It may never have been "
                    "funded, or it was merged into another account.", 404) from exc
            raise
        balance = None
        for entry in account.get("balances", []):
            if entry.get("asset_type") == "native":
                balance = _dec(entry.get("balance"))
        signers = account.get("signers", [])
        if len(signers) > 1:
            notes.append(f"This account has {len(signers)} signers. Make sure you recognise all of them.")

        records: list[dict[str, Any]] = []
        url: str | None = f"{self.base_url}/accounts/{address}/operations"
        params: dict[str, Any] | None = {
            "order": "desc", "limit": min(PAGE_SIZE, limit), "join": "transactions",
            "include_failed": "true",
        }
        truncated = False
        while url and len(records) < limit:
            page = await get_json(client, url, params=params, source=source)
            batch = page.get("_embedded", {}).get("records", [])
            records.extend(batch)
            if len(batch) < (params or {}).get("limit", PAGE_SIZE):
                url = None
                break
            next_href = page.get("_links", {}).get("next", {}).get("href")
            url, params = (next_href, None) if next_href else (None, None)
        if len(records) > limit or url:
            truncated = True
        records = records[:limit]

        activities = [self._to_activity(op, address) for op in records]
        activities.sort(key=lambda a: (a.timestamp, a.id))
        return WalletSnapshot(chain=self.id, address=address, native_asset=self.native_asset,
                              balance=balance, activities=activities, truncated=truncated,
                              notes=notes)

    # -- parsing -------------------------------------------------------------

    def _asset(self, op: dict[str, Any], prefix: str = "") -> str:
        asset_type = op.get(f"{prefix}asset_type")
        if asset_type == "native":
            return self.native_asset
        code = op.get(f"{prefix}asset_code")
        return code or "unknown asset"

    def _to_activity(self, op: dict[str, Any], me: str) -> Activity:
        op_type = op.get("type", "unknown")
        tx = op.get("transaction") or {}
        base = {
            "id": str(op.get("id")),
            "tx_id": op.get("transaction_hash", ""),
            "timestamp": _ts(op.get("created_at", "1970-01-01T00:00:00Z")),
            "successful": bool(op.get("transaction_successful", True)),
        }
        details: dict[str, Any] = {"operation": op_type}
        if tx.get("memo"):
            details["memo"] = str(tx.get("memo"))[:64]
        source = op.get("source_account", "")

        if op_type == "payment" or op_type.startswith("path_payment"):
            sender, receiver = op.get("from", source), op.get("to", "")
            asset = self._asset(op)
            amount = _dec(op.get("amount"))
            if sender == me and receiver == me:
                direction = "self"
            elif sender == me:
                direction = "out"
                if op_type.startswith("path_payment"):  # what left this wallet
                    amount, asset = _dec(op.get("source_amount")), self._asset(op, "source_")
            else:
                direction = "in"
            other = receiver if direction == "out" else sender
            verb = "Sent" if direction == "out" else "Received"
            return Activity(**base, direction=direction, kind="transfer", amount=amount,
                            asset=asset, counterparties=[other] if other != me else [],
                            description=f"{verb} {amount.normalize():f} {asset}", details=details)

        if op_type == "create_account":
            funder, created = op.get("funder", source), op.get("account", "")
            amount = _dec(op.get("starting_balance"))
            if funder == me:
                return Activity(**base, direction="out", kind="transfer", amount=amount,
                                asset=self.native_asset, counterparties=[created],
                                description=f"Created and funded a new account with "
                                            f"{amount.normalize():f} {self.native_asset}",
                                details=details)
            return Activity(**base, direction="in", kind="transfer", amount=amount,
                            asset=self.native_asset, counterparties=[funder],
                            description=f"Account created with {amount.normalize():f} "
                                        f"{self.native_asset}", details=details)

        if op_type == "account_merge":
            merged, into = op.get("account", source), op.get("into", "")
            if merged == me:
                details["change"] = "account_merge"
                return Activity(**base, direction="out", kind="account_change",
                                asset=self.native_asset, counterparties=[into],
                                description="Account merged: its whole balance moved to another "
                                            "account and the account was closed", details=details)
            return Activity(**base, direction="in", kind="transfer", asset=self.native_asset,
                            counterparties=[merged],
                            description="Received the balance of a merged account", details=details)

        if op_type == "set_options":
            return self._set_options(op, base, details)

        if op_type == "change_trust":
            asset = op.get("asset_code") or self._asset(op)
            removed = _dec(op.get("limit")) == 0
            details.update({"change": "trustline_removed" if removed else "trustline_added",
                            "asset_issuer": op.get("asset_issuer", "")})
            issuer = op.get("asset_issuer", "")
            return Activity(**base, direction="none", kind="account_change", asset=asset,
                            counterparties=[issuer] if issuer else [],
                            description=f"{'Removed' if removed else 'Added'} trustline for {asset}",
                            details=details)

        if op_type == "create_claimable_balance":
            asset_text = op.get("asset", "")
            asset = self.native_asset if asset_text == "native" else asset_text.split(":")[0]
            claimants = [c.get("destination", "") for c in op.get("claimants", [])]
            others = [c for c in claimants if c and c != me]
            amount = _dec(op.get("amount"))
            if source == me and others:
                return Activity(**base, direction="out", kind="transfer", amount=amount,
                                asset=asset, counterparties=others,
                                description=f"Locked {amount.normalize():f} {asset} in a claimable "
                                            "balance for another account", details=details)
            return Activity(**base, direction="none", kind="other", amount=amount, asset=asset,
                            counterparties=[source] if source and source != me else [],
                            description=f"Claimable balance of {amount.normalize():f} {asset} "
                                        "created", details=details)

        if op_type == "clawback":
            amount = _dec(op.get("amount"))
            asset = self._asset(op)
            return Activity(**base, direction="out", kind="transfer", amount=amount, asset=asset,
                            counterparties=[source] if source != me else [],
                            description=f"Issuer clawed back {amount.normalize():f} {asset}",
                            details=details)

        label = op_type.replace("_", " ")
        return Activity(**base, direction="none", kind="other",
                        counterparties=[source] if source and source != me else [],
                        description=label[:1].upper() + label[1:], details=details)

    def _set_options(self, op: dict[str, Any], base: dict[str, Any],
                     details: dict[str, Any]) -> Activity:
        changes: list[str] = []
        counterparties: list[str] = []
        if "signer_key" in op:
            weight = int(op.get("signer_weight", 0) or 0)
            signer = op.get("signer_key", "")
            counterparties.append(signer)
            if weight == 0:
                changes.append("signer_removed")
                text = "Removed a signer"
            else:
                changes.append("signer_added")
                text = f"Added a signer with weight {weight}"
        else:
            text = ""
        if "master_key_weight" in op:
            changes.append("master_weight_changed")
            text = (text + "; " if text else "") + f"Set master key weight to {op['master_key_weight']}"
        thresholds = [k for k in ("low_threshold", "med_threshold", "high_threshold") if k in op]
        if thresholds:
            changes.append("thresholds_changed")
            text = (text + "; " if text else "") + "Changed signing thresholds"
        if "home_domain" in op:
            changes.append("home_domain_changed")
            text = (text + "; " if text else "") + f"Set home domain to {op['home_domain'] or '(empty)'}"
        if op.get("set_flags_s") or op.get("clear_flags_s"):
            changes.append("flags_changed")
            text = (text + "; " if text else "") + "Changed account flags"
        if not changes:
            changes.append("options_changed")
            text = "Changed account options"
        details.update({"change": changes[0], "changes": changes})
        if "signer_weight" in op:
            details["signer_weight"] = op.get("signer_weight")
        if "master_key_weight" in op:
            details["master_key_weight"] = op.get("master_key_weight")
        return Activity(**base, direction="none", kind="account_change",
                        counterparties=counterparties, description=text, details=details)
