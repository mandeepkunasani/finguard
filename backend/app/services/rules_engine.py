"""Configurable rule-based detection.

Each rule type is a small pure function of (transaction, features, params). Rules are stored in the
`rules` table so administrators can tune thresholds and weights without code changes.
"""
import math
from dataclasses import dataclass
from typing import Callable


@dataclass
class RuleHit:
    code: str
    name: str
    weight: float
    reason: str


def _amount_threshold(t, f, p):
    th = float(p.get("amount", 5000))
    return (t["amount"] >= th, f"Amount {t['amount']:.2f} {t.get('currency', '')} is at or above the {th:.0f} review threshold")


def _amount_deviation(t, f, p):
    z = float(p.get("zscore", 4))
    min_hist = int(p.get("min_history", 5))
    ok = f["history_len_log"] >= math.log1p(min_hist) and f["amount_zscore"] >= z
    return (ok, f"Amount is {f['amount_zscore']:.1f} standard deviations above this account's usual spend ({f['amount_to_mean_ratio']:.1f}x the mean)")


def _velocity(t, f, p):
    mx = int(p.get("max_count_1h", 5))
    return (f["txn_count_1h"] >= mx, f"{int(f['txn_count_1h'])} prior transactions on this account in the last hour (limit {mx})")


def _frequency(t, f, p):
    mx = int(p.get("max_count_24h", 25))
    return (f["txn_count_24h"] >= mx, f"{int(f['txn_count_24h'])} transactions in 24h is unusually frequent (limit {mx})")


def _new_device_location(t, f, p):
    both = bool(p.get("require_both", False))
    nd, nc = f["is_new_device"] > 0, f["is_new_country"] > 0
    fired = (nd and nc) if both else (nd or nc)
    parts = [x for x, on in (("a device never seen on this account", nd), (f"a new country ({t.get('country')})", nc)) if on]
    return (fired, "Transaction from " + " and ".join(parts) if parts else "")


def _failed_attempts(t, f, p):
    mx = int(p.get("max_failed_1h", 3))
    return (f["failed_count_1h"] >= mx, f"{int(f['failed_count_1h'])} failed attempts in the last hour")


def _night_time(t, f, p):
    min_amt = float(p.get("min_amount", 300))
    return (f["is_night"] > 0 and t["amount"] >= min_amt, f"Night-time transaction ({int(f['hour_of_day']):02d}:00 UTC) of {t['amount']:.2f}")


def _high_risk_merchant(t, f, p):
    cats = set(p.get("categories", ["gift_cards", "crypto_exchange", "gambling", "money_transfer"]))
    min_amt = float(p.get("min_amount", 200))
    cat = t.get("merchant_category")
    return (cat in cats and t["amount"] >= min_amt, f"{t['amount']:.2f} at a high-risk merchant category ({cat})")


def _card_testing_sequence(t, f, p):
    n = int(p.get("small_count", 3))
    large = float(p.get("large_min", 300))
    return (f["small_txn_count_1h"] >= n and t["amount"] >= large, f"{int(f['small_txn_count_1h'])} tiny test-like transactions in the last hour followed by {t['amount']:.2f}")


RULE_TYPES: dict[str, Callable] = {
    "amount_threshold": _amount_threshold,
    "amount_deviation": _amount_deviation,
    "velocity": _velocity,
    "frequency": _frequency,
    "new_device_location": _new_device_location,
    "failed_attempts": _failed_attempts,
    "night_time": _night_time,
    "high_risk_merchant": _high_risk_merchant,
    "card_testing_sequence": _card_testing_sequence,
}

DEFAULT_RULES = [
    dict(code="R001", name="Large transaction amount", rule_type="amount_threshold", params={"amount": 5000}, weight=0.25, description="Flags single transactions above an absolute threshold."),
    dict(code="R002", name="Amount far above account norm", rule_type="amount_deviation", params={"zscore": 4, "min_history": 5}, weight=0.35, description="Compares amount against the account's own spending history."),
    dict(code="R003", name="Rapid repeated transactions", rule_type="velocity", params={"max_count_1h": 5}, weight=0.3, description="Many transactions within one hour."),
    dict(code="R004", name="Unusual daily frequency", rule_type="frequency", params={"max_count_24h": 25}, weight=0.15, description="Daily transaction count far above typical behaviour."),
    dict(code="R005", name="New device or location", rule_type="new_device_location", params={"require_both": False}, weight=0.25, description="Device or country not previously seen on the account."),
    dict(code="R006", name="Multiple failed attempts", rule_type="failed_attempts", params={"max_failed_1h": 3}, weight=0.35, description="Repeated failures suggest credential or card testing."),
    dict(code="R007", name="Night-time high value", rule_type="night_time", params={"min_amount": 300}, weight=0.15, description="Higher-value spend between 00:00 and 05:00 UTC."),
    dict(code="R008", name="High-risk merchant category", rule_type="high_risk_merchant", params={"categories": ["gift_cards", "crypto_exchange", "gambling", "money_transfer"], "min_amount": 200}, weight=0.2, description="Categories frequently used to cash out stolen funds."),
    dict(code="R009", name="Card-testing sequence", rule_type="card_testing_sequence", params={"small_count": 3, "large_min": 300}, weight=0.4, description="Several tiny transactions followed by a large one."),
]


def evaluate_rules(txn: dict, features: dict, rules: list) -> tuple[float, list[RuleHit]]:
    """Return (rule_score in [0,1], hits). `rules` are ORM Rule rows or dicts with same fields."""
    hits: list[RuleHit] = []
    for r in rules:
        get = (lambda k: r[k]) if isinstance(r, dict) else (lambda k: getattr(r, k))
        if not get("enabled"):
            continue
        fn = RULE_TYPES.get(get("rule_type"))
        if not fn:
            continue
        fired, reason = fn(txn, features, get("params") or {})
        if fired:
            hits.append(RuleHit(code=get("code"), name=get("name"), weight=float(get("weight")), reason=reason))
    score = min(1.0, sum(h.weight for h in hits))
    return score, hits
