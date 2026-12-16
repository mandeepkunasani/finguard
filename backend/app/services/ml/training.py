"""Model training, calibration and evaluation.

Pipeline: raw labelled transactions -> chronological feature computation -> chronological split
(train 70% / calibration 10% / test 20%) -> class-imbalance aware training -> Platt calibration on
the calibration slice -> evaluation on the untouched, later-in-time test slice.
"""
import json
import logging
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, brier_score_loss, confusion_matrix, f1_score, precision_recall_curve,
                             precision_score, recall_score, roc_auc_score)
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from ...config import get_settings
from ..features import FEATURE_NAMES, build_feature_frame

log = logging.getLogger("finguard.ml")
settings = get_settings()

CLASSIFIERS = ("logistic_regression", "random_forest", "xgboost")
REQUIRED_COLUMNS = {"transaction_id", "account_id", "amount", "timestamp", "merchant", "channel", "label"}


class CalibratedModel:
    """Wraps a fitted classifier with a Platt (sigmoid) calibrator fitted on held-out data."""

    def __init__(self, base, calibrator: LogisticRegression | None):
        self.base = base
        self.calibrator = calibrator

    def raw_scores(self, X) -> np.ndarray:
        p = self.base.predict_proba(X)[:, 1]
        return np.log(np.clip(p, 1e-6, 1 - 1e-6) / np.clip(1 - p, 1e-6, 1))

    def predict_proba(self, X) -> np.ndarray:
        if self.calibrator is None:
            p = self.base.predict_proba(X)[:, 1]
        else:
            p = self.calibrator.predict_proba(self.raw_scores(X).reshape(-1, 1))[:, 1]
        return np.column_stack([1 - p, p])


class AnomalyModel:
    """Isolation Forest whose raw scores are mapped to [0,1] using training percentiles."""

    def __init__(self, forest: IsolationForest, p50: float, p99: float):
        self.forest = forest
        self.p50, self.p99 = p50, p99

    def score(self, X) -> np.ndarray:
        raw = -self.forest.score_samples(X)
        return np.clip((raw - self.p50) / max(self.p99 - self.p50, 1e-6), 0, 1)


def validate_dataset(df: pd.DataFrame) -> dict:
    missing = sorted(REQUIRED_COLUMNS - set(df.columns))
    report = {"rows": int(len(df)), "missing_columns": missing, "errors": [], "warnings": []}
    if missing:
        report["errors"].append(f"Missing required columns: {missing}")
        return report
    if df["transaction_id"].duplicated().any():
        report["warnings"].append(f"{int(df['transaction_id'].duplicated().sum())} duplicate transaction_ids will be dropped")
    if pd.to_datetime(df["timestamp"], errors="coerce").isna().any():
        report["errors"].append("Some timestamps could not be parsed")
    if (pd.to_numeric(df["amount"], errors="coerce") <= 0).any():
        report["errors"].append("Amounts must be positive")
    labels = df["label"].astype(str).str.lower().map({"true": 1, "1": 1, "false": 0, "0": 0})
    if labels.isna().any():
        report["errors"].append("label must be boolean/0/1")
    else:
        pos = int(labels.sum())
        report["fraud_rows"] = pos
        report["fraud_rate"] = round(pos / max(len(df), 1), 4)
        if pos < 20:
            report["errors"].append("Need at least 20 fraud-labelled rows to train meaningfully")
    for col in ("customer_id", "account_id"):
        if col in df.columns:
            report["warnings"].append(f"'{col}' is used only to group history; it is never a model feature")
            break
    report["valid"] = not report["errors"]
    return report


def _make_classifier(algo: str, pos_weight: float):
    if algo == "logistic_regression":
        return make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000, class_weight="balanced", C=0.5))
    if algo == "random_forest":
        return RandomForestClassifier(n_estimators=250, min_samples_leaf=3, class_weight="balanced_subsample", n_jobs=-1, random_state=7)
    if algo == "xgboost":
        from xgboost import XGBClassifier

        return XGBClassifier(n_estimators=300, max_depth=5, learning_rate=0.08, subsample=0.9, colsample_bytree=0.9,
                             scale_pos_weight=pos_weight, eval_metric="aucpr", random_state=7, n_jobs=2, tree_method="hist")
    raise ValueError(f"unknown algorithm {algo}")


