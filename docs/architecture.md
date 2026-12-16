# FinGuard architecture

GitHub renders the Mermaid diagrams below.

## System overview

```mermaid
flowchart LR
  subgraph Sources
    A1[REST API /transactions]
    A2[CSV upload]
    A3[Synthetic simulator]
    A4[External producers]
  end
  A1 & A2 & A3 & A4 --> K[(Kafka<br/>transactions.raw)]
  K --> W[Scoring worker<br/>python -m app.worker]
  W -->|invalid / retries exhausted| DLQ[(Kafka transactions.dlq<br/>+ dead_letters table)]
  W --> V[Validate + dedupe]
  V --> F[Feature engineering<br/>account history from Postgres]
  F --> R[Rules engine]
  F --> M[Calibrated classifier<br/>LR / RF / XGBoost]
  F --> I[Isolation Forest]
  R & M & I --> S[Risk scoring<br/>weighted, configurable]
  S --> PG[(PostgreSQL)]
  S --> OS[(OpenSearch index)]
  S -->|category ≥ threshold| AL[Alert]
  AL --> RD[(Redis pub/sub)]
  RD --> API[FastAPI]
  API -->|Server-Sent Events| UI[React dashboard]
  API --> PG
  API --> OS
  API --> MLF[(MLflow)]
  API -->|/metrics| PR[Prometheus] --> GF[Grafana]
```

When `KAFKA_ENABLED=false` (tests, bare local run) the API runs the same pipeline inline instead of publishing to Kafka.

## Transaction → alert → investigation

```mermaid
sequenceDiagram
  participant P as Producer
  participant K as Kafka
  participant W as Worker
  participant DB as Postgres
  participant R as Redis
  participant A as API
  participant U as Analyst UI
  P->>K: transaction event (key=account_id)
  K->>W: poll
  W->>W: validate (schema, PAN check)
  W->>DB: duplicate check, load account history
  W->>W: features → rules + ML + anomaly → score
  W->>DB: insert transaction (+ alert if high risk)
  W->>R: publish alert event
  W->>K: commit offset (at-least-once; dedupe makes it idempotent)
  R->>A: alert event
  A-->>U: SSE "alert"
  U->>A: create case, assign, add notes/evidence
  U->>A: resolve with documented decision
  A->>DB: case + audit trail
```

## ML lifecycle

```mermaid
flowchart LR
  D[Labelled dataset<br/>synthetic or uploaded] --> VAL[Validate columns,<br/>labels, duplicates]
  VAL --> FE[Chronological features<br/>no look-ahead]
  FE --> SP[Time split 70/10/20]
  SP --> TR[Train LR / RF / XGB<br/>class weighting]
  SP --> IF[Isolation Forest<br/>normal rows only]
  TR --> CAL[Platt calibration<br/>on 10% slice]
  CAL & IF --> EV[Evaluate on later 20%:<br/>PR-AUC, ROC-AUC, F1, confusion,<br/>Brier, business cost]
  EV --> REG[Registry: staging]
  EV --> MLF[(MLflow run)]
  REG -->|promote| PROD[production]
  PROD -->|rollback| PREV[previous production]
  PROD --> MON[Drift monitor: PSI per feature,<br/>prediction mean, flag rate]
```

## Data model (core tables)

| Table | Purpose |
|---|---|
| `users`, `refresh_tokens` | Accounts, roles, rotating refresh tokens |
| `transactions` | Scored events with features, component scores, reasons |
| `alerts` | Transactions above the alert threshold |
| `cases`, `case_notes`, `attachments` | Investigations, notes and evidence files (SHA-256) |
| `rules`, `scoring_config` | Configurable detection rules and score weights/thresholds |
| `model_versions`, `training_datasets`, `training_jobs` | Model registry and training history |
| `dead_letters` | Rejected events for review and replay |
| `audit_logs` | Every security-relevant action (IPs masked) |
| `system_settings` | Settings; secrets encrypted with Fernet |
