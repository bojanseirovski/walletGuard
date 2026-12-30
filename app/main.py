"""Wallet Sentinel web app: scan a wallet, flag suspicious activity."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import __version__
from app.chains import build_registry
from app.chains.demo import SAMPLE_BLOCKLIST
from app.config import load_config
from app.models import ChainError, format_amount
from app.rules import evaluate, risk_level
from app.settings import RULES, AddressEntry, Settings, SettingsStore

STATIC = Path(__file__).parent / "static"
config = load_config()
registry = build_registry(config)
store = SettingsStore(config.data_dir)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.http = httpx.AsyncClient(
        timeout=config.http_timeout, follow_redirects=True,
        headers={"User-Agent": f"wallet-sentinel/{__version__}", "Accept": "application/json"})
    yield
    await app.state.http.aclose()


app = FastAPI(title="Wallet Sentinel", version=__version__, lifespan=lifespan,
              docs_url=None, redoc_url=None)


class ScanRequest(BaseModel):
    chain: str
    address: str = Field(min_length=1, max_length=120)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/info")
async def info() -> dict[str, Any]:
    chains = [adapter.describe() for adapter in registry.values()]
    default = config.default_chain if config.default_chain in registry else "pi-mainnet"
    return {
        "version": __version__,
        "chains": chains,
        "default_chain": default,
        "timezone": getattr(config.tz, "key", "UTC"),
        "rules": RULES,
        "demo_blocklist": SAMPLE_BLOCKLIST,
    }


@app.get("/api/settings")
async def get_settings() -> Settings:
    return store.load()


@app.put("/api/settings")
async def put_settings(settings: Settings) -> Settings:
    store.save(settings)
    return settings


@app.post("/api/settings/reset")
async def reset_settings() -> Settings:
    current = store.load()
    fresh = Settings(blocklist=current.blocklist, trusted=current.trusted)
    store.save(fresh)
    return fresh


@app.get("/api/history")
async def history() -> list[dict[str, Any]]:
    return store.history()


@app.post("/api/scan")
async def scan(request: ScanRequest) -> dict[str, Any]:
    adapter = registry.get(request.chain)
    if adapter is None:
        raise HTTPException(400, "Unknown chain.")
    ok, reason = adapter.available()
    if not ok:
        raise HTTPException(400, reason)
    settings = store.load()
    if adapter.id == "demo":
        # The sample wallet's "known scammer" only shows up if it's blocklisted.
        known = {e.address for e in settings.blocklist}
        settings.blocklist += [AddressEntry(address=a, note="sample scammer (demo only)")
                               for a in SAMPLE_BLOCKLIST if a not in known]
    try:
        address = adapter.validate_address(request.address)
        wallet = await adapter.fetch(app.state.http, address, settings.history_limit)
    except ChainError as exc:
        raise HTTPException(exc.status if exc.status < 500 else 502, str(exc)) from exc

    findings, score = evaluate(wallet, settings, config.tz)
    flagged: dict[str, list[str]] = {}
    for finding in findings:
        for activity_id in finding.activity_ids:
            flagged.setdefault(activity_id, []).append(finding.severity)
    activities = []
    for act in reversed(wallet.activities):  # newest first for display
        item = act.to_json()
        item["flags"] = flagged.get(act.id, [])
        activities.append(item)
    level = risk_level(score)
    scanned_at = datetime.now(tz=timezone.utc).isoformat()
    store.add_history({"chain": adapter.id, "chain_name": adapter.name, "address": wallet.address,
                       "score": score, "level": level, "findings": len(findings),
                       "scanned_at": scanned_at})
    period = ([wallet.activities[0].timestamp.isoformat(), wallet.activities[-1].timestamp.isoformat()]
              if wallet.activities else None)
    return {
        "chain": adapter.describe(),
        "address": wallet.address,
        "balance": format_amount(wallet.balance) if wallet.balance is not None else None,
        "native_asset": wallet.native_asset,
        "score": score,
        "level": level,
        "findings": [f.to_json() for f in findings],
        "activities": activities,
        "activity_count": len(wallet.activities),
        "period": period,
        "truncated": wallet.truncated,
        "notes": wallet.notes,
        "scanned_at": scanned_at,
    }


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=STATIC), name="static")
