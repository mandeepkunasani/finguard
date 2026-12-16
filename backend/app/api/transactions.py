import io
from datetime import datetime, timedelta, timezone

import pandas as pd
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..infra import rate_limit
from ..models import Alert, DeadLetter, Transaction, User
from ..security import RISK_VIEW, require_roles, audit
from ..services import search
from ..services.generator import SCENARIOS, TransactionGenerator
from ..services.pipeline import DuplicateTransaction, dead_letter, ingest_many, process_transaction
from ..services.validation import TransactionValidationError
from .serializers import alert_out, txn_out

router = APIRouter(tags=["transactions"])
settings = get_settings()
INGESTORS = require_roles("admin", "analyst")
MAX_BATCH = 5000


def _route(db: Session, records: list[dict], source: str) -> dict:
    """Send to Kafka when enabled (the worker scores them); otherwise score inline."""
    if settings.kafka_enabled:
        from ..services.kafka_io import flush, publish

        for r in records:
            publish(r, headers={"source": source})
        flush()
        return {"queued": len(records), "mode": "kafka", "topic": settings.kafka_topic_raw}
    return {**ingest_many(db, records, source), "mode": "inline"}


@router.post("/transactions", status_code=202)
def ingest_one(raw: dict, request: Request, db: Session = Depends(get_db), user: User = Depends(INGESTORS)):
    rate_limit(f"ingest:{user.id}", settings.rate_limit_per_minute)
    if settings.kafka_enabled:
        return _route(db, [raw], "api")
    try:
        t = process_transaction(db, raw, source="api")
    except DuplicateTransaction:
        raise HTTPException(409, "Duplicate transaction_id; already processed")
    except TransactionValidationError as e:
        dead_letter(db, raw, str(e), "api")
        raise HTTPException(422, {"message": "Transaction failed validation and was dead-lettered", "errors": e.errors})
    return {"mode": "inline", "transaction": txn_out(t, full=True)}


@router.post("/transactions/batch", status_code=202)
def ingest_batch(records: list[dict], db: Session = Depends(get_db), user: User = Depends(INGESTORS)):
    rate_limit(f"ingest:{user.id}", settings.rate_limit_per_minute)
    if len(records) > MAX_BATCH:
        raise HTTPException(413, f"Max {MAX_BATCH} records per batch")
    return _route(db, records, "api")


@router.post("/transactions/upload", status_code=202)
async def upload_csv(request: Request, file: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(INGESTORS)):
    if not (file.filename or "").lower().endswith(".csv"):
        raise HTTPException(415, "Only .csv files are accepted")
    data = await file.read(settings.max_upload_mb * 1024 * 1024 + 1)
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, f"File exceeds {settings.max_upload_mb} MB")
    try:
        df = pd.read_csv(io.BytesIO(data), dtype=str, keep_default_na=False)
    except Exception:
        raise HTTPException(422, "Could not parse CSV")
    if len(df) > 50000:
        raise HTTPException(413, "Max 50,000 rows per upload")
    records = []
    for r in df.to_dict("records"):
        rec = {k: (None if v == "" else v) for k, v in r.items()}
        for num in ("amount", "latitude", "longitude"):
            if rec.get(num) is not None:
                try:
                    rec[num] = float(rec[num])
                except ValueError:
                    pass
        for b in ("is_synthetic", "label"):
            if rec.get(b) is not None:
                rec[b] = str(rec[b]).lower() in ("true", "1", "yes")
        records.append(rec)
    result = _route(db, records, "csv")
    audit(db, user, "transactions.upload", "file", file.filename, {"rows": len(records), **{k: v for k, v in result.items() if k != "errors"}}, request)
    return {"filename": file.filename, "rows": len(records), **result}


class GenerateIn(BaseModel):
    count: int = Field(200, ge=1, le=5000)
    fraud_ratio: float = Field(0.05, ge=0, le=0.5)
    scenarios: list[str] | None = None
    hours: int = Field(2, ge=1, le=72)


@router.post("/transactions/generate", status_code=202)
def generate(body: GenerateIn, request: Request, db: Session = Depends(get_db), user: User = Depends(INGESTORS)):
    bad = [s for s in (body.scenarios or []) if s not in SCENARIOS]
    if bad:
        raise HTTPException(422, f"Unknown scenarios {bad}; choose from {SCENARIOS}")
    gen = TransactionGenerator(n_customers=300, fraud_ratio=body.fraud_ratio, seed=42, scenarios=body.scenarios)
    gen.rng.seed()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    recs = gen.batch(body.count, now - timedelta(hours=body.hours), now)
    result = _route(db, recs, "simulator")
    audit(db, user, "transactions.generate", None, None, {"count": len(recs), "fraud_ratio": body.fraud_ratio}, request)
    return {"generated": len(recs), "synthetic": True, **result}


