import io
import threading
from datetime import datetime
from pathlib import Path

import pandas as pd
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import SessionLocal, get_db
from ..models import ModelVersion, TrainingDataset, TrainingJob, User, utcnow
from ..security import MODEL_ADMIN, RISK_VIEW, audit
from ..services.ml import registry
from ..services.ml.training import CLASSIFIERS, train_models, validate_dataset
from ..services.seed import create_synthetic_dataset

router = APIRouter(prefix="/ml", tags=["ml"])
settings = get_settings()
ALGOS = list(CLASSIFIERS) + ["isolation_forest"]


def mv_out(m: ModelVersion) -> dict:
    return {"id": m.id, "name": m.name, "kind": m.kind, "algorithm": m.algorithm, "version": m.version, "stage": m.stage, "metrics": m.metrics,
            "params": m.params, "mlflow_run_id": m.mlflow_run_id, "dataset_id": m.dataset_id, "trained_at": m.trained_at.isoformat(),
            "promoted_at": m.promoted_at.isoformat() if m.promoted_at else None}


def ds_out(d: TrainingDataset) -> dict:
    return {"id": d.id, "name": d.name, "source": d.source, "is_synthetic": d.is_synthetic, "rows": d.rows, "fraud_rows": d.fraud_rows, "validation": d.validation, "created_at": d.created_at.isoformat()}


@router.get("/models")
def list_models(db: Session = Depends(get_db), user: User = Depends(RISK_VIEW)):
    return [mv_out(m) for m in db.scalars(select(ModelVersion).order_by(ModelVersion.trained_at.desc(), ModelVersion.id.desc()))]


@router.get("/models/{mid}")
def get_model(mid: int, db: Session = Depends(get_db), user: User = Depends(RISK_VIEW)):
    m = db.get(ModelVersion, mid)
    if not m:
        raise HTTPException(404, "Model not found")
    return mv_out(m)


@router.post("/models/{mid}/promote")
def promote(mid: int, request: Request, db: Session = Depends(get_db), user: User = Depends(MODEL_ADMIN)):
    m = db.get(ModelVersion, mid)
    if not m:
        raise HTTPException(404, "Model not found")
    registry.promote(db, m)
    audit(db, user, "model.promote", "model", m.name, {"kind": m.kind}, request)
    return mv_out(m)


@router.post("/models/rollback")
def rollback(kind: str, request: Request, db: Session = Depends(get_db), user: User = Depends(MODEL_ADMIN)):
    if kind not in ("classifier", "anomaly"):
        raise HTTPException(422, "kind must be classifier or anomaly")
    m = registry.rollback(db, kind)
    if not m:
        raise HTTPException(409, "No previously promoted model to roll back to")
    audit(db, user, "model.rollback", "model", m.name, {"kind": kind}, request)
    return mv_out(m)


@router.get("/compare")
def compare(ids: str, db: Session = Depends(get_db), user: User = Depends(RISK_VIEW)):
    out = []
    for i in ids.split(","):
        m = db.get(ModelVersion, int(i))
        if m:
            mt = m.metrics
            out.append({"id": m.id, "name": m.name, "stage": m.stage, **{k: mt.get(k) for k in ("precision", "recall", "f1", "pr_auc", "roc_auc", "brier", "threshold")},
                        "confusion_matrix": mt.get("confusion_matrix"), "business_impact": mt.get("business_impact")})
    return out


@router.get("/datasets")
def list_datasets(db: Session = Depends(get_db), user: User = Depends(RISK_VIEW)):
    return [ds_out(d) for d in db.scalars(select(TrainingDataset).order_by(TrainingDataset.created_at.desc()))]


