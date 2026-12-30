from decimal import Decimal

import httpx
import pytest

from app.chains.esplora import EsploraAdapter
from app.chains.etherscan import EtherscanAdapter
from app.chains.horizon import HorizonAdapter
from app.models import ChainError

ME = "G" + "A" * 55
OTHER = "G" + "B" * 55
SIGNER = "G" + "C" * 55


def client_for(routes):
    def handler(request: httpx.Request) -> httpx.Response:
        for (path, check), response in routes.items():
            if request.url.path == path and (check is None or check(request)):
                return response(request) if callable(response) else response
        return httpx.Response(404, json={"title": "not found"})
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def horizon_ops():
    tx = {"memo": "hello"}
    return {"_embedded": {"records": [
        {"id": "3", "type": "set_options", "created_at": "2026-01-03T03:00:00Z",
         "transaction_hash": "t3", "source_account": ME, "transaction_successful": True,
         "signer_key": SIGNER, "signer_weight": 1, "transaction": tx},
        {"id": "2", "type": "payment", "created_at": "2026-01-02T10:00:00Z",
         "transaction_hash": "t2", "source_account": ME, "from": ME, "to": OTHER,
         "amount": "12.5000000", "asset_type": "native", "transaction_successful": True},
        {"id": "1", "type": "create_account", "created_at": "2026-01-01T10:00:00Z",
         "transaction_hash": "t1", "source_account": OTHER, "funder": OTHER, "account": ME,
         "starting_balance": "100.0000000", "transaction_successful": True},
    ]}, "_links": {"next": {"href": "https://horizon.test/next"}}}


@pytest.mark.anyio
async def test_horizon_parses_payments_and_signer_changes():
    adapter = HorizonAdapter("pi-mainnet", "Pi Mainnet", "Pi", "https://horizon.test")
    routes = {
        (f"/accounts/{ME}", None): httpx.Response(200, json={
            "balances": [{"asset_type": "native", "balance": "87.5"}], "signers": []}),
        (f"/accounts/{ME}/operations", None): httpx.Response(200, json=horizon_ops()),
    }
    async with client_for(routes) as client:
        snap = await adapter.fetch(client, adapter.validate_address(ME.lower()), 50)
    assert snap.balance == Decimal("87.5")
    assert [a.id for a in snap.activities] == ["1", "2", "3"]  # oldest first
    created, paid, signer = snap.activities
    assert created.direction == "in" and created.amount == Decimal(100)
    assert paid.direction == "out" and paid.counterparties == [OTHER] and paid.asset == "Pi"
    assert signer.kind == "account_change" and signer.details["change"] == "signer_added"
    assert signer.details["memo"] == "hello"


@pytest.mark.anyio
async def test_horizon_unknown_account_is_friendly():
    adapter = HorizonAdapter("pi-mainnet", "Pi Mainnet", "Pi", "https://horizon.test")
    async with client_for({}) as client:
        with pytest.raises(ChainError) as err:
            await adapter.fetch(client, ME, 50)
    assert err.value.status == 404 and "never have been funded" in str(err.value)


def test_address_validation():
    adapter = HorizonAdapter("pi-mainnet", "Pi Mainnet", "Pi", "https://horizon.test")
    with pytest.raises(ChainError):
        adapter.validate_address("../accounts")
    assert EsploraAdapter("https://x").validate_address("BC1QW508D6QEJXTDG4Y5R3ZARVARY0C5XW7KV8F3T4")


@pytest.mark.anyio
async def test_esplora_direction_and_amounts():
    me = "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"
    them = "bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq"
    adapter = EsploraAdapter("https://esplora.test/api")
    txs = [
        {"txid": "out1", "fee": 200, "status": {"confirmed": True, "block_time": 1767312000},
         "vin": [{"prevout": {"scriptpubkey_address": me, "value": 100_000}}],
         "vout": [{"scriptpubkey_address": them, "value": 60_000},
                  {"scriptpubkey_address": me, "value": 39_800}]},
        {"txid": "in1", "fee": 150, "status": {"confirmed": True, "block_time": 1767225600},
         "vin": [{"prevout": {"scriptpubkey_address": them, "value": 200_000}}],
         "vout": [{"scriptpubkey_address": me, "value": 100_000},
                  {"scriptpubkey_address": them, "value": 99_850}]},
    ]
    routes = {
        (f"/api/address/{me}", None): httpx.Response(200, json={
            "chain_stats": {"funded_txo_sum": 139_800, "spent_txo_sum": 100_000, "tx_count": 2},
            "mempool_stats": {"funded_txo_sum": 0, "spent_txo_sum": 0, "tx_count": 0}}),
        (f"/api/address/{me}/txs", None): httpx.Response(200, json=txs),
    }
    async with client_for(routes) as client:
        snap = await adapter.fetch(client, me, 100)
    assert snap.balance == Decimal("0.000398")
    received, sent = snap.activities
    assert received.direction == "in" and received.amount == Decimal("0.001")
    assert sent.direction == "out" and sent.amount == Decimal("0.0006") and sent.counterparties == [them]


@pytest.mark.anyio
async def test_etherscan_detects_unlimited_approval_and_transfers():
    me = "0x" + "1" * 40
    spender = "0x" + "2" * 40
    token = "0x" + "3" * 40
    approve_input = "0x095ea7b3" + "0" * 24 + spender[2:] + "f" * 64
    txs = [
        {"hash": "0xa", "timeStamp": "1767312000", "from": me, "to": token, "value": "0",
         "input": approve_input, "isError": "0", "functionName": "approve(address spender, uint256 amount)"},
        {"hash": "0xb", "timeStamp": "1767225600", "from": spender, "to": me,
         "value": "1500000000000000000", "input": "0x", "isError": "0"},
    ]

    def route(request: httpx.Request) -> httpx.Response:
        action = request.url.params["action"]
        assert request.url.params["chainid"] == "1"
        if action == "balance":
            return httpx.Response(200, json={"status": "1", "message": "OK", "result": "2000000000000000000"})
        return httpx.Response(200, json={"status": "1", "message": "OK", "result": txs})

    adapter = EtherscanAdapter("ethereum", "Ethereum", 1, "ETH", "https://etherscan.io",
                               "https://etherscan.test/v2/api", "KEY")
    async with client_for({("/v2/api", None): route}) as client:
        snap = await adapter.fetch(client, adapter.validate_address(me.upper().replace("0X", "0x")), 100)
    assert snap.balance == Decimal(2)
    incoming, approval = snap.activities
    assert incoming.direction == "in" and incoming.amount == Decimal("1.5")
    assert approval.kind == "approval" and approval.details["unlimited"] is True
    assert approval.counterparties == [spender]


@pytest.mark.anyio
async def test_etherscan_without_key_is_unavailable():
    adapter = EtherscanAdapter("ethereum", "Ethereum", 1, "ETH", "https://etherscan.io",
                               "https://etherscan.test/v2/api", "")
    assert adapter.available()[0] is False
    async with client_for({}) as client:
        with pytest.raises(ChainError):
            await adapter.fetch(client, "0x" + "1" * 40, 10)


@pytest.fixture
def anyio_backend():
    return "asyncio"
