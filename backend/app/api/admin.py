import asyncio
import json
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import SessionLocal, get_db
from ..events import broadcaster
from ..infra import get_redis
from ..metrics import SSE_CLIENTS
from ..models import Alert, AuditLog, Case, SystemSetting, Transaction, User, utcnow
from ..security import ADMIN, AUDIT_VIEW, INVESTIGATORS, RISK_VIEW, audit, decrypt_secret, encrypt_secret, user_from_token
from ..services import search
from ..services.kafka_io import worker_health
from ..services.simulator import simulator

router = APIRouter(tags=["admin & system"])
settings = get_settings()


@router.get("/audit-logs")
def audit_logs(db: Session = Depends(get_db), user: User = Depends(AUDIT_VIEW), action: str | None = None, limit: int = Query(200, le=1000)):
    names = {u.id: u.email for u in db.scalars(select(User))}
    q = select(AuditLog)
    if action:
        q = q.where(AuditLog.action.like(f"{action}%"))
    return [{"id": l.id, "user": names.get(l.user_id), "action": l.action, "entity_type": l.entity_type, "entity_id": l.entity_id, "details": l.details, "ip": l.ip_address, "created_at": l.created_at.isoformat()}
            for l in db.scalars(q.order_by(AuditLog.id.desc()).limit(limit))]


# ---- encrypted settings (e.g. webhook URL/secret for alert forwarding) ----
class SettingIn(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9_.]{3,64}$")
    value: str = Field(max_length=4000)
    secret: bool = False


@router.get("/settings")
def list_settings(db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    return [{"key": s.key, "value": "••••••••" if s.encrypted else s.value, "encrypted": s.encrypted, "updated_at": s.updated_at.isoformat()} for s in db.scalars(select(SystemSetting))]


@router.put("/settings")
def put_setting(body: SettingIn, request: Request, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    s = db.get(SystemSetting, body.key) or SystemSetting(key=body.key)
    s.value = encrypt_secret(body.value) if body.secret else body.value
    s.encrypted = body.secret
    db.merge(s)
    db.commit()
    audit(db, user, "settings.update", "setting", body.key, {"encrypted": body.secret}, request)
    return {"key": body.key, "encrypted": body.secret}


def read_setting(db: Session, key: str, default: str | None = None) -> str | None:
    s = db.get(SystemSetting, key)
    if not s:
        return default
    return decrypt_secret(s.value) if s.encrypted else s.value


class RetentionIn(BaseModel):
    days: int = Field(ge=1, le=3650)
    dry_run: bool = True


@router.post("/retention/purge")
def purge(body: RetentionIn, request: Request, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    """Delete transactions older than N days, except those linked to any case (kept for investigation records)."""
    cutoff = utcnow() - timedelta(days=body.days)
    protected = select(Alert.transaction_pk).where(Alert.case_id.is_not(None))
    q = select(func.count(Transaction.id)).where(Transaction.timestamp < cutoff, Transaction.id.not_in(protected))
    n = db.scalar(q) or 0
    if not body.dry_run and n:
        old_ids = select(Transaction.id).where(Transaction.timestamp < cutoff, Transaction.id.not_in(protected))
        db.execute(delete(Alert).where(Alert.transaction_pk.in_(old_ids)))
        db.execute(delete(Transaction).where(Transaction.timestamp < cutoff, Transaction.id.not_in(protected)))
        db.commit()
    audit(db, user, "retention.purge", None, None, {"days": body.days, "dry_run": body.dry_run, "affected": n}, request)
    return {"cutoff": cutoff.isoformat(), "affected": n, "dry_run": body.dry_run}


# ---- simulator ----
class SimIn(BaseModel):
    rate_per_sec: float = Field(2.0, ge=0.1, le=50)
    fraud_ratio: float = Field(0.05, ge=0, le=0.5)


@router.get("/simulator")
def sim_status(user: User = Depends(RISK_VIEW)):
    return simulator.status()


@router.post("/simulator/start")
async def sim_start(body: SimIn, request: Request, user: User = Depends(INVESTIGATORS)):
    simulator.start(body.rate_per_sec, body.fraud_ratio)
    db = SessionLocal()
    try:
        audit(db, user, "simulator.start", None, None, body.model_dump(), request)
    finally:
        db.close()
    return simulator.status()


@router.post("/simulator/stop")
async def sim_stop(request: Request, user: User = Depends(INVESTIGATORS)):
    simulator.stop()
    return simulator.status()


# ---- health ----
@router.get("/system/health")
def system_health(db: Session = Depends(get_db), user: User = Depends(RISK_VIEW)):
    out = {}
    try:
        db.execute(text("SELECT 1"))
        out["database"] = {"status": "healthy", "engine": db.bind.dialect.name}
    except Exception as e:
        out["database"] = {"status": "down", "error": str(e)[:200]}
    r = get_redis()
    out["redis"] = {"status": "healthy" if r is not None else ("not_configured" if not settings.redis_url else "down")}
    out["opensearch"] = {"status": "healthy" if search.client() is not None else ("not_configured" if not settings.opensearch_url else "down"), "search_engine": "opensearch" if search.client() is not None else "sql"}
    out["kafka_worker"] = worker_health()
    out["mlflow"] = {"status": "configured" if settings.mlflow_tracking_uri else "not_configured", "uri": settings.mlflow_tracking_uri or None}
    out["live_clients"] = broadcaster.subscriber_count
    out["simulator"] = simulator.status()
    return out


# ---- live alerts (SSE). EventSource cannot set headers, so the access token is passed as a query param. ----
@router.get("/stream/alerts")
async def stream_alerts(request: Request, token: str):
    db = SessionLocal()
    try:
        user_from_token(db, token)
    finally:
        db.close()
    q = broadcaster.subscribe()
    SSE_CLIENTS.inc()

    async def gen():
        try:
            yield "event: hello\ndata: {\"ok\": true}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                    yield f"event: alert\ndata: {json.dumps(ev, default=str)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            broadcaster.unsubscribe(q)
            SSE_CLIENTS.dec()

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
