"""Bitcoin adapter using an Esplora API (mempool.space or Blockstream)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import httpx

from app.chains.base import ChainAdapter, get_json
from app.models import Activity, WalletSnapshot

SATS = Decimal(100_000_000)
BTC_ADDRESS = re.compile(r"(bc1[ac-hj-np-z02-9]{8,87})|([13][a-km-zA-HJ-NP-Z1-9]{25,34})")


class EsploraAdapter(ChainAdapter):
    id = "bitcoin"
    name = "Bitcoin"
    native_asset = "BTC"
    address_pattern = BTC_ADDRESS
    address_hint = "Addresses start with bc1, 1 or 3."
    explorer_tx_url = "https://mempool.space/tx/{tx}"
    explorer_address_url = "https://mempool.space/address/{address}"

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    def normalize_address(self, address: str) -> str:
        address = address.strip()
        return address.lower() if address.lower().startswith("bc1") else address

    async def fetch(self, client: httpx.AsyncClient, address: str, limit: int) -> WalletSnapshot:
        source = f"Bitcoin Esplora ({self.base_url})"
        info = await get_json(client, f"{self.base_url}/address/{address}", source=source)
        funded = sum(info.get(k, {}).get("funded_txo_sum", 0) for k in ("chain_stats", "mempool_stats"))
        spent = sum(info.get(k, {}).get("spent_txo_sum", 0) for k in ("chain_stats", "mempool_stats"))
        balance = Decimal(funded - spent) / SATS
        total = info.get("chain_stats", {}).get("tx_count", 0) + info.get("mempool_stats", {}).get("tx_count", 0)

        txs: list[dict[str, Any]] = await get_json(
            client, f"{self.base_url}/address/{address}/txs", source=source) or []
        seen = {t.get("txid") for t in txs}
        while len(txs) < min(limit, total):
            confirmed = [t for t in txs if t.get("status", {}).get("confirmed")]
            if not confirmed:
                break
            page = await get_json(
                client, f"{self.base_url}/address/{address}/txs/chain/{confirmed[-1]['txid']}",
                source=source) or []
            page = [t for t in page if t.get("txid") not in seen]
            if not page:
                break
            seen.update(t.get("txid") for t in page)
            txs.extend(page)
        truncated = total > len(txs) or len(txs) > limit
        txs = txs[:limit]

        activities = [self._to_activity(tx, address) for tx in txs]
        activities.sort(key=lambda a: (a.timestamp, a.id))
        return WalletSnapshot(chain=self.id, address=address, native_asset=self.native_asset,
                              balance=balance, activities=activities, truncated=truncated)

    def _to_activity(self, tx: dict[str, Any], me: str) -> Activity:
        status = tx.get("status", {})
        block_time = status.get("block_time")
        timestamp = (datetime.fromtimestamp(block_time, tz=timezone.utc) if block_time
                     else datetime.now(tz=timezone.utc))
        inputs = [v.get("prevout") or {} for v in tx.get("vin", [])]
        outputs = tx.get("vout", [])
        mine_in = sum(i.get("value", 0) for i in inputs if i.get("scriptpubkey_address") == me)
        mine_out = sum(o.get("value", 0) for o in outputs if o.get("scriptpubkey_address") == me)
        details: dict[str, Any] = {"confirmed": bool(status.get("confirmed")),
                                   "fee_sats": tx.get("fee", 0)}
        if mine_in > 0:
            sent = sum(o.get("value", 0) for o in outputs
                       if o.get("scriptpubkey_address") not in (me, None))
            others = sorted({o.get("scriptpubkey_address") for o in outputs
                             if o.get("scriptpubkey_address") not in (me, None)})
            amount = Decimal(sent) / SATS
            direction = "out" if others else "self"
            text = (f"Sent {amount.normalize():f} BTC" if others
                    else "Moved coins between this address's own outputs")
        else:
            others = sorted({i.get("scriptpubkey_address") for i in inputs
                             if i.get("scriptpubkey_address") not in (me, None)})
            amount = Decimal(mine_out) / SATS
            direction = "in"
            text = f"Received {amount.normalize():f} BTC"
        if not status.get("confirmed"):
            text += " (unconfirmed)"
        return Activity(id=tx.get("txid", ""), tx_id=tx.get("txid", ""), timestamp=timestamp,
                        direction=direction, kind="transfer", amount=amount, asset="BTC",
                        counterparties=others, successful=True, description=text, details=details)
