"""Transaction schema validation, PAN detection and normalisation."""
import re
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator

CHANNELS = {"online", "pos", "atm", "mobile"}
STATUSES = {"approved", "declined", "failed", "pending"}
CURRENCIES = {"USD", "EUR", "GBP", "INR", "JPY", "AUD", "CAD", "SGD"}
_DIGITS = re.compile(r"(?:\d[ -]?){13,19}")


def luhn_ok(num: str) -> bool:
    digits = [int(c) for c in num if c.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def contains_pan(value: Any) -> bool:
    """True when a string looks like a real card number (13-19 digits passing Luhn)."""
    if not isinstance(value, str):
        return False
    return any(luhn_ok(m.group(0)) for m in _DIGITS.finditer(value))


class TransactionIn(BaseModel):
    transaction_id: str = Field(min_length=3, max_length=64)
    customer_id: str = Field(min_length=1, max_length=64)
    account_id: str = Field(min_length=1, max_length=64)
    amount: float = Field(gt=0, lt=10_000_000)
    currency: str = "USD"
    timestamp: datetime
    merchant: str = Field(min_length=1, max_length=255)
    merchant_category: str = "other"
    channel: str
    device_id: str | None = None
    ip_address: str | None = None
    country: str | None = None
    city: str | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    status: str = "approved"
    payment_token: str | None = None
    is_synthetic: bool = True
    label: bool | None = None
    scenario: str | None = None

    @field_validator("currency")
    @classmethod
    def _cur(cls, v: str) -> str:
        v = v.upper()
        if v not in CURRENCIES:
            raise ValueError(f"unsupported currency {v}")
        return v

    @field_validator("channel")
    @classmethod
    def _chan(cls, v: str) -> str:
        v = v.lower()
        if v not in CHANNELS:
            raise ValueError(f"channel must be one of {sorted(CHANNELS)}")
        return v

    @field_validator("status")
    @classmethod
    def _status(cls, v: str) -> str:
        v = v.lower()
        if v not in STATUSES:
            raise ValueError(f"status must be one of {sorted(STATUSES)}")
        return v

    @field_validator("country")
    @classmethod
    def _country(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        if len(v) != 2 or not v.isalpha():
            raise ValueError("country must be ISO-3166 alpha-2")
        return v.upper()

    @field_validator("payment_token")
    @classmethod
    def _token(cls, v: str | None) -> str | None:
        if v is None:
            return v
        if not v.startswith("tok_"):
            raise ValueError("payment_token must be a synthetic token starting with 'tok_' (never a card number)")
        return v

    @field_validator("timestamp")
    @classmethod
    def _ts(cls, v: datetime) -> datetime:
        if v.tzinfo is not None:
            v = v.astimezone(timezone.utc).replace(tzinfo=None)
        return v


class TransactionValidationError(Exception):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


def validate_transaction(raw: dict) -> TransactionIn:
    pan_fields = [k for k, v in raw.items() if contains_pan(v)]
    if pan_fields:
        raise TransactionValidationError([f"field '{k}' appears to contain a card number; FinGuard never stores PANs" for k in pan_fields])
    try:
        return TransactionIn(**raw)
    except ValidationError as e:
        raise TransactionValidationError([f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors()])
