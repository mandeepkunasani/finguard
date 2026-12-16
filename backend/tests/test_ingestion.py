import io
import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app.models import DeadLetter, Transaction
from app.services import kafka_io
from app.services.pipeline import DuplicateTransaction, process_transaction
from app.services.validation import TransactionValidationError, contains_pan, luhn_ok, validate_transaction
from tests.conftest import make_txn


def test_valid_transaction_parses():
    t = validate_transaction(make_txn(currency="usd", channel="POS"))
    assert t.currency == "USD" and t.channel == "pos"


@pytest.mark.parametrize("field,value", [("amount", -5), ("channel", "fax"), ("currency", "XYZ"), ("country", "USA"), ("payment_token", "abc")])
def test_invalid_fields_rejected(field, value):
    with pytest.raises(TransactionValidationError):
        validate_transaction(make_txn(**{field: value}))


def test_card_numbers_are_never_accepted():
    assert luhn_ok("4111111111111111")
    assert contains_pan("card 4111 1111 1111 1111")
    with pytest.raises(TransactionValidationError) as e:
        validate_transaction(make_txn(merchant="Shop 4111111111111111"))
    assert "card number" in str(e.value)


def test_duplicate_transactions_are_rejected(db):
    raw = make_txn()
    process_transaction(db, raw, notify=False)
    with pytest.raises(DuplicateTransaction):
        process_transaction(db, raw, notify=False)
    assert db.scalar(select(Transaction).where(Transaction.transaction_id == raw["transaction_id"])) is not None


def test_api_ingest_and_dead_letter(client, analyst_h):
    ok = client.post("/api/transactions", json=make_txn(), headers=analyst_h)
    assert ok.status_code == 202
    body = ok.json()["transaction"]
    assert 0 <= body["risk_score"] <= 1 and body["risk_category"] in ("low", "medium", "high", "critical")
    bad = client.post("/api/transactions", json=make_txn(amount=0), headers=analyst_h)
    assert bad.status_code == 422
    dlq = client.get("/api/dead-letters", headers=analyst_h).json()
    assert dlq["pending"] >= 1


def test_duplicate_via_api_returns_409(client, analyst_h):
    t = make_txn()
    assert client.post("/api/transactions", json=t, headers=analyst_h).status_code == 202
    assert client.post("/api/transactions", json=t, headers=analyst_h).status_code == 409


def test_csv_upload(client, analyst_h):
    rows = [make_txn() for _ in range(5)] + [make_txn(amount="not-a-number")]
    header = list(rows[0].keys())
    csv = ",".join(header) + "\n" + "\n".join(",".join(str(r[h]) for h in header) for r in rows)
    r = client.post("/api/transactions/upload", files={"file": ("tx.csv", io.BytesIO(csv.encode()), "text/csv")}, headers=analyst_h)
    assert r.status_code == 202, r.text
    assert r.json()["processed"] == 5 and r.json()["rejected"] == 1


def test_upload_rejects_non_csv(client, analyst_h):
    r = client.post("/api/transactions/upload", files={"file": ("x.exe", io.BytesIO(b"MZ"), "application/octet-stream")}, headers=analyst_h)
    assert r.status_code == 415


def test_synthetic_generation_endpoint(client, analyst_h):
    r = client.post("/api/transactions/generate", json={"count": 60, "fraud_ratio": 0.2, "hours": 1}, headers=analyst_h)
    assert r.status_code == 202 and r.json()["synthetic"] is True
    assert r.json()["processed"] > 0


# ---- Kafka message handling (broker-independent unit tests of the consumer logic) ----

def test_kafka_message_processed(db):
    raw = make_txn()
    assert kafka_io.handle_message(db, json.dumps(raw).encode()) == "processed"
    assert kafka_io.handle_message(db, json.dumps(raw).encode()) == "duplicate"


def test_kafka_bad_json_goes_to_dlq(db):
    before = db.query(DeadLetter).count()
    assert kafka_io.handle_message(db, b"{not json") == "dead_letter"
    assert db.query(DeadLetter).count() == before + 1


def test_kafka_validation_error_goes_to_dlq_without_retry(db):
    calls = {"n": 0}
    raw = make_txn(channel="carrier-pigeon")

    def attempt(r):
        calls["n"] += 1
        validate_transaction(r)

    assert kafka_io.handle_message(db, json.dumps(raw).encode(), attempt_fn=attempt) == "dead_letter"
    assert calls["n"] == 1


def test_kafka_transient_failure_retries_then_recovers(db, monkeypatch):
    monkeypatch.setattr(kafka_io.time, "sleep", lambda s: None)
    calls = {"n": 0}
    raw = make_txn()

    def flaky(r):
        calls["n"] += 1
        if calls["n"] < 3:
            raise ConnectionError("db blip")
        process_transaction(db, r, notify=False)

    assert kafka_io.handle_message(db, json.dumps(raw).encode(), attempt_fn=flaky, max_retries=3) == "processed"
    assert calls["n"] == 3


def test_kafka_retries_exhausted_dead_letters(db, monkeypatch):
    monkeypatch.setattr(kafka_io.time, "sleep", lambda s: None)

    def always_fail(r):
        raise TimeoutError("downstream timeout")

    assert kafka_io.handle_message(db, json.dumps(make_txn()).encode(), attempt_fn=always_fail, max_retries=2) == "dead_letter"
    dl = db.scalars(select(DeadLetter).order_by(DeadLetter.id.desc())).first()
    assert "retries exhausted" in dl.error and dl.attempts == 2


def test_dead_letter_replay_with_patch(client, admin_h, db):
    raw = make_txn(currency="XYZ")
    assert client.post("/api/transactions", json=raw, headers=admin_h).status_code == 422
    dl = db.scalars(select(DeadLetter).order_by(DeadLetter.id.desc())).first()
    r = client.post("/api/replay", json={"dead_letter_ids": [dl.id], "patch": {"currency": "USD"}}, headers=admin_h)
    assert r.status_code == 200 and r.json()["processed"] == 1
    assert client.get(f"/api/transactions/{raw['transaction_id']}", headers=admin_h).status_code == 200