@router.get("/transactions")
def list_transactions(db: Session = Depends(get_db), user: User = Depends(RISK_VIEW),
                      risk_category: str | None = None, min_score: float | None = None, customer_id: str | None = None,
                      channel: str | None = None, source: str | None = None, page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=200)):
    q = select(Transaction)
    if risk_category:
        q = q.where(Transaction.risk_category.in_(risk_category.split(",")))
    if min_score is not None:
        q = q.where(Transaction.risk_score >= min_score)
    if customer_id:
        q = q.where(Transaction.customer_id == customer_id)
    if channel:
        q = q.where(Transaction.channel == channel)
    if source:
        q = q.where(Transaction.source == source)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(Transaction.timestamp.desc()).offset((page - 1) * size).limit(size))
    return {"total": total, "page": page, "size": size, "items": [txn_out(t) for t in rows]}


@router.get("/transactions/{txn_id}")
def get_transaction(txn_id: str, db: Session = Depends(get_db), user: User = Depends(RISK_VIEW)):
    t = db.scalar(select(Transaction).where(Transaction.transaction_id == txn_id)) or (db.get(Transaction, int(txn_id)) if txn_id.isdigit() else None)
    if not t:
        raise HTTPException(404, "Transaction not found")
    alerts = [alert_out(a) for a in db.scalars(select(Alert).where(Alert.transaction_pk == t.id))]
    return {**txn_out(t, full=True), "alerts": alerts}


@router.get("/transactions/{txn_id}/related")
def related(txn_id: str, db: Session = Depends(get_db), user: User = Depends(RISK_VIEW), limit: int = 50):
    t = db.scalar(select(Transaction).where(Transaction.transaction_id == txn_id))
    if not t:
        raise HTTPException(404, "Transaction not found")
    acct = db.scalars(select(Transaction).where(Transaction.account_id == t.account_id, Transaction.id != t.id).order_by(Transaction.timestamp.desc()).limit(limit))
    same_device = []
    if t.device_id:
        same_device = db.scalars(select(Transaction).where(Transaction.device_id == t.device_id, Transaction.account_id != t.account_id).limit(20))
    return {"account_history": [txn_out(x) for x in acct], "shared_device": [txn_out(x) for x in same_device]}


@router.get("/search")
def do_search(q: str = Query(min_length=2, max_length=100), db: Session = Depends(get_db), user: User = Depends(RISK_VIEW)):
    ids, engine = search.search_transactions(db, q)
    rows = {t.id: t for t in db.scalars(select(Transaction).where(Transaction.id.in_(ids)))} if ids else {}
    return {"engine": engine, "items": [txn_out(rows[i]) for i in ids if i in rows]}


@router.get("/dead-letters")
def list_dlq(db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "analyst", "risk_manager")), include_replayed: bool = False, limit: int = 100):
    q = select(DeadLetter)
    if not include_replayed:
        q = q.where(DeadLetter.replayed.is_(False))
    rows = db.scalars(q.order_by(DeadLetter.created_at.desc()).limit(limit))
    total = db.scalar(select(func.count(DeadLetter.id)).where(DeadLetter.replayed.is_(False)))
    return {"pending": total, "items": [{"id": d.id, "payload": d.payload, "error": d.error, "source": d.source, "attempts": d.attempts, "replayed": d.replayed, "created_at": d.created_at.isoformat()} for d in rows]}


class ReplayIn(BaseModel):
    dead_letter_ids: list[int] | None = None
    patch: dict | None = None  # optional field fixes applied before replay (e.g. {"currency": "USD"})
    since_minutes: int | None = Field(default=None, ge=1, le=10080)


@router.post("/replay")
def replay(body: ReplayIn, request: Request, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    """Replay dead-lettered events (optionally patched), or re-send recent transactions through Kafka for testing."""
    if body.dead_letter_ids:
        out = {"processed": 0, "failed": 0, "duplicates": 0}
        for dl in db.scalars(select(DeadLetter).where(DeadLetter.id.in_(body.dead_letter_ids))):
            raw = {**dl.payload, **(body.patch or {})}
            try:
                if settings.kafka_enabled:
                    from ..services.kafka_io import publish
                    publish(raw, headers={"replay_of": dl.id})
                else:
                    process_transaction(db, raw, source="replay")
                dl.replayed = True
                out["processed"] += 1
            except DuplicateTransaction:
                dl.replayed = True
                out["duplicates"] += 1
            except TransactionValidationError as e:
                dl.error = f"replay failed: {e}"
                dl.attempts += 1
                out["failed"] += 1
            db.commit()
        audit(db, user, "dlq.replay", None, None, {"ids": body.dead_letter_ids, **out}, request)
        return out
    if body.since_minutes:
        if not settings.kafka_enabled:
            raise HTTPException(400, "Event replay of processed transactions requires Kafka (duplicates are rejected inline)")
        from ..services.kafka_io import flush, publish
        since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=body.since_minutes)
        n = 0
        for t in db.scalars(select(Transaction).where(Transaction.ingested_at >= since)):
            publish({k: v for k, v in txn_out(t).items() if k in ("transaction_id", "customer_id", "account_id", "amount", "currency", "timestamp", "merchant", "merchant_category", "channel", "country", "city", "status", "is_synthetic", "label", "scenario")}, headers={"replay": "true"})
            n += 1
        flush()
        audit(db, user, "kafka.replay", None, None, {"since_minutes": body.since_minutes, "events": n}, request)
        return {"replayed_events": n, "note": "Replayed events are deduplicated by transaction_id, demonstrating idempotent processing"}
    raise HTTPException(422, "Provide dead_letter_ids or since_minutes")
