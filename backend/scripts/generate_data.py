"""CLI: generate synthetic transactions to CSV or stream them to Kafka.

Examples
  python scripts/generate_data.py --rows 500 --out ../sample_data/transactions_sample.csv
  python scripts/generate_data.py --kafka localhost:29092 --rate 5 --fraud-ratio 0.05
All output is synthetic and labelled as such.
"""
import argparse
import csv
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.generator import TransactionGenerator  # noqa: E402


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--rows", type=int, default=500)
    p.add_argument("--fraud-ratio", type=float, default=0.05)
    p.add_argument("--out")
    p.add_argument("--kafka", help="bootstrap servers, e.g. localhost:29092")
    p.add_argument("--topic", default="transactions.raw")
    p.add_argument("--rate", type=float, default=5.0)
    a = p.parse_args()
    gen = TransactionGenerator(n_customers=300, fraud_ratio=a.fraud_ratio, seed=42)
    gen.rng.seed()
    if a.kafka:
        from confluent_kafka import Producer

        prod = Producer({"bootstrap.servers": a.kafka, "enable.idempotence": True})
        sent = 0
        try:
            while True:
                now = datetime.now(timezone.utc).replace(tzinfo=None)
                batch = gen.fraud(now) if gen.rng.random() < a.fraud_ratio else [gen.normal(now)]
                for t in batch:
                    t["timestamp"] = now.isoformat()
                    prod.produce(a.topic, key=t["account_id"].encode(), value=json.dumps(t).encode())
                    sent += 1
                prod.poll(0)
                if sent % 50 == 0:
                    print(f"sent {sent}")
                time.sleep(1 / a.rate)
        except KeyboardInterrupt:
            prod.flush(5)
        return
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    rows = gen.batch(a.rows, now - timedelta(hours=6), now)
    out = open(a.out, "w", newline="") if a.out else sys.stdout
    w = csv.DictWriter(out, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)


if __name__ == "__main__":
    main()
