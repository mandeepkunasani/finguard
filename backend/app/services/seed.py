"""Seed demo users, rules, scoring config, a synthetic training dataset, trained models,
recent scored transactions and sample cases. Idempotent: skips anything already present."""
import logging
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Alert, Case, CaseNote, ModelVersion, Rule, TrainingDataset, Transaction, User, utcnow
from ..security import hash_password
from .generator import TransactionGenerator
from .ml.registry import register
from .ml.training import train_models, validate_dataset
from .pipeline import get_scoring_config, ingest_many
from .rules_engine import DEFAULT_RULES

log = logging.getLogger("finguard.seed")
settings = get_settings()

DEMO_USERS = [
    ("admin@finguard.local", "Admin User", "admin", "Admin@12345"),
    ("analyst@finguard.local", "Priya Analyst", "analyst", "Analyst@12345"),
    ("analyst2@finguard.local", "Arjun Analyst", "analyst", "Analyst@12345"),
    ("risk@finguard.local", "Riya Risk Manager", "risk_manager", "Risk@12345"),
    ("auditor@finguard.local", "Aman Auditor", "auditor", "Auditor@12345"),
]


def seed_users(db: Session):
    for email, name, role, pw in DEMO_USERS:
        if not db.scalar(select(User).where(User.email == email)):
            db.add(User(email=email, full_name=name, role=role, hashed_password=hash_password(pw)))
    db.commit()


def seed_rules(db: Session):
    for r in DEFAULT_RULES:
        if not db.scalar(select(Rule).where(Rule.code == r["code"])):
            db.add(Rule(**r))
    db.commit()
    get_scoring_config(db)


def create_synthetic_dataset(db: Session, rows: int = 20000, fraud_ratio: float = 0.02, user_id: int | None = None, seed: int = 7) -> TrainingDataset:
    gen = TransactionGenerator(n_customers=300, fraud_ratio=fraud_ratio, seed=seed)
    end = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=3)
    data = gen.batch(rows, end - timedelta(days=60), end)
    df = pd.DataFrame(data)
    path = Path(settings.model_dir).parent / "datasets"
    path.mkdir(parents=True, exist_ok=True)
    f = path / f"synthetic_{datetime.now().strftime('%Y%m%d%H%M%S')}_{random.randint(100, 999)}.csv"
    df.to_csv(f, index=False)
    rep = validate_dataset(df)
    ds = TrainingDataset(name=f"Synthetic history ({len(df)} rows, {fraud_ratio:.0%} fraud scenarios)", source="synthetic", is_synthetic=True,
                         rows=len(df), fraud_rows=int(df["label"].sum()), path=str(f), validation=rep, uploaded_by=user_id)
    db.add(ds)
    db.commit()
    return ds


def restore_missing_artifacts(db: Session):
    """Hosts with an ephemeral disk (e.g. Render free tier) lose model files on restart while the
    registry rows stay in Postgres. Retrain on synthetic data and re-point any missing artifacts."""
    missing = [mv for mv in db.scalars(select(ModelVersion)) if not Path(mv.artifact_path).exists()]
    if not missing:
        return
    log.info("restoring %d missing model artifact(s)…", len(missing))
    df = pd.DataFrame(TransactionGenerator(n_customers=300, fraud_ratio=0.02, seed=7).batch(
        20000, datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=63), datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=3)))
    by_algo = {a.algorithm: a.artifact_path for a in train_models(df)}
    for mv in missing:
        if mv.algorithm in by_algo:
            mv.artifact_path = by_algo[mv.algorithm]
    db.commit()


def seed_models(db: Session):
    if db.scalar(select(func.count(ModelVersion.id))):
        restore_missing_artifacts(db)
        return
    admin = db.scalar(select(User).where(User.role == "admin"))
    ds = create_synthetic_dataset(db, rows=20000, user_id=admin.id if admin else None)
    arts = train_models(pd.read_csv(ds.path))
    register(db, arts, ds.id, admin.id if admin else None)


def seed_transactions(db: Session, n: int):
    if db.scalar(select(func.count(Transaction.id))):
        return
    gen = TransactionGenerator(n_customers=300, fraud_ratio=0.025, seed=42)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    data = gen.batch(n, now - timedelta(days=2), now - timedelta(minutes=1))
    log.info("scoring %d seed transactions…", len(data))
    ingest_many(db, data, source="seed")


def seed_cases(db: Session):
    if db.scalar(select(func.count(Case.id))):
        return
    analysts = list(db.scalars(select(User).where(User.role == "analyst")))
    admin = db.scalar(select(User).where(User.role == "admin"))
    alerts = list(db.scalars(select(Alert).where(Alert.status == "open").order_by(Alert.risk_score.desc()).limit(8)))
    plans = [("investigating", None, "Reviewing device change and amount spike."), ("escalated", None, "Escalated: pattern matches account takeover; awaiting senior review."),
             ("resolved", "confirmed_fraud", "Customer confirmed transactions were not theirs (synthetic scenario)."), ("false_positive", "not_fraud", "Customer was travelling; spend consistent with itinerary."),
             ("new", None, None), ("investigating", None, "Requested merchant details.")]
    for i, (status, resolution, note) in enumerate(plans):
        if i >= len(alerts):
            break
        a = alerts[i]
        t = a.transaction
        analyst = analysts[i % len(analysts)] if analysts else admin
        c = Case(title=f"[SYNTHETIC] {t.merchant} {t.amount:.2f} {t.currency} — {t.customer_id}", status=status, priority="high" if a.risk_category == "critical" else "medium",
                 customer_id=t.customer_id, assigned_to=analyst.id, created_by=admin.id, resolution=resolution,
                 resolution_notes=note if resolution else None, decided_by=analyst.id if resolution else None,
                 closed_at=utcnow() if status in ("resolved", "false_positive") else None)
        db.add(c)
        db.flush()
        a.case_id, a.status = c.id, ("closed" if status in ("resolved", "false_positive") else "in_case")
        if note:
            db.add(CaseNote(case_id=c.id, author_id=analyst.id, body=note))
    db.commit()


def run_seed(db: Session, transactions: int | None = None):
    seed_users(db)
    seed_rules(db)
    seed_models(db)
    seed_transactions(db, transactions if transactions is not None else settings.seed_transactions)
    seed_cases(db)
    log.info("seed complete")