@router.post("/datasets/upload", status_code=201)
async def upload_dataset(request: Request, file: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(MODEL_ADMIN)):
    if not (file.filename or "").lower().endswith(".csv"):
        raise HTTPException(415, "Upload a .csv file")
    data = await file.read(50 * 1024 * 1024 + 1)
    if len(data) > 50 * 1024 * 1024:
        raise HTTPException(413, "Dataset exceeds 50 MB")
    try:
        df = pd.read_csv(io.BytesIO(data))
    except Exception:
        raise HTTPException(422, "Could not parse CSV")
    rep = validate_dataset(df)
    if not rep.get("valid"):
        raise HTTPException(422, {"message": "Dataset failed validation", "report": rep})
    path = Path(settings.model_dir).parent / "datasets"
    path.mkdir(parents=True, exist_ok=True)
    dest = path / f"upload_{datetime.now().strftime('%Y%m%d%H%M%S')}.csv"
    dest.write_bytes(data)
    synthetic = bool(df.get("is_synthetic", pd.Series([False])).astype(str).str.lower().isin(["true", "1"]).all())
    ds = TrainingDataset(name=Path(file.filename).name, source="upload", is_synthetic=synthetic, rows=len(df), fraud_rows=rep.get("fraud_rows", 0), path=str(dest), validation=rep, uploaded_by=user.id)
    db.add(ds)
    db.commit()
    audit(db, user, "dataset.upload", "dataset", ds.id, {"rows": len(df)}, request)
    return ds_out(ds)


class SynthIn(BaseModel):
    rows: int = Field(20000, ge=2000, le=100000)
    fraud_ratio: float = Field(0.02, ge=0.005, le=0.2)


@router.post("/datasets/synthetic", status_code=201)
def synth_dataset(body: SynthIn, request: Request, db: Session = Depends(get_db), user: User = Depends(MODEL_ADMIN)):
    ds = create_synthetic_dataset(db, body.rows, body.fraud_ratio, user.id, seed=int(datetime.now().timestamp()) % 10000)
    audit(db, user, "dataset.synthetic", "dataset", ds.id, body.model_dump(), request)
    return ds_out(ds)


class TrainIn(BaseModel):
    dataset_id: int
    algorithms: list[str] = Field(default_factory=lambda: list(ALGOS))
    review_cost: float = Field(15.0, ge=0)


def _run_job(job_id: int, review_cost: float):
    db = SessionLocal()
    try:
        job = db.get(TrainingJob, job_id)
        job.status = "running"
        db.commit()
        ds = db.get(TrainingDataset, job.dataset_id)
        arts = train_models(pd.read_csv(ds.path), job.algorithms, review_cost)
        created = registry.register(db, arts, ds.id, job.started_by)
        job.status, job.finished_at = "completed", utcnow()
        job.result = {"models": [{"id": m.id, "name": m.name, "pr_auc": m.metrics.get("pr_auc")} for m in created]}
        db.commit()
    except Exception as e:
        db.rollback()
        job = db.get(TrainingJob, job_id)
        job.status, job.error, job.finished_at = "failed", str(e)[:2000], utcnow()
        db.commit()
    finally:
        db.close()


@router.post("/train", status_code=202)
def train(body: TrainIn, request: Request, db: Session = Depends(get_db), user: User = Depends(MODEL_ADMIN)):
    if not db.get(TrainingDataset, body.dataset_id):
        raise HTTPException(404, "Dataset not found")
    bad = [a for a in body.algorithms if a not in ALGOS]
    if bad or not body.algorithms:
        raise HTTPException(422, f"algorithms must be a non-empty subset of {ALGOS}")
    if db.scalar(select(TrainingJob).where(TrainingJob.status.in_(["queued", "running"]))):
        raise HTTPException(409, "A training job is already running")
    job = TrainingJob(dataset_id=body.dataset_id, algorithms=body.algorithms, started_by=user.id)
    db.add(job)
    db.commit()
    audit(db, user, "model.train", "training_job", job.id, body.model_dump(), request)
    threading.Thread(target=_run_job, args=(job.id, body.review_cost), daemon=True).start()
    return {"job_id": job.id, "status": job.status}


@router.get("/jobs")
def jobs(db: Session = Depends(get_db), user: User = Depends(RISK_VIEW)):
    return [{"id": j.id, "dataset_id": j.dataset_id, "status": j.status, "algorithms": j.algorithms, "result": j.result, "error": j.error,
             "created_at": j.created_at.isoformat(), "finished_at": j.finished_at.isoformat() if j.finished_at else None}
            for j in db.scalars(select(TrainingJob).order_by(TrainingJob.id.desc()).limit(20))]


@router.get("/monitoring")
def monitoring(hours: int = 24, db: Session = Depends(get_db), user: User = Depends(RISK_VIEW)):
    return registry.drift_report(db, hours=hours)