def _best_threshold(y, p) -> float:
    prec, rec, thr = precision_recall_curve(y, p)
    f1 = 2 * prec * rec / np.clip(prec + rec, 1e-9, None)
    i = int(np.nanargmax(f1[:-1])) if len(thr) else 0
    return float(thr[i]) if len(thr) else 0.5


def evaluate(y: np.ndarray, p: np.ndarray, threshold: float, amounts: np.ndarray, review_cost: float = 15.0) -> dict:
    pred = (p >= threshold).astype(int)
    tn, fp, fn, tp = confusion_matrix(y, pred, labels=[0, 1]).ravel()
    has_both = len(np.unique(y)) > 1
    missed_loss = float(amounts[(y == 1) & (pred == 0)].sum())
    return {
        "threshold": round(threshold, 4),
        "precision": round(float(precision_score(y, pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y, pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y, pred, zero_division=0)), 4),
        "pr_auc": round(float(average_precision_score(y, p)), 4) if has_both else None,
        "roc_auc": round(float(roc_auc_score(y, p)), 4) if has_both else None,
        "brier": round(float(brier_score_loss(y, p)), 4),
        "confusion_matrix": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
        "base_rate": round(float(y.mean()), 4),
        "test_rows": int(len(y)),
        "business_impact": {
            "false_positives": int(fp),
            "review_cost_per_alert": review_cost,
            "false_positive_review_cost": round(fp * review_cost, 2),
            "false_negatives": int(fn),
            "missed_fraud_amount": round(missed_loss, 2),
            "note": "Costs are illustrative; set review cost to your operation's real handling cost.",
        },
    }


def _reference_stats(X: pd.DataFrame) -> dict:
    ref = {}
    for c in X.columns:
        col = X[c].astype(float)
        edges = np.unique(np.quantile(col, np.linspace(0, 1, 11)))
        if len(edges) < 3:
            edges = np.array([col.min() - 1e-9, col.max() + 1e-9]) if col.min() != col.max() else np.array([col.min() - 0.5, col.min() + 0.5])
        counts, _ = np.histogram(col, bins=edges)
        ref[c] = {"edges": [float(e) for e in edges], "dist": [float(x) for x in counts / max(counts.sum(), 1)], "mean": float(col.mean())}
    return ref


@dataclass
class TrainedArtifact:
    algorithm: str
    kind: str
    metrics: dict
    params: dict
    reference: dict
    artifact_path: str
    mlflow_run_id: str | None


def _mlflow_log(algo: str, params: dict, metrics: dict, path: str) -> str | None:
    if not settings.mlflow_tracking_uri:
        return None
    try:
        import mlflow

        mlflow.set_tracking_uri(settings.mlflow_tracking_uri)
        mlflow.set_experiment("finguard-fraud")
        with mlflow.start_run(run_name=algo) as run:
            mlflow.log_params({k: str(v)[:250] for k, v in params.items()})
            flat = {k: v for k, v in metrics.items() if isinstance(v, (int, float)) and v is not None}
            mlflow.log_metrics(flat)
            mlflow.log_dict(metrics, "evaluation.json")
            try:
                mlflow.log_artifact(path)
            except Exception as e:  # artifact store may be unreachable from this container
                log.warning("mlflow artifact upload skipped: %s", e)
            return run.info.run_id
    except Exception as e:
        log.warning("MLflow logging failed: %s", e)
        return None


