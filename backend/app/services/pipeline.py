"""The scoring pipeline: validate -> dedupe -> features -> rules + ML + anomaly -> score -> persist -> alert -> index -> notify."""
import logging
import time
from datetime import datetime

import pandas as pd
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..events import publish_alert
from ..models import Alert, DeadLetter, Rule, ScoringConfig, Transaction
from ..metrics import ALERTS_CREATED, PROCESS_LATENCY, TXN_PROCESSED, TXN_REJECTED
from . import search
from .features import FEATURE_NAMES, MAX_HISTORY, compute_features
from .ml.registry import production_models
from .rules_engine import evaluate_rules
from .scoring import CATEGORY_ORDER, combine, explain_features
from .validation import TransactionValidationError, validate_transaction

log = logging.getLogger("finguard.pipeline")


class DuplicateTransaction(Exception):
    pass


def get_scoring_config(db: Session) -> ScoringConfig:
    cfg = db.scalar(select(ScoringConfig).limit(1))
    if not cfg:
        cfg = ScoringConfig()
        db.add(cfg)
        db.commit()
    return cfg


def _history(db: Session, account_id: str, before: datetime) -> list[dict]:
    rows = db.execute(
        select(Transaction.timestamp, Transaction.amount, Transaction.device_id, Transaction.country, Transaction.merchant, Transaction.status)
        .where(Transaction.account_id == account_id, Transaction.timestamp < before)
        .order_by(Transaction.timestamp.desc()).limit(MAX_HISTORY)
    ).all()
    return [dict(timestamp=r[0], amount=r[1], device_id=r[2], country=r[3], merchant=r[4], status=r[5]) for r in reversed(rows)]


def process_transaction(db: Session, raw: dict, source: str = "api", notify: bool = True, from_worker: bool = False) -> Transaction:
    """Score and persist one transaction. Raises TransactionValidationError or DuplicateTransaction."""
    t0 = time.perf_counter()
    try:
        tin = validate_transaction(raw)
    except TransactionValidationError:
        TXN_REJECTED.labels(reason="validation").inc()
        raise
    if db.scalar(select(Transaction.id).where(Transaction.transaction_id == tin.transaction_id)):
        TXN_REJECTED.labels(reason="duplicate").inc()
        raise DuplicateTransaction(tin.transaction_id)

    data = tin.model_dump()
    hist = _history(db, tin.account_id, tin.timestamp)
    feats = compute_features(data, hist)
    rules = list(db.scalars(select(Rule).where(Rule.enabled.is_(True))))
    rule_score, hits = evaluate_rules(data, feats, rules)

    clf, an = production_models(db)
    X = pd.DataFrame([[feats[f] for f in FEATURE_NAMES]], columns=FEATURE_NAMES)
    ml_prob = float(clf[1].predict_proba(X)[0, 1]) if clf else None
    anomaly = float(an[1].score(X)[0]) if an else None
    contribs = explain_features(feats, clf[0].reference) if clf else []
    cfg = get_scoring_config(db)
    ra = combine(cfg, ml_prob, rule_score, anomaly, hits, contribs)

    txn = Transaction(**data, source=source, features=feats, ml_probability=ml_prob, rule_score=rule_score, anomaly_score=anomaly,
                      risk_score=ra.risk_score, risk_category=ra.risk_category,
                      reasons=ra.reasons,
                      model_version=clf[0].name if clf else "rules-only")
    txn.features = {**feats, "_components": ra.components, "_top_features": contribs}
    db.add(txn)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise DuplicateTransaction(tin.transaction_id)

    alert = None
    if CATEGORY_ORDER.index(ra.risk_category) >= CATEGORY_ORDER.index(cfg.alert_min_category):
        alert = Alert(transaction_pk=txn.id, risk_score=ra.risk_score, risk_category=ra.risk_category, reasons=ra.reasons)
        db.add(alert)
    txn.processing_ms = round((time.perf_counter() - t0) * 1000, 2)
    db.commit()

    TXN_PROCESSED.labels(source=source, category=ra.risk_category).inc()
    PROCESS_LATENCY.observe(txn.processing_ms / 1000)
    search.index_transaction(txn)
    if alert:
        ALERTS_CREATED.labels(category=ra.risk_category).inc()
        if notify:
            publish_alert(alert_event(alert, txn), from_worker=from_worker)
    return txn


def alert_event(alert: Alert, txn: Transaction) -> dict:
    return {
        "type": "alert", "id": alert.id, "risk_score": alert.risk_score, "risk_category": alert.risk_category,
        "transaction_id": txn.transaction_id, "customer_id": txn.customer_id, "amount": txn.amount, "currency": txn.currency,
        "merchant": txn.merchant, "is_synthetic": txn.is_synthetic, "reasons": [r["title"] for r in alert.reasons][:4],
        "created_at": alert.created_at.isoformat() if alert.created_at else None,
    }


def dead_letter(db: Session, raw: dict, error: str, source: str, attempts: int = 1) -> DeadLetter:
    dl = DeadLetter(payload=raw, error=error[:2000], source=source, attempts=attempts)
    db.add(dl)
    db.commit()
    return dl


def ingest_many(db: Session, records: list[dict], source: str) -> dict:
    """Process records in timestamp order; invalid ones go to the dead-letter table."""
    ok = dup = bad = 0
    errors = []
    for raw in sorted(records, key=lambda r: str(r.get("timestamp", ""))):
        try:
            process_transaction(db, raw, source=source)
            ok += 1
        except DuplicateTransaction:
            dup += 1
        except TransactionValidationError as e:
            bad += 1
            dead_letter(db, raw, str(e), source)
            if len(errors) < 20:
                errors.append({"transaction_id": raw.get("transaction_id"), "errors": e.errors})
        except Exception as e:  # unexpected: keep the batch going, record it
            db.rollback()
            bad += 1
            dead_letter(db, raw, f"processing error: {e}", source)
            log.exception("processing failed")
    return {"processed": ok, "duplicates": dup, "rejected": bad, "errors": errors}
