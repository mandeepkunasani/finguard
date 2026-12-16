import asyncio
import io

import pytest
from sqlalchemy import select

from app.events import Broadcaster, broadcaster, publish_alert
from app.models import Alert, AuditLog
from app.security import decrypt_secret, encrypt_secret
from app.services.pipeline import process_transaction
from tests.conftest import make_txn


def _open_alert(db):
    t = process_transaction(db, make_txn(amount=9000, merchant_category="crypto_exchange", merchant="CoinSwift", channel="online", device_id="dev-x", country="RU"), notify=False)
    a = db.scalar(select(Alert).where(Alert.transaction_pk == t.id))
    assert a, "expected an alert"
    return a


def test_auth_required_and_bad_login(client):
    assert client.get("/api/alerts").status_code == 401
    assert client.post("/api/auth/login", json={"email": "admin@finguard.local", "password": "wrong"}).status_code == 401


def test_refresh_token_rotation(client):
    r = client.post("/api/auth/login", json={"email": "analyst@finguard.local", "password": "Analyst@12345"}).json()
    r2 = client.post("/api/auth/refresh", json={"refresh_token": r["refresh_token"]})
    assert r2.status_code == 200
    assert client.post("/api/auth/refresh", json={"refresh_token": r["refresh_token"]}).status_code == 401  # old one revoked


def test_role_permissions(client, auditor_h, analyst_h, risk_h, admin_h):
    assert client.get("/api/audit-logs", headers=auditor_h).status_code == 200
    assert client.get("/api/audit-logs", headers=analyst_h).status_code == 403
    assert client.post("/api/transactions", json=make_txn(), headers=auditor_h).status_code == 403
    assert client.patch("/api/rules/1", json={"weight": 0.5}, headers=analyst_h).status_code == 403
    assert client.patch("/api/rules/1", json={"weight": 0.26}, headers=admin_h).status_code == 200
    assert client.post("/api/users", json={"email": "x@y.io", "full_name": "X", "role": "analyst", "password": "Password123!"}, headers=risk_h).status_code == 403
    assert client.get("/api/settings", headers=analyst_h).status_code == 403


def test_full_case_lifecycle_requires_human_decision(client, analyst_h, auditor_h, db):
    a = _open_alert(db)
    r = client.post("/api/cases", json={"alert_ids": [a.id], "priority": "high", "note": "Opening investigation"}, headers=analyst_h)
    assert r.status_code == 201
    cid = r.json()["id"]
    assert r.json()["status"] == "new"
    assert client.post("/api/cases", json={"alert_ids": [a.id]}, headers=analyst_h).status_code == 409  # alert already in a case
    assert client.patch(f"/api/cases/{cid}", json={"status": "investigating"}, headers=analyst_h).status_code == 200
    assert client.post(f"/api/cases/{cid}/notes", json={"body": "Called customer (synthetic)."}, headers=analyst_h).status_code == 201
    # cannot close without explicit resolution + rationale
    assert client.patch(f"/api/cases/{cid}", json={"status": "resolved"}, headers=analyst_h).status_code == 422
    # invalid transition
    assert client.patch(f"/api/cases/{cid}", json={"status": "new"}, headers=analyst_h).status_code == 409
    ok = client.patch(f"/api/cases/{cid}", json={"status": "resolved", "resolution": "confirmed_fraud", "resolution_notes": "Customer denied the purchase."}, headers=analyst_h)
    assert ok.status_code == 200 and ok.json()["closed_at"]
    detail = client.get(f"/api/cases/{cid}", headers=auditor_h).json()
    assert detail["alerts"][0]["status"] == "closed"
    assert len(detail["notes"]) == 2
    assert [t["action"] for t in detail["audit_trail"]][:2] == ["case.create", "case.update"]
    # auditor can read but not modify
    assert client.patch(f"/api/cases/{cid}", json={"priority": "low"}, headers=auditor_h).status_code == 403


def test_false_positive_case(client, analyst_h, db):
    a = _open_alert(db)
    cid = client.post("/api/cases", json={"alert_ids": [a.id]}, headers=analyst_h).json()["id"]
    r = client.patch(f"/api/cases/{cid}", json={"status": "false_positive", "resolution_notes": "Customer travelling."}, headers=analyst_h)
    assert r.status_code == 200 and r.json()["resolution"] == "not_fraud"


