from datetime import datetime, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import select

from app.models import Alert, ModelVersion, ScoringConfig
from app.services.features import FEATURE_NAMES, build_feature_frame, compute_features
from app.services.generator import TransactionGenerator
from app.services.ml import registry
from app.services.pipeline import process_transaction
from app.services.rules_engine import DEFAULT_RULES, evaluate_rules
from app.services.scoring import categorize, combine
from tests.conftest import make_txn


def _hist(n, start, amount=40.0, **kw):
    return [dict(timestamp=start + timedelta(minutes=10 * i), amount=amount, device_id="d1", country="US", merchant="FreshMart", status="approved", **kw) for i in range(n)]


def test_features_have_no_identifiers_and_full_schema():
    f = compute_features(make_txn(), [])
    assert list(f.keys()) == FEATURE_NAMES
    assert not any("customer" in k or "account" in k for k in f)


def test_features_detect_velocity_and_new_device():
    now = datetime(2026, 1, 1, 12)
    hist = _hist(6, now - timedelta(minutes=55))
    f = compute_features(make_txn(timestamp=now, device_id="new-dev", country="GB", amount=900), hist)
    assert f["txn_count_1h"] == 6 and f["is_new_device"] == 1 and f["is_new_country"] == 1
    assert f["amount_to_mean_ratio"] > 20


def test_offline_features_have_no_lookahead():
    now = datetime(2026, 1, 1)
    df = pd.DataFrame([make_txn(transaction_id=f"T{i}", timestamp=(now + timedelta(minutes=i)).isoformat(), amount=10 + i, label=False) for i in range(5)])
    feats = build_feature_frame(df)
    assert list(feats["txn_count_24h"]) == [0, 1, 2, 3, 4]  # each row sees only earlier rows


def test_rules_fire_with_reasons():
    now = datetime(2026, 1, 1, 3)
    hist = [dict(timestamp=now - timedelta(minutes=5 * i), amount=1.0, device_id="d1", country="US", merchant="AppVault", status="failed") for i in range(4)]
    t = make_txn(timestamp=now, amount=6000, merchant_category="gift_cards")
    f = compute_features(t, hist)
    score, hits = evaluate_rules(t, f, [dict(r, enabled=True) for r in DEFAULT_RULES])
    codes = {h.code for h in hits}
    assert {"R001", "R006", "R007", "R008", "R009"} <= codes
    assert score == 1.0
    assert all(h.reason for h in hits)


def test_disabled_rules_are_ignored():
    t = make_txn(amount=99999)
    f = compute_features(t, [])
    _, hits = evaluate_rules(t, f, [dict(DEFAULT_RULES[0], enabled=False)])
    assert hits == []


def test_risk_score_blend_and_categories():
    cfg = ScoringConfig(w_ml=0.5, w_rules=0.35, w_anomaly=0.15, medium_threshold=0.35, high_threshold=0.6, critical_threshold=0.8)
    ra = combine(cfg, 0.9, 0.2, 0.8, [])
    expected = (0.5 * 0.9 + 0.35 * 0.2 + 0.15 * 0.8) / 1.0
    assert abs(ra.risk_score - round(expected, 4)) < 1e-6 and ra.risk_category == "high"
    no_model = combine(cfg, None, 0.5, None, [])
    assert "note" in no_model.components
    assert categorize(0.85, cfg) == "critical" and categorize(0.1, cfg) == "low"


def test_production_models_give_valid_probabilities(db):
    clf, an = registry.production_models(db)
    assert clf is not None and an is not None
    X = pd.DataFrame([compute_features(make_txn(), [])], columns=FEATURE_NAMES)
    p = clf[1].predict_proba(X)[0, 1]
    assert 0 <= p <= 1
    assert 0 <= an[1].score(X)[0] <= 1


def test_models_were_evaluated_chronologically_with_pr_metrics(db):
    m = db.scalar(select(ModelVersion).where(ModelVersion.algorithm == "xgboost"))
    assert m.metrics["split"]["strategy"].startswith("chronological")
    assert m.metrics["split"]["train_period"][1] <= m.metrics["split"]["test_period"][0]
    for k in ("precision", "recall", "f1", "pr_auc", "roc_auc", "confusion_matrix", "business_impact"):
        assert k in m.metrics


def test_fraud_scores_higher_than_normal_on_average(db):
    gen = TransactionGenerator(n_customers=50, seed=99)
    now = datetime.utcnow()
    normal = [gen.normal(now - timedelta(minutes=i)) for i in range(30)]
    fraud = [t for i in range(15) for t in gen.fraud(now - timedelta(minutes=i), "account_takeover")]
    ns = [process_transaction(db, t, notify=False).risk_score for t in normal]
    fs = [process_transaction(db, t, notify=False).risk_score for t in fraud]
    assert np.mean(fs) > np.mean(ns) + 0.2


def test_high_risk_transaction_creates_alert_with_reasons(db):
    now = datetime.utcnow()
    for i in range(5):
        process_transaction(db, make_txn(account_id="SYN-AALERT", customer_id="SYN-CALERT", amount=1.0, status="failed", channel="online", timestamp=(now - timedelta(minutes=10 - i)).isoformat()), notify=False)
    t = process_transaction(db, make_txn(account_id="SYN-AALERT", customer_id="SYN-CALERT", amount=7500, merchant_category="gift_cards", merchant="GiftNow", device_id="dev-unknown", country="NG", channel="online", timestamp=now.isoformat()), notify=False)
    assert t.risk_category in ("high", "critical")
    a = db.scalar(select(Alert).where(Alert.transaction_pk == t.id))
    assert a is not None and len(a.reasons) >= 2


def test_model_versioning_promote_and_rollback(client, risk_h, analyst_h):
    models = client.get("/api/ml/models", headers=risk_h).json()
    prod = next(m for m in models if m["kind"] == "classifier" and m["stage"] == "production")
    other = next(m for m in models if m["kind"] == "classifier" and m["stage"] == "staging")
    assert client.post(f"/api/ml/models/{other['id']}/promote", headers=analyst_h).status_code == 403
    r = client.post(f"/api/ml/models/{other['id']}/promote", headers=risk_h)
    assert r.status_code == 200 and r.json()["stage"] == "production"
    stages = {m["id"]: m["stage"] for m in client.get("/api/ml/models", headers=risk_h).json()}
    assert stages[prod["id"]] == "archived"
    rb = client.post("/api/ml/models/rollback?kind=classifier", headers=risk_h)
    assert rb.status_code == 200 and rb.json()["id"] == prod["id"]


def test_drift_monitoring_report(client, risk_h):
    r = client.get("/api/ml/monitoring?hours=48", headers=risk_h).json()
    assert r["available"] is True
    assert r["features"] and {"psi", "status"} <= set(r["features"][0])


def test_training_job_end_to_end(client, risk_h):
    import time

    ds = client.post("/api/ml/datasets/synthetic", json={"rows": 3000, "fraud_ratio": 0.05}, headers=risk_h)
    assert ds.status_code == 201
    job = client.post("/api/ml/train", json={"dataset_id": ds.json()["id"], "algorithms": ["logistic_regression"]}, headers=risk_h).json()
    for _ in range(120):
        j = next(x for x in client.get("/api/ml/jobs", headers=risk_h).json() if x["id"] == job["job_id"])
        if j["status"] in ("completed", "failed"):
            break
        time.sleep(0.5)
    assert j["status"] == "completed", j
    assert j["result"]["models"][0]["name"].startswith("logistic_regression-v")
