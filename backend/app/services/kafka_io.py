"""Kafka producer/consumer with retries, dead-letter topic, heartbeats and replay.

Topics
  transactions.raw  - incoming transaction events (key = account_id so per-account order is preserved)
  transactions.dlq  - events that failed validation or exhausted retries (payload + error headers)
"""
import json
import logging
import socket
import time
from typing import Callable

from sqlalchemy.orm import Session

from ..config import get_settings
from ..infra import get_value, set_value
from .pipeline import DuplicateTransaction, dead_letter, process_transaction
from .validation import TransactionValidationError

log = logging.getLogger("finguard.kafka")
settings = get_settings()
HEARTBEAT_KEY = "finguard:worker:heartbeat"
_producer = None


def producer():
    global _producer
    if _producer is None:
        from confluent_kafka import Producer

        _producer = Producer({"bootstrap.servers": settings.kafka_bootstrap, "enable.idempotence": True, "acks": "all", "linger.ms": 5, "client.id": "finguard-api"})
    return _producer


def publish(raw: dict, topic: str | None = None, headers: dict | None = None) -> None:
    p = producer()
    p.produce(topic or settings.kafka_topic_raw, key=str(raw.get("account_id", "")).encode(), value=json.dumps(raw, default=str).encode(),
              headers=[(k, str(v).encode()) for k, v in (headers or {}).items()])
    p.poll(0)


def flush(timeout: float = 5.0) -> None:
    if _producer is not None:
        _producer.flush(timeout)


def handle_message(db: Session, value: bytes, attempt_fn: Callable[[dict], None] | None = None, max_retries: int | None = None) -> str:
    """Process one Kafka message. Returns 'processed' | 'duplicate' | 'dead_letter'.

    Validation failures go straight to the DLQ (retrying won't fix bad data). Transient failures are
    retried with exponential backoff before dead-lettering.
    """
    max_retries = settings.kafka_max_retries if max_retries is None else max_retries
    try:
        raw = json.loads(value)
        if not isinstance(raw, dict):
            raise ValueError("event must be a JSON object")
    except Exception as e:
        dead_letter(db, {"raw": value.decode(errors="replace")[:5000]}, f"unparseable event: {e}", "kafka")
        _to_dlq_topic({"raw": value.decode(errors="replace")}, f"unparseable: {e}")
        return "dead_letter"
    fn = attempt_fn or (lambda r: process_transaction(db, r, source="kafka", from_worker=True))
    for attempt in range(1, max_retries + 1):
        try:
            fn(raw)
            return "processed"
        except DuplicateTransaction:
            return "duplicate"
        except TransactionValidationError as e:
            dead_letter(db, raw, str(e), "kafka")
            _to_dlq_topic(raw, str(e))
            return "dead_letter"
        except Exception as e:
            db.rollback()
            log.warning("attempt %d/%d failed: %s", attempt, max_retries, e)
            if attempt == max_retries:
                dead_letter(db, raw, f"retries exhausted: {e}", "kafka", attempts=attempt)
                _to_dlq_topic(raw, str(e))
                return "dead_letter"
            time.sleep(min(0.2 * 2 ** attempt, 3))
    return "dead_letter"


def _to_dlq_topic(raw: dict, error: str) -> None:
    if not settings.kafka_enabled:
        return
    try:
        publish(raw, settings.kafka_topic_dlq, headers={"error": error[:500]})
    except Exception as e:  # pragma: no cover
        log.error("could not publish to DLQ topic: %s", e)


def run_consumer(session_factory) -> None:  # pragma: no cover - needs a broker
    from confluent_kafka import Consumer, KafkaError, TopicPartition
    from confluent_kafka.admin import AdminClient, NewTopic

    admin = AdminClient({"bootstrap.servers": settings.kafka_bootstrap})
    for _ in range(30):
        try:
            existing = admin.list_topics(timeout=5).topics
            new = [NewTopic(t, num_partitions=3, replication_factor=1) for t in (settings.kafka_topic_raw, settings.kafka_topic_dlq) if t not in existing]
            if new:
                for f in admin.create_topics(new).values():
                    try:
                        f.result()
                    except Exception:
                        pass
            break
        except Exception as e:
            log.info("waiting for kafka: %s", e)
            time.sleep(2)

    c = Consumer({"bootstrap.servers": settings.kafka_bootstrap, "group.id": settings.kafka_group_id, "enable.auto.commit": False,
                  "auto.offset.reset": "earliest", "max.poll.interval.ms": 300000})
    c.subscribe([settings.kafka_topic_raw])
    stats = {"processed": 0, "duplicate": 0, "dead_letter": 0}
    last_beat = 0.0
    log.info("consumer started on %s", settings.kafka_topic_raw)
    while True:
        msg = c.poll(1.0)
        now = time.time()
        if now - last_beat > 5:
            lag = 0
            try:
                for tp in c.assignment():
                    lo, hi = c.get_watermark_offsets(tp, timeout=2)
                    pos = c.position([tp])[0].offset
                    lag += max(hi - (pos if pos >= 0 else lo), 0)
            except Exception:
                lag = None
            set_value(HEARTBEAT_KEY, {"host": socket.gethostname(), "ts": now, "lag": lag, **stats, "partitions": len(c.assignment())}, ttl=60)
            last_beat = now
        if msg is None:
            continue
        if msg.error():
            if msg.error().code() != KafkaError._PARTITION_EOF:
                log.error("kafka error: %s", msg.error())
            continue
        db = session_factory()
        try:
            outcome = handle_message(db, msg.value())
            stats[outcome] += 1
        finally:
            db.close()
        c.commit(message=msg, asynchronous=False)  # commit after processing -> at-least-once; dedupe makes it effectively-once


def worker_health() -> dict:
    hb = get_value(HEARTBEAT_KEY)
    if not settings.kafka_enabled:
        return {"mode": "inline", "status": "n/a", "detail": "KAFKA_ENABLED=false: transactions are scored inside the API process"}
    if not hb:
        return {"mode": "kafka", "status": "down", "detail": "No heartbeat from scoring worker in the last 60s"}
    age = time.time() - hb["ts"]
    return {"mode": "kafka", "status": "healthy" if age < 20 else "stale", "heartbeat_age_s": round(age, 1), **hb}
