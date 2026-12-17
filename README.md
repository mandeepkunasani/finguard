# FinGuard — Real-Time Fraud Detection & Risk Intelligence

FinGuard ingests transaction events, scores them with configurable rules plus machine learning (calibrated classifiers and an Isolation Forest), raises live alerts and gives analysts a workspace to investigate and manage cases.

> **Educational decision-support platform.** FinGuard is not a certified banking or regulatory fraud system. A risk score is a reason to review, never proof of fraud. Every decision about a case is made and recorded by a human analyst.
>
> **All bundled data is synthetic.** Customers, accounts, devices, IPs and payment tokens are randomly generated. Records carry `is_synthetic=true`, and the UI labels them. FinGuard never stores card numbers or CVVs: any field that looks like a real card number (13–19 digits passing the Luhn check) is rejected.

## Live demo

| | |
|---|---|
| App | https://finguard-mandeep.netlify.app |
| API | https://finguard-api-9g5f.onrender.com (docs at `/docs`) |
| Demo login | admin@finguard.local / Admin@12345 |

Hosted on free tiers (Netlify + Render + Neon). The API sleeps when idle, so the first request after a break can take about a minute. All transactions in the demo are synthetic.

## Features

| Area | What's included |
|---|---|
| Ingestion | REST (single and batch), CSV upload, Kafka topic, synthetic generator and live simulator, schema validation, deduplication, dead-letter queue with patch-and-replay |
| Detection | 9 configurable rules, Logistic Regression, Random Forest, XGBoost (Platt-calibrated), Isolation Forest, transparent weighted risk score, plain-language reasons |
| Streaming | Kafka producer and consumer worker, retries with backoff, DLQ topic, at-least-once delivery with idempotent processing, consumer lag heartbeat, event replay |
| Investigation | Live alert queue (SSE), filters, search (OpenSearch with SQL fallback), transaction detail with score breakdown, related history, cases, assignment, notes, evidence uploads, status workflow, audit trail |
| ML management | Dataset upload and validation, synthetic datasets, background training jobs, chronological split, class-imbalance handling, MLflow tracking, versioning, comparison, promotion and rollback, PSI drift monitoring |
| Dashboards | KPIs, volume trend, risk distribution, detection rate / FPR (labelled data), channel and merchant patterns, case outcomes, latency |
| Security | JWT access + rotating refresh tokens, bcrypt, RBAC (admin, analyst, risk manager, auditor), rate limits, audit log, Fernet-encrypted settings, IP masking, upload content checks, data retention purge |
| Ops | Docker Compose, Alembic migrations, Prometheus metrics, provisioned Grafana dashboard, Kafka UI |

## Architecture

See [docs/architecture.md](docs/architecture.md) for system, sequence and ML lifecycle diagrams.

```
Producer → Kafka → Worker (validate → dedupe → features → rules + ML + anomaly → score) → Postgres / OpenSearch
                                                                     └→ Alert → Redis pub/sub → API → SSE → Dashboard
```

## Mac setup (Apple Silicon or Intel)

### 1. Prerequisites

1. Install **Docker Desktop for Mac**: https://www.docker.com/products/docker-desktop/
2. Open Docker Desktop → **Settings → Resources** and give it at least **6 GB memory** (OpenSearch and Kafka need it). Click **Apply & restart**.
3. Optional, for running without Docker: Homebrew `python@3.12` and `node@20`.

### 2. Configure

```bash
cd finguard
cp .env.example .env
# Set a long random JWT secret and a Fernet key:
python3 -c "import secrets; print('JWT_SECRET=' + secrets.token_urlsafe(48))"
python3 -c "from cryptography.fernet import Fernet; print('FERNET_KEY=' + Fernet.generate_key().decode())" 2>/dev/null || echo "(install cryptography or leave FERNET_KEY blank for local dev)"
# paste both values into .env
```

### 3. Start everything

```bash
docker compose up -d --build
docker compose logs -f api      # wait for "seed complete" (first start takes 1–3 minutes: it trains models and scores 3,000 transactions)
```

### 4. Open

| Service | URL | Login |
|---|---|---|
| FinGuard app | http://localhost:5173 | see demo accounts below |
| API docs (Swagger) | http://localhost:8000/api/docs | use `/api/auth/login`, then Authorize |
| Grafana | http://localhost:3001 | admin / admin (from `.env`) |
| Prometheus | http://localhost:9090 | — |
| MLflow | http://localhost:5001 | — |
| Kafka UI | http://localhost:8081 | — |
| OpenSearch | http://localhost:9200 | — |

