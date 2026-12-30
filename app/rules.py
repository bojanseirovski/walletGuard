"""Fraud rules. Each rule reads a wallet's history and returns findings."""

from __future__ import annotations

import statistics
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.models import SEVERITY_WEIGHT, Activity, Finding, WalletSnapshot
from app.settings import RULES, Settings

HIGH_RISK_CHANGES = {"signer_added", "master_weight_changed", "thresholds_changed", "account_merge"}


class Context:
    def __init__(self, wallet: WalletSnapshot, settings: Settings, tz: ZoneInfo):
        self.wallet = wallet
        self.settings = settings
        self.tz = tz
        self.me = wallet.address
        self.activities = wallet.activities  # oldest first
        self.blocked = {_key(e.address): e.note for e in settings.blocklist}
        self.trusted = {_key(e.address) for e in settings.trusted}

    def is_trusted(self, address: str) -> bool:
        return _key(address) in self.trusted

    def outgoing(self) -> list[Activity]:
        return [a for a in self.activities
                if a.successful and a.direction == "out" and a.kind == "transfer"]


def _key(address: str) -> str:
    address = address.strip()
    return address.lower() if address.lower().startswith(("0x", "bc1")) else address


def _short(address: str) -> str:
    return address if len(address) <= 14 else f"{address[:6]}…{address[-6:]}"


def _amount(value: Decimal) -> str:
    return f"{value.normalize():f}"


def _finding(rule: str, severity: str, explanation: str, activities: list[Activity],
             title: str | None = None) -> Finding:
    return Finding(rule=rule, severity=severity, title=title or RULES[rule]["name"],
                   explanation=explanation, activity_ids=[a.id for a in activities],
                   tx_ids=sorted({a.tx_id for a in activities if a.tx_id}))


# -- suspicious addresses ------------------------------------------------------

def rule_blocklist(ctx: Context) -> list[Finding]:
    findings = []
    for act in ctx.activities:
        for other in act.counterparties:
            if _key(other) in ctx.blocked:
                note = ctx.blocked[_key(other)]
                verb = {"out": "sent to", "in": "received from"}.get(act.direction, "involved")
                findings.append(_finding(
                    "blocklist", "high",
                    f"{act.description}: {verb} blocklisted address {_short(other)}"
                    + (f" ({note})" if note else "") + ".", [act]))
    return findings


def _type_prefix(address: str) -> int:
    lowered = address.lower()
    if lowered.startswith("0x"):
        return 2
    if lowered.startswith("bc1"):
        return 4
    return 1


def rule_lookalike(ctx: Context) -> list[Finding]:
    n = ctx.settings.lookalike_chars
    paid = {c for a in ctx.outgoing() for c in a.counterparties}
    if not paid:
        return []

    def signature(address: str) -> tuple[str, str]:
        key = _key(address)
        p = _type_prefix(key)
        return key[: p + n], key[-n:]

    by_signature: dict[tuple[str, str], set[str]] = {}
    for address in paid:
        if len(address) > 2 * n + 4:
            by_signature.setdefault(signature(address), set()).add(_key(address))

    flagged: dict[str, list[Activity]] = {}
    targets: dict[str, str] = {}
    for act in ctx.activities:
        for other in act.counterparties:
            key = _key(other)
            if len(other) <= 2 * n + 4 or ctx.is_trusted(other):
                continue
            genuine = by_signature.get(signature(other), set()) - {key}
            if genuine:
                flagged.setdefault(other, []).append(act)
                targets[other] = next(iter(genuine))
    findings = []
    for other, acts in flagged.items():
        sent = [a for a in acts if a.direction == "out"]
        severity = "high" if sent else "medium"
        what = ("This wallet SENT funds to it, which is how address poisoning steals money."
                if sent else "It contacted this wallet, which is the set-up step of address "
                             "poisoning. Never copy addresses from your history.")
        findings.append(_finding(
            "lookalike_address", severity,
            f"{_short(other)} looks like {_short(targets[other])}, an address you've paid before, "
            f"but it's a different address. {what}", acts))
    return findings


def rule_new_counterparty(ctx: Context) -> list[Finding]:
    if not ctx.activities:
        return []
    learn_until = ctx.activities[0].timestamp + timedelta(days=ctx.settings.baseline_days)
    outgoing_ids = {a.id for a in ctx.outgoing()}
    seen: set[str] = set()
    findings = []
    for index, act in enumerate(ctx.activities):
        others = [_key(c) for c in act.counterparties]
        if act.id in outgoing_ids and act.timestamp >= learn_until and index >= 5:
            new = [c for c, k in zip(act.counterparties, others)
                   if k not in seen and not ctx.is_trusted(c) and k not in ctx.blocked]
            if new:
                threshold = ctx.settings.large_outflow.get(act.asset)
                severity = ("medium" if threshold and act.amount >= Decimal(str(threshold)) / 4
                            else "low")
                findings.append(_finding(
                    "new_counterparty", severity,
                    f"{act.description} to {', '.join(_short(c) for c in new)}, an address this "
                    "wallet had never dealt with before.", [act]))
        # Unsolicited dust doesn't make an address "known": that's how poisoning works.
        if not _is_dust(ctx, act):
            seen.update(others)
    return findings


