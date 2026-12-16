"""Feature engineering shared by online scoring and offline training.

`compute_features(txn, history)` is the single source of truth. `history` holds the *prior*
transactions of the same account (strictly earlier timestamps), so training never sees the future.
Customer/account identifiers are deliberately NOT features: they would let a model memorise
individuals instead of learning behaviour.
"""
import math
from datetime import datetime

import numpy as np
import pandas as pd

# Prior risk by merchant category (domain knowledge, documented in README). Not learned from labels,
# so it cannot leak test-set information.
MERCHANT_CATEGORY_RISK = {
    "grocery": 0.05, "fuel": 0.1, "restaurant": 0.08, "utilities": 0.03, "pharmacy": 0.06,
    "retail": 0.15, "travel": 0.3, "electronics": 0.45, "digital_goods": 0.55, "gift_cards": 0.7,
    "crypto_exchange": 0.75, "money_transfer": 0.6, "gambling": 0.65, "other": 0.2,
}
CHANNELS = ["online", "pos", "atm", "mobile"]

FEATURE_NAMES = [
    "amount", "log_amount", "amount_zscore", "amount_to_mean_ratio",
    "txn_count_1h", "txn_count_24h", "amount_sum_24h", "secs_since_last_txn_log",
    "hour_of_day", "is_night", "is_weekend",
    "is_new_device", "is_new_country", "is_new_merchant", "distinct_countries_24h",
    "failed_count_1h", "small_txn_count_1h", "merchant_category_risk", "history_len_log",
    "channel_online", "channel_pos", "channel_atm", "channel_mobile",
]

MAX_HISTORY = 200


def _ts(x) -> datetime:
    if isinstance(x, datetime):
        return x
    return pd.Timestamp(x).to_pydatetime().replace(tzinfo=None)


def compute_features(txn: dict, history: list[dict]) -> dict[str, float]:
    ts = _ts(txn["timestamp"])
    amount = float(txn["amount"])
    hist = history[-MAX_HISTORY:]
    amounts = np.array([float(h["amount"]) for h in hist if h.get("status") != "failed"], dtype=float)
    mean = float(amounts.mean()) if len(amounts) else amount
    std = float(amounts.std()) if len(amounts) > 1 else 0.0
    z = (amount - mean) / std if std > 1e-6 else 0.0

    c1h = c24h = failed1h = small1h = 0
    sum24 = 0.0
    countries24 = set()
    for h in hist:
        dt = (ts - _ts(h["timestamp"])).total_seconds()
        if dt < 0:
            continue
        if dt <= 3600:
            c1h += 1
            if h.get("status") == "failed":
                failed1h += 1
            if float(h["amount"]) < 5:
                small1h += 1
        if dt <= 86400:
            c24h += 1
            sum24 += float(h["amount"])
            if h.get("country"):
                countries24.add(h["country"])
    if txn.get("country"):
        countries24.add(txn["country"])

    last_gap = (ts - _ts(hist[-1]["timestamp"])).total_seconds() if hist else 7 * 86400
    devices = {h.get("device_id") for h in hist if h.get("device_id")}
    countries = {h.get("country") for h in hist if h.get("country")}
    merchants = {h.get("merchant") for h in hist}
    has_hist = len(hist) > 0
    channel = (txn.get("channel") or "").lower()

    f = {
        "amount": amount,
        "log_amount": math.log1p(amount),
        "amount_zscore": float(np.clip(z, -10, 50)),
        "amount_to_mean_ratio": float(min(amount / mean, 100.0)) if mean > 0 else 1.0,
        "txn_count_1h": float(c1h),
        "txn_count_24h": float(c24h),
        "amount_sum_24h": sum24,
        "secs_since_last_txn_log": math.log1p(max(last_gap, 0.0)),
        "hour_of_day": float(ts.hour),
        "is_night": 1.0 if ts.hour < 5 else 0.0,
        "is_weekend": 1.0 if ts.weekday() >= 5 else 0.0,
        "is_new_device": 1.0 if has_hist and txn.get("device_id") and txn.get("device_id") not in devices else 0.0,
        "is_new_country": 1.0 if has_hist and txn.get("country") and txn.get("country") not in countries else 0.0,
        "is_new_merchant": 1.0 if has_hist and txn.get("merchant") not in merchants else 0.0,
        "distinct_countries_24h": float(len(countries24)),
        "failed_count_1h": float(failed1h),
        "small_txn_count_1h": float(small1h),
        "merchant_category_risk": MERCHANT_CATEGORY_RISK.get(txn.get("merchant_category") or "other", 0.2),
        "history_len_log": math.log1p(len(history)),
    }
    for c in CHANNELS:
        f[f"channel_{c}"] = 1.0 if channel == c else 0.0
    return f


def build_feature_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Compute features for a whole dataset chronologically, per account, without look-ahead."""
    df = df.copy()
    df["timestamp"] = pd.to_datetime(df["timestamp"]).dt.tz_localize(None) if pd.to_datetime(df["timestamp"]).dt.tz is not None else pd.to_datetime(df["timestamp"])
    df = df.sort_values("timestamp", kind="stable").reset_index(drop=True)
    cols = ["timestamp", "amount", "device_id", "country", "merchant", "status", "channel", "merchant_category"]
    for c in cols:
        if c not in df.columns:
            df[c] = None
    histories: dict[str, list[dict]] = {}
    rows = []
    for rec in df[["account_id"] + cols].to_dict("records"):
        h = histories.setdefault(rec["account_id"], [])
        rows.append(compute_features(rec, h))
        h.append(rec)
        if len(h) > MAX_HISTORY * 2:
            del h[: len(h) - MAX_HISTORY]
    feats = pd.DataFrame(rows, columns=FEATURE_NAMES)
    df["amount"] = df["amount"].astype(float)
    feats = feats.drop(columns=[c for c in feats.columns if c in df.columns])
    return pd.concat([df, feats], axis=1)
