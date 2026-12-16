import hashlib
import re
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import Alert, Attachment, AuditLog, Case, CaseNote, Transaction, User, utcnow
from ..security import INVESTIGATORS, RISK_VIEW, audit
from .serializers import alert_out, case_out

router = APIRouter(tags=["alerts & cases"])
settings = get_settings()

CASE_STATUSES = ["new", "investigating", "escalated", "resolved", "false_positive"]
TRANSITIONS = {
    "new": {"investigating", "escalated", "false_positive"},
    "investigating": {"escalated", "resolved", "false_positive"},
    "escalated": {"investigating", "resolved", "false_positive"},
    "resolved": {"investigating"},  # reopen
    "false_positive": {"investigating"},
}
ALLOWED_EXT = {".pdf", ".png", ".jpg", ".jpeg", ".txt", ".csv"}
MAGIC = {".pdf": b"%PDF", ".png": b"\x89PNG", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff"}


def _names(db: Session) -> dict[int, str]:
    return {u.id: u.full_name for u in db.scalars(select(User))}


# ---------- Alerts ----------
@router.get("/alerts")
def list_alerts(db: Session = Depends(get_db), user: User = Depends(RISK_VIEW), status: str | None = "open",
                category: str | None = None, min_score: float | None = None, q: str | None = None,
                page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=200)):
    query = select(Alert).join(Transaction, Alert.transaction_pk == Transaction.id)
    if status and status != "all":
        query = query.where(Alert.status.in_(status.split(",")))
    if category:
        query = query.where(Alert.risk_category.in_(category.split(",")))
    if min_score is not None:
        query = query.where(Alert.risk_score >= min_score)
    if q:
        like = f"%{q}%"
        query = query.where((Transaction.transaction_id.ilike(like)) | (Transaction.customer_id.ilike(like)) | (Transaction.merchant.ilike(like)))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(query.order_by(Alert.created_at.desc(), Alert.risk_score.desc()).offset((page - 1) * size).limit(size)).unique()
    return {"total": total, "items": [alert_out(a) for a in rows]}


class AlertAction(BaseModel):
    status: str = Field(pattern="^(open|acknowledged|closed)$")
    note: str | None = None


@router.patch("/alerts/{alert_id}")
def update_alert(alert_id: int, body: AlertAction, request: Request, db: Session = Depends(get_db), user: User = Depends(INVESTIGATORS)):
    a = db.get(Alert, alert_id)
    if not a:
        raise HTTPException(404, "Alert not found")
    old = a.status
    a.status = body.status
    db.commit()
    audit(db, user, "alert.update", "alert", a.id, {"from": old, "to": body.status, "note": body.note}, request)
    return alert_out(a)


