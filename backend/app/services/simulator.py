"""Live synthetic transaction stream for demos. Publishes to Kafka when enabled, else scores inline."""
import asyncio
import logging
from datetime import datetime, timezone

from ..config import get_settings
from ..db import SessionLocal
from .generator import TransactionGenerator
from .pipeline import ingest_many

log = logging.getLogger("finguard.simulator")
settings = get_settings()


class Simulator:
    def __init__(self):
        self.task: asyncio.Task | None = None
        self.rate = 2.0
        self.fraud_ratio = 0.05
        self.sent = 0
        self.started_at: datetime | None = None
        self.gen: TransactionGenerator | None = None

    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    def status(self) -> dict:
        return {"running": self.running, "rate_per_sec": self.rate, "fraud_ratio": self.fraud_ratio, "sent": self.sent,
                "started_at": self.started_at.isoformat() if self.started_at else None, "target": "kafka" if settings.kafka_enabled else "inline", "synthetic": True}

    def start(self, rate: float, fraud_ratio: float):
        self.stop()
        self.rate, self.fraud_ratio, self.sent = rate, fraud_ratio, 0
        # Reuse the seeded customer population so accounts have history
        self.gen = TransactionGenerator(n_customers=300, fraud_ratio=fraud_ratio, seed=42)
        self.gen.rng.seed()
        self.started_at = datetime.now(timezone.utc)
        self.task = asyncio.create_task(self._run())

    def stop(self):
        if self.task and not self.task.done():
            self.task.cancel()
        self.task = None

    async def _run(self):
        loop = asyncio.get_running_loop()
        try:
            while True:
                now = datetime.now(timezone.utc).replace(tzinfo=None)
                batch = self.gen.fraud(now) if self.gen.rng.random() < self.fraud_ratio else [self.gen.normal(now)]
                for t in batch:
                    t["timestamp"] = now.isoformat()
                await loop.run_in_executor(None, self._send, batch)
                self.sent += len(batch)
                await asyncio.sleep(1.0 / max(self.rate, 0.1))
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("simulator crashed")

    def _send(self, batch: list[dict]):
        if settings.kafka_enabled:
            from .kafka_io import publish

            for t in batch:
                publish(t, headers={"producer": "simulator"})
        else:
            db = SessionLocal()
            try:
                ingest_many(db, batch, source="simulator")
            finally:
                db.close()


simulator = Simulator()