### Demo accounts (seeded, local only — change them before any shared deployment)

| Role | Email | Password |
|---|---|---|
| Admin | admin@finguard.local | Admin@12345 |
| Fraud analyst | analyst@finguard.local | Analyst@12345 |
| Fraud analyst | analyst2@finguard.local | Analyst@12345 |
| Risk manager | risk@finguard.local | Risk@12345 |
| Read-only auditor | auditor@finguard.local | Auditor@12345 |

## Try the full journey (5 minutes)

1. Sign in as **analyst**. On **Overview**, click **Start simulator**: synthetic transactions flow through Kafka to the worker, and alerts appear in the **Live alerts** panel in real time.
2. Open **Alert queue**, tick a few alerts and click **Create case**.
3. In the case, read each alert's reasons, open the transaction to see the score breakdown (rules, calibrated ML probability, anomaly score) and related account history, add a note, attach evidence, then move it to **Investigating** → **Resolved** with a resolution and rationale.
4. Sign in as **risk manager** → **ML models**: compare models, open an evaluation report (confusion matrix, PR-AUC, business impact), create a synthetic dataset, train, then promote or roll back. Check drift at the bottom.
5. Sign in as **admin** → **Rules & scoring**: change a rule threshold or the score weights; new transactions use them immediately. Check **Admin & audit** for the audit trail.
6. **Ingestion**: submit a JSON event, upload `sample_data/transactions_sample.csv`, or send a bad event (e.g. `"channel": "fax"`) and replay it from the dead-letter queue.

### Stream from your terminal

```bash
cd backend && python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
python scripts/generate_data.py --kafka localhost:29092 --rate 5 --fraud-ratio 0.05
```

## Running without Docker (fast local dev)

Uses SQLite and in-memory fallbacks (no Kafka, Redis or OpenSearch needed). Transactions are scored inline.

```bash
# terminal 1 — API
cd backend
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
brew install libomp          # needed by XGBoost on macOS
uvicorn app.main:app --reload --port 8000

# terminal 2 — UI
cd frontend
npm install
npm run dev                  # http://localhost:5173
```

## Tests

```bash
# Backend unit + API tests (SQLite, no external services) — 49 tests
cd backend && source .venv/bin/activate && pytest

# Frontend
cd frontend && npm test

# Integration tests against the running Docker stack (real Kafka, worker, OpenSearch, Redis, SSE)
docker compose exec -e INTEGRATION=1 -e API_URL=http://localhost:8000/api api pytest tests/integration -q
```

Coverage: transaction validation and PAN rejection, duplicate handling, Kafka message handling (DLQ, retry, recovery), feature generation without look-ahead, model predictions and chronological evaluation, rule evaluation, risk scoring, alert generation and live broadcast, case lifecycle and human-decision enforcement, permissions per role, model versioning (promote and rollback), drift monitoring, rate limiting, encrypted settings, API failure recovery.

## How scoring works

```
score = max( (w_ml·p_ml + w_rules·rule_score + w_anomaly·anomaly) / Σ(weights used),  0.9·rule_score )
category: low < medium (0.35) ≤ high (0.6) ≤ critical (0.8)   — alerts at ≥ medium by default
```

* **p_ml** is the production classifier's probability, Platt-calibrated on a held-out time slice. If no model is promoted, the score uses rules and anomaly only, and says so.
* **rule_score** is the sum of fired rule weights, capped at 1.
* **anomaly** is Isolation Forest output mapped to 0–1 using training percentiles.
* Every flagged transaction lists reasons: each fired rule's explanation, the model signal and the features most out of line with training data.

All weights and thresholds are editable by admins under **Rules & scoring**, and each change is audited.

## Features used by the models

