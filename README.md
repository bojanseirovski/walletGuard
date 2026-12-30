# walletGuard: Wallet Sentinel

Scan a crypto wallet and flag activity that looks like fraud or an account takeover.
Built to run as a **SoloHost app** in Pi Desktop: it runs on the user's own computer, and
scans only send the address you enter to that chain's public data source.

## What it checks

| Group | Rule | Default |
| --- | --- | --- |
| Suspicious addresses | **Blocklisted address**: any transaction with an address on your blocklist | high |
| | **Lookalike address (address poisoning)**: an address that starts and ends like one you've paid, but isn't | medium, high if you paid it |
| | **Payment to a new address**: first payment to an unknown address, after a 14-day learning period | low, medium if large |
| Unusual amounts | **Large outgoing amount**: at or above a per-asset threshold | high |
| | **Unusually large for this wallet**: more than 5× the wallet's median payment | medium |
| | **Wallet drained**: one payment takes 90 %+ of the balance (rebuilt from history) | high |
| Bursts and timing | **Burst**: 4+ outgoing payments within 15 minutes | medium |
| | **Quiet hours**: outgoing payments or account changes between 00:00 and 06:00 local time | low |
| | **Dust / spam**: tiny incoming payments | low |
| Account changes | **Account security changes** (Pi/Stellar): signer added, master key weight or thresholds changed, account merged; new trustlines | high / medium |
| | **Token approvals** (EVM): unlimited or limited spending approvals, `setApprovalForAll` | high / medium |

Every rule can be switched off and tuned in the app (**Rules** tab). The blocklist and
trusted list live in the **Address lists** tab. Everything is saved in a Docker volume.
The 0–100 risk score counts each rule's worst finding in full and repeats a little.

## Chains

| Chain | Data source | Needs |
| --- | --- | --- |
| Pi Mainnet | Pi Horizon, `https://api.mainnet.minepi.com` (or your own node) | nothing |
| Pi Testnet | `https://api.testnet.minepi.com` | nothing |
| Stellar | `https://horizon.stellar.org` | nothing |
| Bitcoin | mempool.space Esplora API | nothing |
| Ethereum, Polygon, Arbitrum, OP Mainnet, Base, BNB Smart Chain | Etherscan V2 API | an Etherscan API key (some chains need a paid plan) |
| Demo wallet | built-in sample data | nothing, works offline |

The **Demo wallet** is a made-up Pi wallet that goes through a typical takeover: dust from
lookalike addresses at night, a new signer added, master key disabled, a scam token
trustline, a burst of payments to new addresses, and a final sweep to a known scammer.
Use it for demos and your hackathon video.

## Preview it on your computer

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) (Pi Desktop
already requires it).

**Option A: run the package exactly as Pi Desktop will** (from this folder):

```bash
docker build -t ghcr.io/bojanseirovski/wallet-sentinel:0.1.0 .
```

```bash
cd solohost
printf 'DEFAULT_CHAIN=demo\nTZ=UTC\nPI_HORIZON_URL=https://api.mainnet.minepi.com\nETHERSCAN_API_KEY=\n' > .env
docker compose -p wallet-sentinel-preview up -d
```

Open http://127.0.0.1:18473, pick **Demo wallet**, press **Scan wallet**. Stop it with:

```bash
docker compose -p wallet-sentinel-preview down -v
```

**Option B: without Docker** (Python 3.12+):

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
DATA_DIR=./data .venv/bin/uvicorn app.main:app --port 18473
```

On Windows PowerShell use `.venv\Scripts\pip` and `$env:DATA_DIR="./data"; .venv\Scripts\uvicorn app.main:app --port 18473`.

## Tests

```bash
.venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest -q
```

## Project layout

| Path | What it is |
| --- | --- |
| `app/chains/` | One adapter per data source (Horizon, Esplora, Etherscan, demo), all producing the same activity model |
| `app/rules.py` | The fraud rules and the risk score |
| `app/settings.py` | Rule settings and address lists, saved to `/data/settings.json` |
| `app/main.py` | The web API (FastAPI) |
| `app/static/` | The web UI (plain HTML, CSS and JavaScript) |
| `solohost/` | The SoloHost package: `docker-compose.yml` and `config_options.yml` |
| `.github/workflows/publish-image.yml` | Tests, then builds and pushes the image to ghcr.io on a version tag |
| `PUBLISHING.md` | Step-by-step plan to publish on SoloHost and enter Pi Next |

## Limits

- Findings are warnings, not proof. The rules look for patterns common in scams and takeovers.
- EVM chains scan native-coin transfers and token approvals, not ERC-20/NFT transfers yet.
- Only the most recent activity is scanned (500 by default, up to 2000, set in Rules).
- Explorer links for Pi point at `blockexplorer.minepi.com`; check they open the right page before your demo.

## License

Apache License 2.0, see `LICENSE`.
