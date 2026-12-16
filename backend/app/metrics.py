from prometheus_client import Counter, Gauge, Histogram

TXN_PROCESSED = Counter("finguard_transactions_processed_total", "Transactions scored", ["source", "category"])
TXN_REJECTED = Counter("finguard_transactions_rejected_total", "Transactions rejected", ["reason"])
ALERTS_CREATED = Counter("finguard_alerts_created_total", "Alerts raised", ["category"])
PROCESS_LATENCY = Histogram("finguard_processing_seconds", "End-to-end scoring latency", buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5))
SSE_CLIENTS = Gauge("finguard_sse_clients", "Connected live-alert clients")
