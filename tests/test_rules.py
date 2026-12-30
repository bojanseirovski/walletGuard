from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.chains.demo import DEMO_ADDRESS, LOOKALIKE, SAMPLE_BLOCKLIST, build_demo_history
from app.models import Activity, WalletSnapshot
from app.rules import evaluate, risk_level
from app.settings import AddressEntry, Settings

UTC = ZoneInfo("UTC")
T0 = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)


def act(i, direction, amount, other, minutes=0, kind="transfer", **details):
    return Activity(id=str(i), tx_id=f"tx{i}", timestamp=T0 + timedelta(minutes=minutes),
                    direction=direction, kind=kind, amount=Decimal(str(amount)), asset="Pi",
                    counterparties=[other] if other else [], description=f"{direction} {amount}",
                    details=details)


def wallet(acts, balance="10"):
    return WalletSnapshot(chain="pi-mainnet", address="GME", native_asset="Pi",
                          balance=Decimal(balance), activities=acts)


def rules_hit(findings):
    return {f.rule for f in findings}


def test_demo_wallet_triggers_every_pi_rule():
    settings = Settings(blocklist=[AddressEntry(address=a) for a in SAMPLE_BLOCKLIST])
    snap = WalletSnapshot(chain="demo", address=DEMO_ADDRESS, native_asset="Pi",
                          balance=Decimal("0.9"), activities=build_demo_history())
    findings, score = evaluate(snap, settings, UTC)
    expected = {"blocklist", "lookalike_address", "new_counterparty", "large_outflow",
                "wallet_drain", "burst", "quiet_hours", "dust", "account_change"}
    assert expected <= rules_hit(findings)
    assert score == 100 and risk_level(score) == "high"
    lookalike = next(f for f in findings if f.rule == "lookalike_address")
    assert lookalike.severity == "medium" and LOOKALIKE[:6] in lookalike.explanation


def test_quiet_wallet_is_clear():
    acts = [act(i, "out", 10, "GSHOP" + "X" * 20, minutes=i * 60 * 24) for i in range(10)]
    findings, score = evaluate(wallet(acts, balance="500"), Settings(), UTC)
    assert findings == [] and score == 0 and risk_level(score) == "clear"


def test_disabled_rule_is_skipped():
    acts = [act(1, "out", 5000, "GBIG" + "X" * 20)]
    settings = Settings()
    settings.enabled["large_outflow"] = False
    assert "large_outflow" not in rules_hit(evaluate(wallet(acts, "1"), settings, UTC)[0])


def test_amount_outlier_uses_median():
    acts = [act(i, "out", 10, "GSHOP" + "X" * 20, minutes=i) for i in range(6)]
    acts.append(act(99, "out", 80, "GSHOP" + "X" * 20, minutes=100))
    findings, _ = evaluate(wallet(acts, "1000"), Settings(), UTC)
    outlier = [f for f in findings if f.rule == "amount_outlier"]
    assert len(outlier) == 1 and outlier[0].activity_ids == ["99"]


def test_drain_reconstructs_balance():
    acts = [act(1, "in", 100, "GFROM" + "X" * 20), act(2, "out", 95, "GTO" + "X" * 20, minutes=5)]
    findings, _ = evaluate(wallet(acts, "5"), Settings(), UTC)
    drain = [f for f in findings if f.rule == "wallet_drain"]
    assert len(drain) == 1 and "95%" in drain[0].explanation


def test_burst_groups_one_cluster():
    acts = [act(i, "out", 1, f"G{i}" + "X" * 20, minutes=i * 2) for i in range(6)]
    acts.append(act(50, "out", 1, "GLATE" + "X" * 20, minutes=500))
    findings, _ = evaluate(wallet(acts, "100"), Settings(), UTC)
    bursts = [f for f in findings if f.rule == "burst"]
    assert len(bursts) == 1 and len(bursts[0].activity_ids) == 6


def test_quiet_hours_respect_timezone():
    acts = [act(1, "out", 1, "GA" + "X" * 20)]  # 12:00 UTC
    assert "quiet_hours" not in rules_hit(evaluate(wallet(acts, "100"), Settings(), UTC)[0])
    tokyo = ZoneInfo("Asia/Tokyo")  # 21:00 local; quiet hours 20-23 there
    settings = Settings(quiet_hours_start=20, quiet_hours_end=23)
    assert "quiet_hours" in rules_hit(evaluate(wallet(acts, "100"), settings, tokyo)[0])


def test_trusted_suppresses_dust_and_new_counterparty():
    friend = "GFRIEND" + "X" * 20
    acts = [act(i, "out", 10, "GSHOP" + "X" * 20, minutes=i * 60 * 24 * 3) for i in range(8)]
    acts.append(act(20, "in", "0.001", friend, minutes=60 * 24 * 30))
    acts.append(act(21, "out", 10, friend, minutes=60 * 24 * 31))
    plain = rules_hit(evaluate(wallet(acts, "500"), Settings(), UTC)[0])
    assert {"dust", "new_counterparty"} <= plain
    trusted = Settings(trusted=[AddressEntry(address=friend)])
    assert not {"dust", "new_counterparty"} & rules_hit(evaluate(wallet(acts, "500"), trusted, UTC)[0])


def test_token_approval_severity():
    unlimited = act(1, "out", 0, "0xspender", kind="approval", granted=True, unlimited=True,
                    spender="0xspender", token_contract="0xtoken")
    revoke = act(2, "out", 0, "0xspender", kind="approval", granted=False, unlimited=False,
                 spender="0xspender", token_contract="0xtoken")
    findings, _ = evaluate(wallet([unlimited, revoke], "1"), Settings(), UTC)
    approvals = [f for f in findings if f.rule == "token_approval"]
    assert [f.severity for f in approvals] == ["high"]
