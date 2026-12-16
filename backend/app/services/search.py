"""Investigation search. Uses OpenSearch when OPENSEARCH_URL is set; otherwise falls back to SQL.

Indexing is best-effort: a search-cluster outage never blocks transaction scoring.
"""
import logging

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Transaction

log = logging.getLogger("finguard.search")
settings = get_settings()
_client = None
_checked = False


def client():
    global _client, _checked
    if _checked:
        return _client
    _checked = True
    if not settings.opensearch_url:
        return None
    try:
        from opensearchpy import OpenSearch

        c = OpenSearch(settings.opensearch_url, timeout=3, verify_certs=False)
        c.info()
        idx = f"{settings.opensearch_index_prefix}-transactions"
        if not c.indices.exists(index=idx):
            c.indices.create(index=idx, body={"mappings": {"properties": {
                "transaction_id": {"type": "keyword"}, "customer_id": {"type": "keyword"}, "account_id": {"type": "keyword"},
                "merchant": {"type": "text", "fields": {"raw": {"type": "keyword"}}}, "merchant_category": {"type": "keyword"},
                "amount": {"type": "double"}, "timestamp": {"type": "date"}, "risk_score": {"type": "double"},
                "risk_category": {"type": "keyword"}, "country": {"type": "keyword"}, "channel": {"type": "keyword"},
                "reasons": {"type": "text"}, "id": {"type": "long"}}}})
        _client = c
    except Exception as e:  # pragma: no cover
        log.warning("OpenSearch unavailable (%s); using SQL search", e)
        _client = None
    return _client


def index_transaction(t: Transaction) -> None:
    c = client()
    if c is None:
        return
    try:  # pragma: no cover
        c.index(index=f"{settings.opensearch_index_prefix}-transactions", id=t.transaction_id, body={
            "id": t.id, "transaction_id": t.transaction_id, "customer_id": t.customer_id, "account_id": t.account_id,
            "merchant": t.merchant, "merchant_category": t.merchant_category, "amount": t.amount, "timestamp": t.timestamp.isoformat(),
            "risk_score": t.risk_score, "risk_category": t.risk_category, "country": t.country, "channel": t.channel,
            "reasons": " ".join(r.get("detail", "") for r in (t.reasons or [])),
        })
    except Exception as e:
        log.warning("index failed: %s", e)


def search_transactions(db: Session, q: str, limit: int = 50) -> tuple[list[int], str]:
    c = client()
    if c is not None:
        try:  # pragma: no cover
            res = c.search(index=f"{settings.opensearch_index_prefix}-transactions", body={
                "size": limit, "query": {"multi_match": {"query": q, "fields": ["transaction_id^4", "customer_id^4", "account_id^3", "merchant^2", "reasons", "country"], "fuzziness": "AUTO" if len(q) > 4 else 0}},
                "sort": [{"_score": "desc"}, {"timestamp": "desc"}]})
            return [h["_source"]["id"] for h in res["hits"]["hits"]], "opensearch"
        except Exception as e:
            log.warning("opensearch query failed, falling back: %s", e)
    like = f"%{q}%"
    ids = db.scalars(select(Transaction.id).where(or_(Transaction.transaction_id.ilike(like), Transaction.customer_id.ilike(like), Transaction.account_id.ilike(like), Transaction.merchant.ilike(like))).order_by(Transaction.timestamp.desc()).limit(limit)).all()
    return list(ids), "sql"
