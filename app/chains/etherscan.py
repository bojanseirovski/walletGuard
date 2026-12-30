"""EVM adapter (Ethereum and compatible chains) using the Etherscan V2 multichain API."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import httpx

from app.chains.base import ChainAdapter, get_json
from app.models import Activity, ChainError, WalletSnapshot

WEI = Decimal(10) ** 18
EVM_ADDRESS = re.compile(r"0x[0-9a-f]{40}")
MAX_UINT256 = 2**256 - 1

APPROVE = "0x095ea7b3"  # approve(address,uint256)
INCREASE_ALLOWANCE = "0x39509351"  # increaseAllowance(address,uint256)
SET_APPROVAL_FOR_ALL = "0xa22cb465"  # setApprovalForAll(address,bool)


class EtherscanAdapter(ChainAdapter):
    address_pattern = EVM_ADDRESS
    address_hint = "Addresses start with 0x followed by 40 hex characters."

    def __init__(self, chain_id: str, name: str, evm_chain_id: int, native_asset: str,
                 explorer: str, api_url: str, api_key: str):
        self.id = chain_id
        self.name = name
        self.evm_chain_id = evm_chain_id
        self.native_asset = native_asset
        self.explorer_tx_url = f"{explorer}/tx/{{tx}}"
        self.explorer_address_url = f"{explorer}/address/{{address}}"
        self.api_url = api_url
        self.api_key = api_key

    def available(self) -> tuple[bool, str]:
        if not self.api_key:
            return False, "Needs an Etherscan API key in the app's install settings."
        return True, ""

    def normalize_address(self, address: str) -> str:
        return address.strip().lower()

    async def _call(self, client: httpx.AsyncClient, **params: Any) -> Any:
        ok, reason = self.available()
        if not ok:
            raise ChainError(reason, 400)
        data = await get_json(client, self.api_url,
                              params={"chainid": self.evm_chain_id, "apikey": self.api_key, **params},
                              source=f"Etherscan ({self.name})")
        if str(data.get("status")) == "1":
            return data.get("result")
        message = str(data.get("message", ""))
        result = data.get("result")
        if "No transactions found" in message:
            return []
        detail = result if isinstance(result, str) else message
        raise ChainError(f"Etherscan ({self.name}) refused the request: {detail or 'unknown error'}")

    async def fetch(self, client: httpx.AsyncClient, address: str, limit: int) -> WalletSnapshot:
        balance_wei = await self._call(client, module="account", action="balance",
                                       address=address, tag="latest")
        txs = await self._call(client, module="account", action="txlist", address=address,
                               startblock=0, endblock=99_999_999, page=1, offset=limit,
                               sort="desc") or []
        activities = [self._to_activity(tx, address) for tx in txs]
        activities.sort(key=lambda a: (a.timestamp, a.id))
        return WalletSnapshot(
            chain=self.id, address=address, native_asset=self.native_asset,
            balance=Decimal(int(balance_wei)) / WEI, activities=activities,
            truncated=len(txs) >= limit,
            notes=["Token (ERC-20/NFT) transfers aren't scanned yet. Native-coin transfers and "
                   "token approvals are."])

    def _to_activity(self, tx: dict[str, Any], me: str) -> Activity:
        sender = (tx.get("from") or "").lower()
        receiver = (tx.get("to") or "").lower()
        value = Decimal(int(tx.get("value") or 0)) / WEI
        data = (tx.get("input") or "0x").lower()
        method = data[:10]
        base = {
            "id": tx.get("hash", ""),
            "tx_id": tx.get("hash", ""),
            "timestamp": datetime.fromtimestamp(int(tx.get("timeStamp") or 0), tz=timezone.utc),
            "successful": str(tx.get("isError", "0")) == "0",
        }
        details: dict[str, Any] = {"function": tx.get("functionName", "") or method}

        if sender == me and method in (APPROVE, INCREASE_ALLOWANCE, SET_APPROVAL_FOR_ALL) and len(data) >= 138:
            spender = "0x" + data[34:74]
            raw = int(data[74:138], 16)
            if method == SET_APPROVAL_FOR_ALL:
                unlimited, granted = raw == 1, raw == 1
                text = ("Gave an operator control of ALL tokens in a collection" if granted
                        else "Revoked an operator's collection-wide approval")
            else:
                unlimited, granted = raw >= MAX_UINT256 // 2, raw > 0
                text = ("Approved UNLIMITED token spending" if unlimited
                        else "Revoked a token approval" if not granted
                        else "Approved limited token spending")
            details.update({"token_contract": receiver, "spender": spender,
                            "unlimited": unlimited, "granted": granted})
            return Activity(**base, direction="out", kind="approval", asset="token",
                            counterparties=[spender], description=text, details=details)

        if sender == me and receiver == me:
            direction = "self"
        elif sender == me:
            direction = "out"
        elif receiver == me:
            direction = "in"
        else:
            direction = "none"
        other = receiver if direction == "out" else sender
        if not receiver and tx.get("contractAddress"):
            other = tx["contractAddress"].lower()
        has_call = data not in ("0x", "")
        if value > 0:
            verb = "Sent" if direction == "out" else "Received"
            text = f"{verb} {value.normalize():f} {self.native_asset}"
            if has_call:
                text += f" with a contract call ({details['function']})"
            kind = "transfer"
        else:
            text = f"Contract call: {details['function'] or 'unknown function'}"
            kind = "contract_call"
        if not base["successful"]:
            text += " (failed)"
        return Activity(**base, direction=direction, kind=kind, amount=value,
                        asset=self.native_asset, counterparties=[other] if other and other != me else [],
                        description=text, details=details)
