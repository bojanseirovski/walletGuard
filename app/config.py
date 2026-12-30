"""Runtime configuration, read from environment variables.

In a SoloHost install these come from the install form (config_options.yml), which
writes them to .env; docker-compose.yml passes them to the container.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _env(name: str, default: str = "") -> str:
    value = os.environ.get(name, "").strip()
    return value or default


@dataclass(frozen=True)
class Config:
    data_dir: Path
    pi_horizon_url: str
    pi_testnet_horizon_url: str
    stellar_horizon_url: str
    bitcoin_esplora_url: str
    etherscan_api_key: str
    etherscan_api_url: str
    default_chain: str
    timezone: str
    http_timeout: float

    @property
    def tz(self) -> ZoneInfo:
        try:
            return ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            return ZoneInfo("UTC")


def load_config() -> Config:
    return Config(
        data_dir=Path(_env("DATA_DIR", "/data")),
        pi_horizon_url=_env("PI_HORIZON_URL", "https://api.mainnet.minepi.com").rstrip("/"),
        pi_testnet_horizon_url=_env(
            "PI_TESTNET_HORIZON_URL", "https://api.testnet.minepi.com"
        ).rstrip("/"),
        stellar_horizon_url=_env("STELLAR_HORIZON_URL", "https://horizon.stellar.org").rstrip("/"),
        bitcoin_esplora_url=_env("BITCOIN_ESPLORA_URL", "https://mempool.space/api").rstrip("/"),
        etherscan_api_key=_env("ETHERSCAN_API_KEY"),
        etherscan_api_url=_env("ETHERSCAN_API_URL", "https://api.etherscan.io/v2/api"),
        default_chain=_env("DEFAULT_CHAIN", "pi-mainnet"),
        timezone=_env("TZ", "UTC"),
        http_timeout=float(_env("HTTP_TIMEOUT", "20")),
    )
