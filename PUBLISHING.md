# Publishing Wallet Sentinel on SoloHost

SoloHost never builds code. It pulls a **public Docker image** and runs it with the two
files in `solohost/`. So publishing has three parts: publish the image, check the package,
and paste the package into SoloHost.

Nothing below has been done yet. Every step is yours to run.

## 1. The code on GitHub

The code lives in https://github.com/bojanseirovski/walletGuard. Every push and pull request
runs `.github/workflows/publish-image.yml`, which runs the tests and a test build. Check it's
green under the repository's **Actions** tab.

## 2. Publish the image

1. Tag the release. The workflow builds for Intel/AMD and ARM (Apple silicon) and pushes
   `ghcr.io/bojanseirovski/wallet-sentinel:0.1.0`:

   ```bash
   git tag v0.1.0 && git push origin v0.1.0
   ```

2. **Make the image public.** GitHub creates new container packages as private, and
   SoloHost can't pull a private image. On GitHub open your profile → **Packages** →
   `wallet-sentinel` → **Package settings** → **Change visibility** → **Public**.
3. Check that anyone can pull it:

   ```bash
   docker logout ghcr.io; docker pull ghcr.io/bojanseirovski/wallet-sentinel:0.1.0
   ```

## 3. Finish and check the package

1. `solohost/docker-compose.yml` already points at `ghcr.io/bojanseirovski/wallet-sentinel:0.1.0`.
2. Run SoloHost's validator (from a clone of https://github.com/pi-node/solohost). It must
   end with `Result: OK`:

   ```bash
   python3 path/to/pi-node/solohost/skills/solohost-package/scripts/validate_api.py solohost
   ```

3. Do one real install check with the published image, as Pi Desktop would:

   ```bash
   cd solohost
   printf 'DEFAULT_CHAIN=pi-mainnet\nTZ=UTC\nPI_HORIZON_URL=https://api.mainnet.minepi.com\nETHERSCAN_API_KEY=\n' > .env
   docker compose -p solohost-check up -d
   ```

   Open http://127.0.0.1:18473, scan a real Pi address and the Demo wallet, then clean up:

   ```bash
   docker compose -p solohost-check down -v && rm .env
   ```

## 4. Publish on SoloHost

1. Open **Pi Desktop** → **SoloHost** (signed in with the Pi account you registered for
   Pi Next with) and start a new app.
2. Paste the contents of `solohost/docker-compose.yml` and `solohost/config_options.yml`
   into their fields and submit. There's no upload; SoloHost only needs the text.
3. Note the **SoloHost app ID** SoloHost gives the app.
4. Install it from SoloHost on your own machine and check that the app tab opens and a scan works.

## 5. Enter Pi Next (deadline: Tuesday, January 5, 2027, 23:59 PT)

1. Record a short demo video: install from SoloHost, scan the Demo wallet, walk through
   the findings, change a rule, add an address to the blocklist, scan a real Pi address.
   Upload it somewhere judges can open without asking for access.
2. In the Pi Developer Console, open the **Hackathon** page → **Add a Solohost app by ID**,
   paste the app ID, add the video link and press **Submit**.
3. Section 6 of the hackathon rules still says entries must be Mainnet apps, while the
   rest of the rules and the portal accept SoloHost apps. Ask in the Pi Next Google Group
   to be sure.

## Releasing an update

1. Bump `__version__` in `app/__init__.py`, commit, then tag and push `vX.Y.Z`.
2. Change the image tag in `solohost/docker-compose.yml` to the new version, re-run the
   validator, and update the app in SoloHost. Always use a fixed version tag, never `latest`.

## Install-form fields (what operators see)

| Field | Writes | Effect |
| --- | --- | --- |
| Chain selected when the app opens | `DEFAULT_CHAIN` | Pre-selects the chain in the scan form |
| Your time zone | `TZ` | Quiet-hours rule and displayed times |
| Pi Mainnet data source | `PI_HORIZON_URL` | Use Pi's public Horizon or your own node's |
| Etherscan API key (optional) | `ETHERSCAN_API_KEY` | Turns on the EVM chains |

Rule settings, the blocklist and the trusted list are edited inside the app and saved in
the `sentinel_data` volume, so they survive restarts and updates.