def train_models(raw: pd.DataFrame, algorithms: list[str] | None = None, review_cost: float = 15.0) -> list[TrainedArtifact]:
    algorithms = [a for a in (algorithms or list(CLASSIFIERS) + ["isolation_forest"])]
    t0 = time.time()
    df = raw.drop_duplicates("transaction_id").copy()
    df["label"] = df["label"].astype(str).str.lower().map({"true": 1, "1": 1, "false": 0, "0": 0}).astype(int)
    df["amount"] = pd.to_numeric(df["amount"])
    feats = build_feature_frame(df)  # sorted chronologically
    X = feats[FEATURE_NAMES].astype(float)
    y = feats["label"].to_numpy()
    n = len(feats)
    i_train, i_cal = int(n * 0.7), int(n * 0.8)
    X_tr, y_tr = X.iloc[:i_train], y[:i_train]
    X_cal, y_cal = X.iloc[i_train:i_cal], y[i_train:i_cal]
    X_te, y_te = X.iloc[i_cal:], y[i_cal:]
    amounts_te = feats["amount"].to_numpy()[i_cal:]
    if y_tr.sum() < 5 or y_te.sum() < 1:
        raise ValueError("Not enough fraud examples in the chronological train/test slices")
    split_info = {
        "strategy": "chronological 70/10/20 (train/calibration/test)",
        "train_rows": int(len(X_tr)), "calibration_rows": int(len(X_cal)), "test_rows": int(len(X_te)),
        "train_fraud": int(y_tr.sum()), "test_fraud": int(y_te.sum()),
        "train_period": [str(feats["timestamp"].iloc[0]), str(feats["timestamp"].iloc[i_train - 1])],
        "test_period": [str(feats["timestamp"].iloc[i_cal]), str(feats["timestamp"].iloc[-1])],
    }
    pos_weight = float((len(y_tr) - y_tr.sum()) / max(y_tr.sum(), 1))
    reference = _reference_stats(X_tr)
    out: list[TrainedArtifact] = []
    model_dir = settings.model_path

    for algo in algorithms:
        if algo == "isolation_forest":
            normal = X_tr[y_tr == 0]
            forest = IsolationForest(n_estimators=200, contamination="auto", random_state=7, n_jobs=-1).fit(normal)
            raw_tr = -forest.score_samples(normal)
            model = AnomalyModel(forest, float(np.percentile(raw_tr, 50)), float(np.percentile(raw_tr, 99)))
            s_cal, s_te = model.score(X_cal), model.score(X_te)
            thr = _best_threshold(y_cal, s_cal) if y_cal.sum() else 0.5
            metrics = evaluate(y_te, s_te, thr, amounts_te, review_cost)
            metrics["note"] = "Unsupervised: trained on non-fraud history only; labels used for evaluation only."
            kind = "anomaly"
            params = {"n_estimators": 200, "trained_on": "normal transactions only"}
        else:
            base = _make_classifier(algo, pos_weight).fit(X_tr, y_tr)
            cal = None
            if y_cal.sum() >= 3:
                tmp = CalibratedModel(base, None)
                cal = LogisticRegression(C=1e3).fit(tmp.raw_scores(X_cal).reshape(-1, 1), y_cal)
            model = CalibratedModel(base, cal)
            p_cal = model.predict_proba(X_cal)[:, 1]
            thr = _best_threshold(y_cal, p_cal) if y_cal.sum() else 0.5
            metrics = evaluate(y_te, model.predict_proba(X_te)[:, 1], thr, amounts_te, review_cost)
            metrics["calibrated"] = cal is not None
            kind = "classifier"
            params = {"pos_weight": round(pos_weight, 2), "imbalance": "class_weight=balanced" if algo != "xgboost" else "scale_pos_weight"}
            if algo == "random_forest":
                imp = sorted(zip(FEATURE_NAMES, base.feature_importances_), key=lambda x: -x[1])[:10]
                metrics["top_features"] = [{"feature": f, "importance": round(float(v), 4)} for f, v in imp]
            elif algo == "xgboost":
                imp = sorted(zip(FEATURE_NAMES, base.feature_importances_), key=lambda x: -x[1])[:10]
                metrics["top_features"] = [{"feature": f, "importance": round(float(v), 4)} for f, v in imp]
            elif algo == "logistic_regression":
                coefs = base[-1].coef_[0]
                imp = sorted(zip(FEATURE_NAMES, coefs), key=lambda x: -abs(x[1]))[:10]
                metrics["top_features"] = [{"feature": f, "coefficient": round(float(v), 4)} for f, v in imp]
        metrics["split"] = split_info
        metrics["train_seconds"] = round(time.time() - t0, 2)
        path = str(Path(model_dir) / f"{algo}-{uuid.uuid4().hex[:8]}.joblib")
        joblib.dump({"model": model, "features": FEATURE_NAMES, "algorithm": algo, "kind": kind}, path)
        run_id = _mlflow_log(algo, params, metrics, path)
        out.append(TrainedArtifact(algo, kind, metrics, params, reference, path, run_id))
        log.info("trained %s pr_auc=%s", algo, metrics.get("pr_auc"))
    return out


def dumps(o) -> str:
    return json.dumps(o, default=str)
