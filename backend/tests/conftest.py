import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="finguard-test-")
os.environ.update({
    "DATABASE_URL": f"sqlite:///{_tmp}/test.db",
    "MODEL_DIR": f"{_tmp}/models",
    "UPLOAD_DIR": f"{_tmp}/uploads",
    "SEED_ON_STARTUP": "false",
    "REDIS_URL": "",
    "KAFKA_ENABLED": "false",
    "OPENSEARCH_URL": "",
    "MLFLOW_TRACKING_URI": "",
    "JWT_SECRET": "test-secret",
    "RATE_LIMIT_PER_MINUTE": "100000",
    "AUTH_RATE_LIMIT_PER_MINUTE": "100000",
})

from datetime import datetime, timedelta  # noqa: E402

import pandas as pd  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.services.generator import TransactionGenerator  # noqa: E402
from app.services.ml.registry import register  # noqa: E402
from app.services.ml.training import train_models  # noqa: E402
from app.services.seed import seed_rules, seed_users  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def setup_db():
    Base.metadata.create_all(engine)
    db = SessionLocal()
    seed_users(db)
    seed_rules(db)
    gen = TransactionGenerator(n_customers=120, fraud_ratio=0.04, seed=11)
    end = datetime.utcnow() - timedelta(days=3)
    df = pd.DataFrame(gen.batch(5000, end - timedelta(days=20), end))
    register(db, train_models(df), None, None)
    db.close()
    yield


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


def _login(client, email, pw):
    r = client.post("/api/auth/login", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="session")
def admin_h(client):
    return _login(client, "admin@finguard.local", "Admin@12345")


@pytest.fixture(scope="session")
def analyst_h(client):
    return _login(client, "analyst@finguard.local", "Analyst@12345")


@pytest.fixture(scope="session")
def auditor_h(client):
    return _login(client, "auditor@finguard.local", "Auditor@12345")


@pytest.fixture(scope="session")
def risk_h(client):
    return _login(client, "risk@finguard.local", "Risk@12345")


@pytest.fixture
def db():
    s = SessionLocal()
    yield s
    s.close()


_counter = {"n": 0}


def make_txn(**over):
    _counter["n"] += 1
    base = {
        "transaction_id": f"TEST-{_counter['n']:06d}-{os.urandom(3).hex()}", "customer_id": "SYN-CTEST", "account_id": "SYN-ATEST",
        "amount": 42.5, "currency": "USD", "timestamp": datetime.utcnow().isoformat(), "merchant": "FreshMart", "merchant_category": "grocery",
        "channel": "pos", "device_id": "dev-test", "ip_address": "10.1.2.3", "country": "US", "status": "approved",
        "payment_token": "tok_syn_test", "is_synthetic": True,
    }
    base.update(over)
    return base