def _is_dust(ctx: Context, act: Activity) -> bool:
    threshold = ctx.settings.dust_threshold.get(act.asset)
    return (act.direction == "in" and act.kind == "transfer" and bool(threshold)
            and 0 < act.amount <= Decimal(str(threshold)))


# -- unusual amounts -----------------------------------------------------------

def rule_large_outflow(ctx: Context) -> list[Finding]:
    findings = []
    for act in ctx.outgoing():
        threshold = ctx.settings.large_outflow.get(act.asset)
        if threshold and act.amount >= Decimal(str(threshold)):
            findings.append(_finding(
                "large_outflow", "high",
                f"{act.description}, at or above your large-payment threshold of "
                f"{_amount(Decimal(str(threshold)))} {act.asset}.", [act]))
    return findings


def rule_amount_outlier(ctx: Context) -> list[Finding]:
    findings = []
    history: dict[str, list[Decimal]] = {}
    for act in ctx.outgoing():
        previous = history.setdefault(act.asset, [])
        threshold = ctx.settings.large_outflow.get(act.asset)
        already_large = bool(threshold) and act.amount >= Decimal(str(threshold))
        if len(previous) >= ctx.settings.outlier_min_history and not already_large:
            median = statistics.median(previous)
            limit = median * Decimal(str(ctx.settings.outlier_multiplier))
            if median > 0 and act.amount > limit:
                ratio = act.amount / median
                findings.append(_finding(
                    "amount_outlier", "medium",
                    f"{act.description}, about {ratio:.0f}× this wallet's typical payment of "
                    f"{_amount(median)} {act.asset}.", [act]))
        previous.append(act.amount)
    return findings


def rule_wallet_drain(ctx: Context) -> list[Finding]:
    """Rebuild the native balance backwards from today's balance, then flag big sweeps."""
    if ctx.wallet.balance is None:
        return []
    asset = ctx.wallet.native_asset
    running = ctx.wallet.balance
    findings = []
    share = Decimal(str(ctx.settings.drain_percent)) / 100
    for act in reversed(ctx.activities):
        if not act.successful or act.asset != asset or act.kind != "transfer":
            continue
        if act.direction == "out":
            before = running + act.amount
            if before > 0 and act.amount >= before * share and act.amount > 0:
                left = max(before - act.amount, Decimal(0))
                findings.append(_finding(
                    "wallet_drain", "high",
                    f"{act.description}, {act.amount / before:.0%} of the roughly "
                    f"{_amount(before.quantize(Decimal('0.0001')))} {asset} the wallet held, "
                    f"leaving about {_amount(left.quantize(Decimal('0.0001')))} {asset}.", [act]))
            running = before
        elif act.direction == "in":
            running = max(running - act.amount, Decimal(0))
    findings.reverse()
    return findings


# -- bursts and timing ---------------------------------------------------------

def rule_burst(ctx: Context) -> list[Finding]:
    outgoing = ctx.outgoing()
    window = timedelta(minutes=ctx.settings.burst_window_minutes)
    need = ctx.settings.burst_count
    findings = []
    i = 0
    while i < len(outgoing):
        j = i
        while j + 1 < len(outgoing) and outgoing[j + 1].timestamp - outgoing[i].timestamp <= window:
            j += 1
        if j - i + 1 >= need:
            # Extend the cluster while payments keep coming within the window of the last one.
            while j + 1 < len(outgoing) and outgoing[j + 1].timestamp - outgoing[j].timestamp <= window:
                j += 1
            cluster = outgoing[i:j + 1]
            minutes = (cluster[-1].timestamp - cluster[0].timestamp).total_seconds() / 60
            assets = sorted({a.asset for a in cluster})
            totals = ", ".join(
                f"{_amount(sum((a.amount for a in cluster if a.asset == s), Decimal(0)))} {s}"
                for s in assets)
            recipients = len({c for a in cluster for c in a.counterparties})
            findings.append(_finding(
                "burst", "medium",
                f"{len(cluster)} outgoing payments within {minutes:.0f} minutes to {recipients} "
                f"address(es), {totals} in total.", cluster))
            i = j + 1
        else:
            i += 1
    return findings


