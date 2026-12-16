"""Model registry: versioning, promotion/rollback, cached loading and drift monitoring."""
import logging
import threading
from datetime import datetime, timedelta

import joblib
import numpy as np
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...models import ModelVersion, Transaction, utcnow
from ..features import FEATURE_NAMES
from .training import TrainedArtifact

log = logging.getLogger("finguard.registry")
_cache: dict[int, dict] = {}
_lock = threading.Lock()


def register(db: Session, arts: list[TrainedArtifact], dataset_id: int | None, user_id: int | None, auto_promote_if_empty: bool = True) -> list[ModelVersion]:
    created = []
    for a in arts:
        prev = db.scalar(select(func.max(ModelVersion.version)).where(ModelVersion.algorithm == a.algorithm)) or 0
        mv = ModelVersion(name=f"{a.algorithm}-v{prev + 1}", kind=a.kind, algorithm=a.algorithm, version=prev + 1, stage="staging",
                          metrics=a.metrics, params=a.params, feature_names=FEATURE_NAMES, reference=a.reference,
                          artifact_path=a.artifact_path, mlflow_run_id=a.mlflow_run_id, dataset_id=dataset_id, trained_by=user_id)
        db.add(mv)
        created.append(mv)
    db.commit()
    if auto_promote_if_empty:
        for kind in ("classifier", "anomaly"):
            if not db.scalar(select(ModelVersion).where(ModelVersion.kind == kind, ModelVersion.stage == "production")):
                cands = [m for m in created if m.kind == kind]
                if cands:
                    best = max(cands, key=lambda m: m.metrics.get("pr_auc") or 0)
                    promote(db, best)
    return created


def promote(db: Session, mv: ModelVersion) -> ModelVersion:
    for other in db.scalars(select(ModelVersion).where(ModelVersion.kind == mv.kind, ModelVersion.stage == "production", ModelVersion.id != mv.id)):
        other.stage = "archived"
    mv.stage = "production"
    mv.promoted_at = utcnow()
    db.commit()
    return mv


def rollback(db: Session, kind: str) -> ModelVersion | None:
    """Re-promote the most recently promoted archived model of this kind."""
    prev = db.scalar(select(ModelVersion).where(ModelVersion.kind == kind, ModelVersion.stage == "archived", ModelVersion.promoted_at.is_not(None)).order_by(ModelVersion.promoted_at.desc()))
    if not prev:
        return None
    return promote(db, prev)


def _load(mv: ModelVersion):
    with _lock:
        if mv.id not in _cache:
            _cache[mv.id] = joblib.load(mv.artifact_path)
        return _cache[mv.id]


def production_models(db: Session) -> tuple[tuple[ModelVersion, object] | None, tuple[ModelVersion, object] | None]:
    clf = an = None
    for mv in db.scalars(select(ModelVersion).where(ModelVersion.stage == "production")):
        try:
            obj = _load(mv)["model"]
        except Exception as e:
            log.error("cannot load model %s: %s", mv.name, e)
            continue
        if mv.kind == "classifier":
            clf = (mv, obj)
        else:
            an = (mv, obj)
    return clf, an


def _psi(expected: list[float], actual: np.ndarray) -> float:
    e = np.clip(np.array(expected), 1e-4, None)
    a = np.clip(actual, 1e-4, None)
    return float(np.sum((a - e) * np.log(a / e)))


def drift_report(db: Session, hours: int = 24, limit: int = 3000) -> dict:
    clf = db.scalar(select(ModelVersion).where(ModelVersion.kind == "classifier", ModelVersion.stage == "production"))
    if not clf:
        return {"available": False, "reason": "No production classifier"}
    since = utcnow() - timedelta(hours=hours)
    rows = db.execute(select(Transaction.features, Transaction.ml_probability).where(Transaction.ingested_at >= since, Transaction.features.is_not(None)).order_by(Transaction.id.desc()).limit(limit)).all()
    if len(rows) < 50:
        return {"available": False, "reason": f"Need at least 50 scored transactions in the last {hours}h (have {len(rows)})"}
    X = pd.DataFrame([r[0] for r in rows])
    out = []
    for f, ref in clf.reference.items():
        if f not in X.columns:
            continue
        edges = np.array(ref["edges"], dtype=float)
        vals = np.clip(X[f].astype(float).to_numpy(), edges[0], edges[-1])
        counts, _ = np.histogram(vals, bins=edges)
        psi = _psi(ref["dist"], counts / max(counts.sum(), 1))
        out.append({"feature": f, "psi": round(psi, 4), "reference_mean": round(ref["mean"], 4), "recent_mean": round(float(X[f].mean()), 4),
                    "status": "significant" if psi > 0.25 else "moderate" if psi > 0.1 else "stable"})
    out.sort(key=lambda d: -d["psi"])
    probs = np.array([r[1] for r in rows if r[1] is not None])
    test_base = clf.metrics.get("base_rate")
    return {
        "available": True, "model": clf.name, "window_hours": hours, "sample_size": len(rows),
        "features": out,
        "prediction": {"recent_mean_probability": round(float(probs.mean()), 4) if len(probs) else None, "training_base_rate": test_base,
                       "flag_rate_at_threshold": round(float((probs >= clf.metrics.get("threshold", 0.5)).mean()), 4) if len(probs) else None},
        "method": "Population Stability Index vs. training-set deciles (PSI > 0.1 moderate, > 0.25 significant)",
    }
