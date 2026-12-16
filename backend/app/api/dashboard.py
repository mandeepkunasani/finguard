from collections import Counter, defaultdict
from datetime import timedelta

import numpy as np
from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Alert, Case, DeadLetter, Transaction, User, utcnow
from ..security import RISK_VIEW

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/overview")
def overview(hours: int = Query(48, ge=1, le=720), db: Session = Depends(get_db), user: User = Depends(RISK_VIEW)):
    since = utcnow() - timedelta(hours=hours)
    rows = db.execute(select(Transaction.timestamp, Transaction.amount, Transaction.risk_score, Transaction.risk_category, Transaction.channel,
                             Transaction.merchant_category, Transaction.processing_ms, Transaction.label, Transaction.is_synthetic, Transaction.id, Transaction.source)
                      .where(Transaction.timestamp >= since)).all()
    alerted = set(db.scalars(select(Alert.transaction_pk).where(Alert.created_at >= since - timedelta(hours=1))))
    n = len(rows)
    lat = np.array([r.processing_ms for r in rows if r.processing_ms is not None]) if rows else np.array([])
    by_hour: dict[str, dict] = defaultdict(lambda: {"transactions": 0, "alerts": 0, "volume": 0.0})
    cats = Counter()
    chan: dict[str, dict] = defaultdict(lambda: {"count": 0, "alerts": 0, "volume": 0.0})
    merch: dict[str, dict] = defaultdict(lambda: {"count": 0, "alerts": 0, "avg_risk": 0.0})
    hist = [0] * 10
    tp = fn = fp = tn = 0
    for r in rows:
        h = r.timestamp.replace(minute=0, second=0, microsecond=0).isoformat()
        is_alert = r.id in alerted
        by_hour[h]["transactions"] += 1
        by_hour[h]["volume"] += r.amount
        by_hour[h]["alerts"] += int(is_alert)
        cats[r.risk_category or "unscored"] += 1
        chan[r.channel]["count"] += 1
        chan[r.channel]["alerts"] += int(is_alert)
        chan[r.channel]["volume"] += r.amount
        m = merch[r.merchant_category]
        m["count"] += 1
        m["alerts"] += int(is_alert)
        m["avg_risk"] += r.risk_score or 0
        if r.risk_score is not None:
            hist[min(int(r.risk_score * 10), 9)] += 1
        if r.label is not None:
            if r.label and is_alert:
                tp += 1
            elif r.label:
                fn += 1
            elif is_alert:
                fp += 1
            else:
                tn += 1
    for m in merch.values():
        m["avg_risk"] = round(m["avg_risk"] / max(m["count"], 1), 4)
    labelled = tp + fn + fp + tn
    synthetic_share = sum(1 for r in rows if r.is_synthetic) / n if n else 0

    cases = list(db.scalars(select(Case)))
    closed = [c for c in cases if c.closed_at]
    res_hours = [(c.closed_at - c.created_at).total_seconds() / 3600 for c in closed]
    # Case outcomes = human-confirmed labels (the real-world signal)
    confirmed = sum(1 for c in closed if c.resolution == "confirmed_fraud")
    fps = sum(1 for c in closed if c.status == "false_positive")

    return {
        "window_hours": hours,
        "data_provenance": {"synthetic_share": round(synthetic_share, 4), "note": "Seeded and simulator data is synthetic. Labels come from the generator's ground truth, not real fraud outcomes."},
        "kpis": {
            "transactions": n,
            "volume": round(sum(r.amount for r in rows), 2),
            "alerts": db.scalar(select(func.count(Alert.id)).where(Alert.created_at >= since)) or 0,
            "open_alerts": db.scalar(select(func.count(Alert.id)).where(Alert.status == "open")) or 0,
            "high_risk": cats["high"] + cats["critical"],
            "latency_p50_ms": round(float(np.percentile(lat, 50)), 2) if len(lat) else None,
            "latency_p95_ms": round(float(np.percentile(lat, 95)), 2) if len(lat) else None,
            "dead_letters": db.scalar(select(func.count(DeadLetter.id)).where(DeadLetter.replayed.is_(False))) or 0,
        },
        "detection": {
            "source": "synthetic ground-truth labels" if labelled else "no labels in window",
            "labelled_transactions": labelled,
            "detection_rate": round(tp / (tp + fn), 4) if tp + fn else None,
            "false_positive_rate": round(fp / (fp + tn), 4) if fp + tn else None,
            "alert_precision": round(tp / (tp + fp), 4) if tp + fp else None,
            "confusion": {"tp": tp, "fn": fn, "fp": fp, "tn": tn},
        },
        "risk_distribution": [{"bucket": f"{i / 10:.1f}–{(i + 1) / 10:.1f}", "count": c} for i, c in enumerate(hist)],
        "risk_categories": [{"category": k, "count": cats.get(k, 0)} for k in ("low", "medium", "high", "critical")],
        "trend": [{"hour": k, **v, "volume": round(v["volume"], 2)} for k, v in sorted(by_hour.items())],
        "channels": [{"channel": k, **v, "volume": round(v["volume"], 2), "alert_rate": round(v["alerts"] / max(v["count"], 1), 4)} for k, v in sorted(chan.items())],
        "merchant_categories": sorted([{"category": k, **v, "alert_rate": round(v["alerts"] / max(v["count"], 1), 4)} for k, v in merch.items()], key=lambda d: -d["alert_rate"]),
        "cases": {
            "total": len(cases),
            "by_status": dict(Counter(c.status for c in cases)),
            "closed": len(closed),
            "confirmed_fraud": confirmed,
            "false_positive": fps,
            "analyst_precision": round(confirmed / (confirmed + fps), 4) if confirmed + fps else None,
            "avg_resolution_hours": round(float(np.mean(res_hours)), 2) if res_hours else None,
        },
    }
