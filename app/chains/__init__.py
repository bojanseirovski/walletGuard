"""Registry of the chains this app can scan."""

from __future__ import annotations

from app.chains.base import ChainAdapter
from app.chains.demo import DemoAdapter
from app.chains.esplora import EsploraAdapter
from app.chains.etherscan import EtherscanAdapter
from app.chains.horizon import HorizonAdapter
from app.config import Config

# (id, display name, EVM chain id, native asset, block explorer)
EVM_CHAINS = [
    ("ethereum", "Ethereum", 1, "ETH", "https://etherscan.io"),
    ("polygon", "Polygon PoS", 137, "POL", "https://polygonscan.com"),
    ("arbitrum", "Arbitrum One", 42161, "ETH", "https://arbiscan.io"),
    ("optimism", "OP Mainnet", 10, "ETH", "https://optimistic.etherscan.io"),
    ("base", "Base", 8453, "ETH", "https://basescan.org"),
    ("bsc", "BNB Smart Chain", 56, "BNB", "https://bscscan.com"),
]


def build_registry(config: Config) -> dict[str, ChainAdapter]:
    adapters: list[ChainAdapter] = [
        HorizonAdapter("pi-mainnet", "Pi Mainnet", "Pi", config.pi_horizon_url,
                       "https://blockexplorer.minepi.com/mainnet/transactions/{tx}",
                       "https://blockexplorer.minepi.com/mainnet/accounts/{address}"),
        HorizonAdapter("pi-testnet", "Pi Testnet", "Test-Pi", config.pi_testnet_horizon_url,
                       "https://blockexplorer.minepi.com/testnet/transactions/{tx}",
                       "https://blockexplorer.minepi.com/testnet/accounts/{address}"),
        HorizonAdapter("stellar", "Stellar", "XLM", config.stellar_horizon_url,
                       "https://stellar.expert/explorer/public/tx/{tx}",
                       "https://stellar.expert/explorer/public/account/{address}"),
        EsploraAdapter(config.bitcoin_esplora_url),
    ]
    for chain_id, name, evm_id, asset, explorer in EVM_CHAINS:
        adapters.append(EtherscanAdapter(chain_id, name, evm_id, asset, explorer,
                                         config.etherscan_api_url, config.etherscan_api_key))
    adapters.append(DemoAdapter())
    return {adapter.id: adapter for adapter in adapters}
