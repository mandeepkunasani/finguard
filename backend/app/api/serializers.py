from ..models import Alert, Case, Transaction
from ..security import mask_ip


def txn_out(t: Transaction, full: bool = False) -> dict:
    d = {
        "id": t.id, "transaction_id": t.transaction_id, "customer_id": t.customer_id, "account_id": t.account_id,
        "amount": t.amount, "currency": t.currency, "timestamp": t.timestamp.isoformat(), "merchant": t.merchant,
        "merchant_category": t.merchant_category, "channel": t.channel, "country": t.country, "city": t.city,
        "status": t.status, "is_synthetic": t.is_synthetic, "source": t.source,
        "risk_score": t.risk_score, "risk_category": t.risk_category, "ml_probability": t.ml_probability,
        "rule_score": t.rule_score, "anomaly_score": t.anomaly_score, "model_version": t.model_version,
        "processing_ms": t.processing_ms, "label": t.label, "scenario": t.scenario,
    }
    if full:
        feats = dict(t.features or {})
        d.update({
            "device_id": t.device_id, "ip_address": mask_ip(t.ip_address), "latitude": t.latitude, "longitude": t.longitude,
            "payment_token": (t.payment_token[:8] + "…") if t.payment_token else None, "reasons": t.reasons or [],
            "score_components": feats.pop("_components", {}), "top_features": feats.pop("_top_features", []), "features": feats,
            "ingested_at": t.ingested_at.isoformat(),
        })
    return d


def alert_out(a: Alert) -> dict:
    t = a.transaction
    return {
        "id": a.id, "status": a.status, "risk_score": a.risk_score, "risk_category": a.risk_category, "reasons": a.reasons,
        "case_id": a.case_id, "created_at": a.created_at.isoformat(),
        "transaction": txn_out(t) if t else None,
    }


def case_out(c: Case, names: dict[int, str]) -> dict:
    return {
        "id": c.id, "title": c.title, "status": c.status, "priority": c.priority, "customer_id": c.customer_id,
        "assigned_to": c.assigned_to, "assigned_name": names.get(c.assigned_to), "created_by": c.created_by, "created_by_name": names.get(c.created_by),
        "resolution": c.resolution, "resolution_notes": c.resolution_notes, "decided_by_name": names.get(c.decided_by),
        "created_at": c.created_at.isoformat(), "updated_at": c.updated_at.isoformat() if c.updated_at else None,
        "closed_at": c.closed_at.isoformat() if c.closed_at else None,
    }
