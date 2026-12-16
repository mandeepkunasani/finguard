"""Integration tests against the running Docker Compose stack.

Run with:  docker compose up -d && INTEGRATION=1 docker compose exec api pytest tests/integration -q
They exercise real Kafka -> worker -> Postgres -> OpenSearch -> SSE paths.
"""
import json
import os
import time
import uuid
from datetime import datetime, timezone

import httpx
import pytest

pytestmark = pytest.mark.skipif(os.getenv("INTEGRATION") != "1", reason="set INTEGRATION=1 with the compose stack running")
API = os.getenv("API_URL", "http://localhost:8000/api")


def _token(email="admin@finguard.local", pw="Admin@12345"):
    return httpx.post(f"{API}/auth/login", json={"email": email, "password": pw}).json()["access_token"]


def _txn(**kw):
    t = {"transaction_id": f"INT-{uuid.uuid4().hex[:12]}", "customer_id": "SYN-C00001", "account_id": "SYN-A00001", "amount": 9800.0,
         "currency": "USD", "timestamp": datetime.now(timezone.utc).isoformat(), "merchant": "CoinSwift", "merchant_category": "crypto_exchange",
         "channel": "online", "device_id": f"dev-{uuid.uuid4().hex[:6]}", "country": "RU", "status": "approved", "payment_token": "tok_syn_int", "is_synthetic": True}
    t.update(kw)
    return t


def test_kafka_to_alert_round_trip():
    h = {"Authorization": f"Bearer {_token()}"}
    t = _txn()
    r = httpx.post(f"{API}/transactions", json=t, headers=h)
    assert r.status_code == 202 and r.json()["mode"] == "kafka"
    for _ in range(30):
        g = httpx.get(f"{API}/transactions/{t['transaction_id']}", headers=h)
        if g.status_code == 200:
            break
        time.sleep(1)
    assert g.status_code == 200, "worker did not process the event"
    assert g.json()["risk_category"] in ("medium", "high", "critical")
    assert g.json()["alerts"], "expected an alert"


def test_invalid_event_reaches_dead_letter():
    h = {"Authorization": f"Bearer {_token()}"}
    t = _txn(channel="telepathy")
    httpx.post(f"{API}/transactions", json=t, headers=h)
    for _ in range(30):
        items = httpx.get(f"{API}/dead-letters", headers=h).json()["items"]
        if any(i["payload"].get("transaction_id") == t["transaction_id"] for i in items):
            return
        time.sleep(1)
    pytest.fail("event not dead-lettered")


def test_opensearch_and_worker_health():
    h = {"Authorization": f"Bearer {_token()}"}
    health = httpx.get(f"{API}/system/health", headers=h).json()
    assert health["opensearch"]["status"] == "healthy"
    assert health["kafka_worker"]["status"] == "healthy"
    assert health["redis"]["status"] == "healthy"


def test_sse_delivers_alert_from_worker():
    tok = _token()
    h = {"Authorization": f"Bearer {tok}"}
    seen = []
    with httpx.stream("GET", f"{API}/stream/alerts", params={"token": tok}, timeout=40) as s:
        httpx.post(f"{API}/transactions", json=_txn(), headers=h)
        start = time.time()
        for line in s.iter_lines():
            if line.startswith("data:") and "alert" in line:
                seen.append(json.loads(line[5:]))
                break
            if time.time() - start > 30:
                break
    assert seen