def rule_quiet_hours(ctx: Context) -> list[Finding]:
    start, end = ctx.settings.quiet_hours_start, ctx.settings.quiet_hours_end
    if start == end:
        return []

    def quiet(hour: int) -> bool:
        return start <= hour < end if start < end else hour >= start or hour < end

    hits = [a for a in ctx.activities
            if a.successful and (a.direction == "out" or a.kind in ("account_change", "approval"))
            and quiet(a.timestamp.astimezone(ctx.tz).hour)]
    if not hits:
        return []
    zone = getattr(ctx.tz, "key", "UTC")
    return [_finding(
        "quiet_hours", "low",
        f"{len(hits)} outgoing payment(s) or account change(s) between {start:02d}:00 and "
        f"{end:02d}:00 ({zone}). Check that you made them.", hits)]


def rule_dust(ctx: Context) -> list[Finding]:
    hits = [act for act in ctx.activities
            if _is_dust(ctx, act) and not any(ctx.is_trusted(c) for c in act.counterparties)]
    if not hits:
        return []
    senders = {c for a in hits for c in a.counterparties}
    return [_finding(
        "dust", "low",
        f"{len(hits)} tiny incoming payment(s) from {len(senders)} address(es). Dust is often "
        "spam or a set-up for address poisoning. Don't interact with these senders.", hits)]


# -- account changes -----------------------------------------------------------

def rule_account_change(ctx: Context) -> list[Finding]:
    findings = []
    for act in ctx.activities:
        if act.kind != "account_change" or not act.successful:
            continue
        changes = set(act.details.get("changes") or [act.details.get("change", "")])
        if changes & HIGH_RISK_CHANGES:
            severity = "high"
            why = ("Changing who can sign is the most common way an attacker takes over a Stellar-"
                   "style account. If you didn't do this, move funds from a safe device now."
                   if "account_merge" not in changes else
                   "Merging closes the account and sends its entire balance elsewhere.")
        elif "trustline_added" in changes:
            severity = "medium"
            why = "New tokens are often used in airdrop scams. Only hold assets you recognise."
        else:
            severity = "low"
            why = "Check that you made this change."
        findings.append(_finding("account_change", severity, f"{act.description}. {why}", [act]))
    return findings


def rule_token_approval(ctx: Context) -> list[Finding]:
    findings = []
    for act in ctx.activities:
        if act.kind != "approval" or not act.successful or not act.details.get("granted"):
            continue
        spender = act.details.get("spender", "")
        unlimited = bool(act.details.get("unlimited"))
        findings.append(_finding(
            "token_approval", "high" if unlimited else "medium",
            f"{act.description} by {_short(spender)} on token contract "
            f"{_short(act.details.get('token_contract', ''))}. Approvals keep working until you "
            "revoke them; remove any you don't need.", [act]))
    return findings


RULE_FUNCTIONS: dict[str, Callable[[Context], list[Finding]]] = {
    "blocklist": rule_blocklist,
    "lookalike_address": rule_lookalike,
    "new_counterparty": rule_new_counterparty,
    "large_outflow": rule_large_outflow,
    "amount_outlier": rule_amount_outlier,
    "wallet_drain": rule_wallet_drain,
    "burst": rule_burst,
    "quiet_hours": rule_quiet_hours,
    "dust": rule_dust,
    "account_change": rule_account_change,
    "token_approval": rule_token_approval,
}
assert set(RULE_FUNCTIONS) == set(RULES)

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2, "info": 3}


def evaluate(wallet: WalletSnapshot, settings: Settings, tz: ZoneInfo) -> tuple[list[Finding], int]:
    ctx = Context(wallet, settings, tz)
    findings: list[Finding] = []
    for rule, function in RULE_FUNCTIONS.items():
        if settings.enabled.get(rule, True):
            findings.extend(function(ctx))
    findings.sort(key=lambda f: SEVERITY_ORDER[f.severity])
    return findings, risk_score(findings)


def risk_score(findings: list[Finding]) -> int:
    """0-100. Each rule counts its worst finding fully, repeats a little."""
    by_rule: dict[str, list[int]] = {}
    for f in findings:
        by_rule.setdefault(f.rule, []).append(SEVERITY_WEIGHT[f.severity])
    score = 0
    for weights in by_rule.values():
        weights.sort(reverse=True)
        score += weights[0] + 2 * (len(weights) - 1)
    return min(score, 100)


def risk_level(score: int) -> str:
    if score >= 60:
        return "high"
    if score >= 25:
        return "medium"
    if score > 0:
        return "low"
    return "clear"