Amount (raw, log, z-score and ratio against the account's own history), 1 h / 24 h velocity, 24 h spend, time since last transaction, hour, night and weekend flags, new device / country / merchant, distinct countries in 24 h, failed attempts and tiny "test" transactions in the last hour, merchant-category prior risk, account history length, channel.

**Not used:** customer or account IDs (they only group history; using them would let a model memorise individuals rather than learn behaviour). Features use only transactions *before* the one being scored, both online and in training, so there is no look-ahead leakage.

## Model evaluation notes

* Data is split by time: train on the earliest 70%, calibrate on the next 10%, test on the latest 20%.
* Imbalance: `class_weight="balanced"` for LR/RF, `scale_pos_weight` for XGBoost.
* Reported: precision, recall, F1 at a threshold chosen on the calibration slice, PR-AUC (the main metric for rare fraud), ROC-AUC, Brier score, confusion matrix, and illustrative business cost (review cost × false positives, amount of missed fraud).
* **Synthetic fraud is easier to detect than real fraud.** The generator includes benign anomalies (travel, big purchases, late-night shopping) to create false-positive pressure, but the bundled metrics are still optimistic. Expect noticeably lower performance on real data.

### Using a public dataset

You can upload any labelled CSV with the required columns under **ML models → Upload labelled CSV**. If you use a public dataset (for example the Kaggle "Credit Card Fraud Detection" dataset by ULB, licence ODbL, or the synthetic "PaySim" dataset), record its source, licence and preprocessing in your repo, map its columns to FinGuard's schema, and remember that anonymised PCA features (as in the ULB set) cannot be mapped to FinGuard's behavioural features without changes to `features.py`.

## Simulated or optional integrations

| Integration | Status |
|---|---|
| Transaction sources | Synthetic generator and simulator. No real payment network is connected. |
| OpenSearch | Real, in Compose. Without it, search falls back to SQL. |
| MLflow | Real, in Compose. Without it, models are still versioned in Postgres. |
| Redis | Real, in Compose. Without it, rate limits and pub/sub fall back to process memory (single process only). |
| Kafka | Real, in Compose. With `KAFKA_ENABLED=false`, the pipeline runs inline in the API. |
| External credentials | None are needed. |

## Project layout

```
finguard/
├── backend/
│   ├── app/
│   │   ├── api/            # routers: auth, transactions, cases, rules, ml, dashboard, admin (+SSE)
│   │   ├── services/       # validation, features, rules_engine, scoring, pipeline, kafka_io, search, generator, simulator, seed
│   │   │   └── ml/         # training (calibration, evaluation), registry (promotion, rollback, drift)
│   │   ├── models.py       # SQLAlchemy models
│   │   ├── security.py     # JWT, bcrypt, RBAC, Fernet, audit
│   │   ├── main.py         # FastAPI app
│   │   └── worker.py       # Kafka consumer entrypoint
│   ├── alembic/            # migrations
│   ├── scripts/            # start scripts, generate_data.py
│   └── tests/              # pytest (+ integration/)
├── frontend/               # React + TypeScript + Vite + Tailwind + Recharts
├── infra/                  # Prometheus, Grafana provisioning + dashboard
├── sample_data/            # synthetic CSV sample
├── docs/architecture.md
└── docker-compose.yml
```

## Main API endpoints

Full interactive docs: http://localhost:8000/api/docs (OpenAPI JSON at `/api/openapi.json`).

| Method | Path | Roles |
|---|---|---|
| POST | `/api/auth/login`, `/api/auth/refresh`, `/api/auth/logout` | public |
| POST | `/api/transactions`, `/transactions/batch`, `/transactions/upload`, `/transactions/generate` | admin, analyst |
| GET | `/api/transactions`, `/transactions/{id}`, `/transactions/{id}/related`, `/search?q=` | all |
| GET / PATCH | `/api/alerts`, `/alerts/{id}` | read: all · update: admin, analyst |
| GET / POST / PATCH | `/api/cases`, `/cases/{id}`, `/cases/{id}/notes`, `/cases/{id}/attachments` | read: all · write: admin, analyst |
| GET / PATCH / PUT | `/api/rules`, `/rules/{id}`, `/scoring-config` | read: all · write: admin |
| GET / POST | `/api/ml/models`, `/ml/models/{id}/promote`, `/ml/models/rollback`, `/ml/train`, `/ml/datasets/*`, `/ml/monitoring` | read: all · write: admin, risk manager |
| GET | `/api/dashboard/overview` | all |
| GET / POST | `/api/dead-letters`, `/api/replay` | admin (replay) |
| GET | `/api/stream/alerts?token=…` | SSE, any signed-in user |
| GET / PUT / POST | `/api/audit-logs`, `/api/settings`, `/api/retention/purge`, `/api/users` | admin (auditor: audit logs) |
| GET | `/metrics` | Prometheus |

## Troubleshooting (Mac)

* **OpenSearch exits with code 137**: Docker Desktop needs more memory (Settings → Resources, 6 GB or more).
* **Port already in use**: something else is on 5432, 6379, 8000 or 5173. Stop it, or change the left side of the port mapping in `docker-compose.yml`.
* **API takes a while on first start**: it trains four models and scores the seed transactions. Watch `docker compose logs -f api`.
* **XGBoost `libomp` error when running locally**: `brew install libomp`.
* **Start fresh**: `docker compose down -v` deletes all volumes and data.

## Licence

MIT, for educational use.