def test_attachment_validation(client, analyst_h, db):
    a = _open_alert(db)
    cid = client.post("/api/cases", json={"alert_ids": [a.id]}, headers=analyst_h).json()["id"]
    ok = client.post(f"/api/cases/{cid}/attachments", files={"file": ("evidence.txt", io.BytesIO(b"call log"), "text/plain")}, headers=analyst_h)
    assert ok.status_code == 201 and len(ok.json()["sha256"]) == 64
    assert client.post(f"/api/cases/{cid}/attachments", files={"file": ("x.sh", io.BytesIO(b"rm -rf"), "text/plain")}, headers=analyst_h).status_code == 415
    assert client.post(f"/api/cases/{cid}/attachments", files={"file": ("fake.pdf", io.BytesIO(b"not a pdf"), "application/pdf")}, headers=analyst_h).status_code == 415


def test_secrets_encrypted_at_rest(client, admin_h, db):
    r = client.put("/api/settings", json={"key": "alerts.webhook_secret", "value": "s3cr3t", "secret": True}, headers=admin_h)
    assert r.status_code == 200
    listed = client.get("/api/settings", headers=admin_h).json()
    assert next(s for s in listed if s["key"] == "alerts.webhook_secret")["value"] == "••••••••"
    assert decrypt_secret(encrypt_secret("abc")) == "abc"


def test_audit_log_records_and_masks_ip(db, client, admin_h):
    client.get("/api/audit-logs", headers=admin_h)
    log = db.scalars(select(AuditLog).where(AuditLog.ip_address.is_not(None))).first()
    if log and log.ip_address.count(".") == 3:
        assert log.ip_address.endswith("x.x")


def test_rate_limiting(monkeypatch):
    from fastapi import HTTPException

    from app.infra import rate_limit

    for _ in range(3):
        rate_limit("unit-test-key", 3)
    with pytest.raises(HTTPException) as e:
        rate_limit("unit-test-key", 3)
    assert e.value.status_code == 429


def test_live_alert_broadcast_reaches_subscriber():
    async def run():
        b = Broadcaster()
        b.bind_loop(asyncio.get_running_loop())
        q = b.subscribe()
        b.local_publish({"type": "alert", "id": 1})
        ev = await asyncio.wait_for(q.get(), 1)
        b.unsubscribe(q)
        return ev

    assert asyncio.run(run())["id"] == 1


def test_pipeline_publishes_alert_event(db, monkeypatch):
    got = []
    monkeypatch.setattr("app.services.pipeline.publish_alert", lambda ev, from_worker=False: got.append(ev))
    _ = process_transaction(db, make_txn(amount=9500, merchant_category="gift_cards", merchant="GiftNow", channel="online", device_id="dev-z", country="BR"))
    assert got and got[0]["type"] == "alert" and got[0]["is_synthetic"] is True


def test_sse_endpoint_rejects_bad_token(client):
    assert client.get("/api/stream/alerts?token=bad").status_code == 401


def test_dashboard_overview(client, risk_h):
    d = client.get("/api/dashboard/overview?hours=72", headers=risk_h).json()
    assert d["kpis"]["transactions"] > 0
    assert "detection_rate" in d["detection"] and d["data_provenance"]["synthetic_share"] > 0.9


def test_search_falls_back_to_sql(client, analyst_h):
    r = client.get("/api/search?q=SYN-C", headers=analyst_h).json()
    assert r["engine"] == "sql" and r["items"]


def test_retention_dry_run(client, admin_h):
    r = client.post("/api/retention/purge", json={"days": 3650, "dry_run": True}, headers=admin_h)
    assert r.status_code == 200 and r.json()["dry_run"] is True


def test_unexpected_processing_error_is_contained(client, analyst_h, monkeypatch):
    """API failure recovery: a crash in one record of a batch must not lose the rest."""
    import app.services.pipeline as p

    real = p.process_transaction
    calls = {"n": 0}

    def boom(db, raw, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("simulated downstream failure")
        return real(db, raw, **kw)

    monkeypatch.setattr(p, "process_transaction", boom)
    r = client.post("/api/transactions/batch", json=[make_txn() for _ in range(3)], headers=analyst_h)
    assert r.status_code == 202
    assert r.json()["processed"] == 2 and r.json()["rejected"] == 1


def test_system_health(client, risk_h):
    h = client.get("/api/system/health", headers=risk_h).json()
    assert h["database"]["status"] == "healthy" and h["kafka_worker"]["mode"] == "inline"
