"""Transparent risk scoring: weighted blend of calibrated ML probability, rule score and anomaly score."""
from dataclasses import dataclass, field

CATEGORY_ORDER = ["low", "medium", "high", "critical"]


@dataclass
class RiskAssessment:
    risk_score: float
    risk_category: str
    ml_probability: float | None
    rule_score: float
    anomaly_score: float | None
    reasons: list[dict] = field(default_factory=list)
    components: dict = field(default_factory=dict)


def categorize(score: float, cfg) -> str:
    if score >= cfg.critical_threshold:
        return "critical"
    if score >= cfg.high_threshold:
        return "high"
    if score >= cfg.medium_threshold:
        return "medium"
    return "low"


def combine(cfg, ml_prob: float | None, rule_score: float, anomaly: float | None, rule_hits, top_contribs: list[dict] | None = None) -> RiskAssessment:
    parts = {"rules": (cfg.w_rules, rule_score)}
    if ml_prob is not None:
        parts["ml"] = (cfg.w_ml, ml_prob)
    if anomaly is not None:
        parts["anomaly"] = (cfg.w_anomaly, anomaly)
    total_w = sum(w for w, _ in parts.values()) or 1.0
    score = sum(w * v for w, v in parts.values()) / total_w
    # A strong rule hit should not be diluted below its own level by quiet models.
    score = max(score, rule_score * 0.9)
    score = round(min(1.0, score), 4)
    cat = categorize(score, cfg)
    reasons = [{"source": "rule", "code": h.code, "title": h.name, "detail": h.reason, "weight": h.weight} for h in rule_hits]
    if ml_prob is not None and ml_prob >= 0.3:
        detail = f"Calibrated model estimates a {ml_prob:.0%} likelihood of fraud-like behaviour"
        if top_contribs:
            detail += " — driven by " + ", ".join(c["label"] for c in top_contribs[:3])
        reasons.append({"source": "model", "code": "ML", "title": "Model risk signal", "detail": detail, "weight": cfg.w_ml})
    if anomaly is not None and anomaly >= 0.6:
        reasons.append({"source": "anomaly", "code": "ANOM", "title": "Behavioural anomaly", "detail": f"Isolation Forest anomaly score {anomaly:.2f} (1.0 = most unusual vs. normal history)", "weight": cfg.w_anomaly})
    comps = {k: {"weight": round(w / total_w, 3), "value": round(v, 4)} for k, (w, v) in parts.items()}
    if ml_prob is None:
        comps["note"] = "No production classifier; score uses rules and anomaly only"
    return RiskAssessment(score, cat, ml_prob, rule_score, anomaly, reasons, comps)


FEATURE_LABELS = {
    "amount_zscore": "amount vs. account history", "amount_to_mean_ratio": "amount vs. account mean", "txn_count_1h": "1h velocity",
    "txn_count_24h": "24h frequency", "is_new_device": "new device", "is_new_country": "new country", "is_night": "night-time",
    "failed_count_1h": "recent failed attempts", "small_txn_count_1h": "recent tiny transactions", "merchant_category_risk": "merchant category",
    "log_amount": "transaction size", "amount": "transaction size", "distinct_countries_24h": "countries in 24h", "secs_since_last_txn_log": "time since last transaction",
    "is_new_merchant": "new merchant", "hour_of_day": "time of day", "amount_sum_24h": "24h spend",
}


def explain_features(features: dict, reference: dict, k: int = 4) -> list[dict]:
    """Model-agnostic explanation: which features sit furthest above their training mean (in std units)."""
    out = []
    for f, ref in (reference or {}).items():
        if f not in features or f.startswith("channel_"):
            continue
        edges = ref.get("edges") or [0, 1]
        spread = max((edges[-1] - edges[0]) / 4, 1e-6)
        z = (features[f] - ref.get("mean", 0)) / spread
        if z > 0.5:
            out.append({"feature": f, "label": FEATURE_LABELS.get(f, f), "value": round(features[f], 3), "deviation": round(z, 2)})
    return sorted(out, key=lambda d: -d["deviation"])[:k]
