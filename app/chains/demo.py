"""A built-in sample wallet with a realistic takeover pattern, for demos and testing.

It needs no network access, so it always works, including in a demo video.
"""

from __future__ import annotations

import hashlib
import random
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx

from app.chains.base import ChainAdapter
from app.models import Activity, WalletSnapshot

ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"


def fake_address(seed: str, prefix: str = "", suffix: str = "") -> str:
    digest = hashlib.sha256(seed.encode()).digest() * 3
    body = "".join(ALPHABET[b % 32] for b in digest)
    middle = body[: 55 - len(prefix) - len(suffix)]
    return "G" + prefix + middle + suffix


DEMO_ADDRESS = fake_address("demo-wallet")
FRIEND = fake_address("friend")
SHOP = fake_address("coffee-shop")
EXCHANGE = fake_address("exchange")
SALARY = fake_address("employer")
# Address poisoning: same first 4 and last 4 characters as the shop, different middle.
LOOKALIKE = "G" + SHOP[1:5] + fake_address("poison")[5:51] + SHOP[51:]
ATTACKER_SIGNER = fake_address("attacker-key")
SCAM_TOKEN_ISSUER = fake_address("scam-issuer")
SCAMMER = fake_address("known-scammer")
MULES = [fake_address(f"mule-{i}") for i in range(5)]
SAMPLE_BLOCKLIST = [SCAMMER]


class DemoAdapter(ChainAdapter):
    id = "demo"
    name = "Demo wallet (sample data)"
    native_asset = "Pi"
    address_pattern = re.compile(r".*")
    address_hint = f"Use the sample address {DEMO_ADDRESS}."

    async def fetch(self, client: httpx.AsyncClient, address: str, limit: int) -> WalletSnapshot:
        activities = build_demo_history()
        return WalletSnapshot(chain=self.id, address=DEMO_ADDRESS, native_asset="Pi",
                              balance=Decimal("0.9"), activities=activities[-limit:],
                              notes=["This is sample data, not a real wallet."])


def build_demo_history(now: datetime | None = None) -> list[Activity]:
    rng = random.Random(7)
    now = now or datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)
    start = (now - timedelta(days=90)).replace(hour=0, minute=0)
    out: list[Activity] = []
    counter = 0

    def add(when: datetime, direction: str, kind: str, amount: str, other: list[str], text: str,
            asset: str = "Pi", **details: object) -> None:
        nonlocal counter
        counter += 1
        tx = hashlib.sha256(f"tx-{counter}".encode()).hexdigest()
        out.append(Activity(id=f"demo-{counter}", tx_id=tx, timestamp=when, direction=direction,
                            kind=kind, amount=Decimal(amount), asset=asset, counterparties=other,
                            description=text, details={"operation": "sample", **details}))

    # Three months of ordinary daytime activity.
    add(start + timedelta(hours=10), "in", "transfer", "1500", [SALARY], "Received 1500 Pi")
    for day in range(2, 88, 3):
        when = start + timedelta(days=day, hours=rng.randint(9, 19), minutes=rng.randint(0, 59))
        who, low, high = rng.choice([(SHOP, 2, 9), (FRIEND, 10, 40), (EXCHANGE, 20, 60)])
        amount = str(rng.randint(low, high))
        add(when, "out", "transfer", amount, [who], f"Sent {amount} Pi")
        if day % 15 == 2:
            add(when + timedelta(hours=2), "in", "transfer", "400", [SALARY], "Received 400 Pi")

    # The attack, in the order a real one tends to happen.
    t = now - timedelta(days=2)
    t = t.replace(hour=2, minute=47)
    add(t, "in", "transfer", "0.0001", [LOOKALIKE], "Received 0.0001 Pi")
    add(t + timedelta(minutes=1), "in", "transfer", "0.0001", [fake_address("spam-1")], "Received 0.0001 Pi")
    add(t + timedelta(minutes=2), "in", "transfer", "0.0001", [fake_address("spam-2")], "Received 0.0001 Pi")
    add(t + timedelta(minutes=20), "none", "account_change", "0", [ATTACKER_SIGNER],
        "Added a signer with weight 1", change="signer_added", changes=["signer_added"])
    add(t + timedelta(minutes=21), "none", "account_change", "0", [],
        "Set master key weight to 0", change="master_weight_changed",
        changes=["master_weight_changed"])
    add(t + timedelta(minutes=22), "none", "account_change", "0", [SCAM_TOKEN_ISSUER],
        "Added trustline for PIBONUS", asset="PIBONUS", change="trustline_added")
    for i, mule in enumerate(MULES):
        add(t + timedelta(minutes=25 + i * 2), "out", "transfer", str(60 + i * 15), [mule],
            f"Sent {60 + i * 15} Pi")
    add(t + timedelta(minutes=40), "out", "transfer", "1350", [SCAMMER], "Sent 1350 Pi")
    out.sort(key=lambda a: (a.timestamp, a.id))
    return out