# ---------- Cases ----------
class CaseCreate(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    alert_ids: list[int] = Field(min_length=1)
    priority: str = Field("medium", pattern="^(low|medium|high|critical)$")
    assigned_to: int | None = None
    note: str | None = None


class CaseUpdate(BaseModel):
    status: str | None = None
    priority: str | None = Field(default=None, pattern="^(low|medium|high|critical)$")
    assigned_to: int | None = None
    resolution: str | None = Field(default=None, pattern="^(confirmed_fraud|not_fraud|inconclusive)$")
    resolution_notes: str | None = None


class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


@router.get("/cases")
def list_cases(db: Session = Depends(get_db), user: User = Depends(RISK_VIEW), status: str | None = None, assigned_to_me: bool = False):
    q = select(Case)
    if status:
        q = q.where(Case.status.in_(status.split(",")))
    if assigned_to_me:
        q = q.where(Case.assigned_to == user.id)
    names = _names(db)
    rows = list(db.scalars(q.order_by(Case.updated_at.desc())))
    counts = dict(db.execute(select(Alert.case_id, func.count(Alert.id)).where(Alert.case_id.is_not(None)).group_by(Alert.case_id)).all())
    return [{**case_out(c, names), "alert_count": counts.get(c.id, 0)} for c in rows]


@router.post("/cases", status_code=201)
def create_case(body: CaseCreate, request: Request, db: Session = Depends(get_db), user: User = Depends(INVESTIGATORS)):
    alerts = list(db.scalars(select(Alert).where(Alert.id.in_(body.alert_ids))))
    if len(alerts) != len(set(body.alert_ids)):
        raise HTTPException(404, "One or more alerts not found")
    if any(a.case_id for a in alerts):
        raise HTTPException(409, "An alert is already attached to a case")
    if body.assigned_to and not db.get(User, body.assigned_to):
        raise HTTPException(422, "Assignee not found")
    t = alerts[0].transaction
    title = body.title or f"{'[SYNTHETIC] ' if t.is_synthetic else ''}{t.merchant} {t.amount:.2f} {t.currency} — {t.customer_id}"
    c = Case(title=title, priority=body.priority, customer_id=t.customer_id, assigned_to=body.assigned_to or user.id, created_by=user.id)
    db.add(c)
    db.flush()
    for a in alerts:
        a.case_id, a.status = c.id, "in_case"
    if body.note:
        db.add(CaseNote(case_id=c.id, author_id=user.id, body=body.note))
    db.commit()
    audit(db, user, "case.create", "case", c.id, {"alerts": body.alert_ids}, request)
    return case_out(c, _names(db))


@router.get("/cases/{case_id}")
def get_case(case_id: int, db: Session = Depends(get_db), user: User = Depends(RISK_VIEW)):
    c = db.get(Case, case_id)
    if not c:
        raise HTTPException(404, "Case not found")
    names = _names(db)
    alerts = [alert_out(a) for a in db.scalars(select(Alert).where(Alert.case_id == c.id)).unique()]
    notes = [{"id": n.id, "author": names.get(n.author_id), "body": n.body, "created_at": n.created_at.isoformat()} for n in db.scalars(select(CaseNote).where(CaseNote.case_id == c.id).order_by(CaseNote.created_at))]
    atts = [{"id": a.id, "filename": a.filename, "content_type": a.content_type, "size_bytes": a.size_bytes, "sha256": a.sha256, "uploaded_by": names.get(a.uploaded_by), "created_at": a.created_at.isoformat()} for a in db.scalars(select(Attachment).where(Attachment.case_id == c.id))]
    trail = [{"action": l.action, "user": names.get(l.user_id), "details": l.details, "created_at": l.created_at.isoformat()} for l in db.scalars(select(AuditLog).where(AuditLog.entity_type == "case", AuditLog.entity_id == str(c.id)).order_by(AuditLog.created_at))]
    return {**case_out(c, names), "alerts": alerts, "notes": notes, "attachments": atts, "audit_trail": trail, "allowed_transitions": sorted(TRANSITIONS.get(c.status, []))}


@router.patch("/cases/{case_id}")
def update_case(case_id: int, body: CaseUpdate, request: Request, db: Session = Depends(get_db), user: User = Depends(INVESTIGATORS)):
    c = db.get(Case, case_id)
    if not c:
        raise HTTPException(404, "Case not found")
    changes = body.model_dump(exclude_none=True)
    if "status" in changes and changes["status"] != c.status:
        new = changes["status"]
        if new not in CASE_STATUSES:
            raise HTTPException(422, f"status must be one of {CASE_STATUSES}")
        if new not in TRANSITIONS[c.status]:
            raise HTTPException(409, f"Cannot move case from {c.status} to {new}")
        if new in ("resolved", "false_positive"):
            # Human decision required: explicit resolution + rationale
            res = changes.get("resolution") or ("not_fraud" if new == "false_positive" else None)
            if not res or not (changes.get("resolution_notes") or c.resolution_notes):
                raise HTTPException(422, "Closing a case requires a resolution and resolution notes from the reviewing analyst")
            if new == "false_positive" and res != "not_fraud":
                raise HTTPException(422, "False positive cases must have resolution 'not_fraud'")
            c.resolution, c.decided_by, c.closed_at = res, user.id, utcnow()
            for a in db.scalars(select(Alert).where(Alert.case_id == c.id)):
                a.status = "closed"
        else:
            c.closed_at = None
            if c.status in ("resolved", "false_positive"):
                c.resolution = None
                c.decided_by = None
        c.status = new
    if "assigned_to" in changes:
        if not db.get(User, changes["assigned_to"]):
            raise HTTPException(422, "Assignee not found")
        c.assigned_to = changes["assigned_to"]
    if "priority" in changes:
        c.priority = changes["priority"]
    if "resolution_notes" in changes:
        c.resolution_notes = changes["resolution_notes"]
    db.commit()
    audit(db, user, "case.update", "case", c.id, changes, request)
    return case_out(c, _names(db))


@router.post("/cases/{case_id}/notes", status_code=201)
def add_note(case_id: int, body: NoteIn, request: Request, db: Session = Depends(get_db), user: User = Depends(INVESTIGATORS)):
    if not db.get(Case, case_id):
        raise HTTPException(404, "Case not found")
    n = CaseNote(case_id=case_id, author_id=user.id, body=body.body)
    db.add(n)
    db.commit()
    audit(db, user, "case.note", "case", case_id, {"note_id": n.id}, request)
    return {"id": n.id, "author": user.full_name, "body": n.body, "created_at": n.created_at.isoformat()}


@router.post("/cases/{case_id}/attachments", status_code=201)
async def add_attachment(case_id: int, request: Request, file: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(INVESTIGATORS)):
    if not db.get(Case, case_id):
        raise HTTPException(404, "Case not found")
    name = Path(file.filename or "file").name
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(415, f"Allowed file types: {sorted(ALLOWED_EXT)}")
    data = await file.read(settings.max_upload_mb * 1024 * 1024 + 1)
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, f"File exceeds {settings.max_upload_mb} MB")
    if ext in MAGIC and not data.startswith(MAGIC[ext]):
        raise HTTPException(415, "File content does not match its extension")
    if ext in (".txt", ".csv"):
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            raise HTTPException(415, "Text files must be UTF-8")
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", name)[:120]
    dest = settings.upload_path / f"case{case_id}_{uuid.uuid4().hex[:8]}_{safe}"
    dest.write_bytes(data)
    a = Attachment(case_id=case_id, filename=safe, content_type=file.content_type or "application/octet-stream", size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest(), storage_path=str(dest), uploaded_by=user.id)
    db.add(a)
    db.commit()
    audit(db, user, "case.attachment", "case", case_id, {"file": safe, "sha256": a.sha256}, request)
    return {"id": a.id, "filename": a.filename, "size_bytes": a.size_bytes, "sha256": a.sha256}


@router.get("/attachments/{att_id}")
def download_attachment(att_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(RISK_VIEW)):
    a = db.get(Attachment, att_id)
    if not a:
        raise HTTPException(404, "Attachment not found")
    audit(db, user, "case.attachment_download", "case", a.case_id, {"file": a.filename}, request)
    return FileResponse(a.storage_path, filename=a.filename, media_type=a.content_type)
