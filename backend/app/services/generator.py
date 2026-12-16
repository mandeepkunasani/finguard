"""Synthetic transaction generator with configurable fraud scenarios.

ALL data produced here is synthetic: customer IDs, accounts, devices, IPs and payment tokens are
random identifiers. Every record carries `is_synthetic=True` and, for fraud scenarios, a ground-truth
`label=True` plus the `scenario` name so models can be evaluated honestly.
"""
import random
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

CITIES = {
    "US": [("New York", 40.71, -74.0), ("Chicago", 41.88, -87.63), ("Austin", 30.27, -97.74)],
    "GB": [("London", 51.5, -0.12), ("Manchester", 53.48, -2.24)],
    "IN": [("Chennai", 13.08, 80.27), ("Bengaluru", 12.97, 77.59), ("Mumbai", 19.07, 72.87)],
    "DE": [("Berlin", 52.52, 13.4)],
    "SG": [("Singapore", 1.35, 103.82)],
    "NG": [("Lagos", 6.52, 3.37)],
    "RU": [("Moscow", 55.75, 37.62)],
    "BR": [("São Paulo", -23.55, -46.63)],
}
HOME_COUNTRIES = ["US", "GB", "IN", "DE", "SG"]
CURRENCY = {"US": "USD", "GB": "GBP", "IN": "INR", "DE": "EUR", "SG": "SGD"}
MERCHANTS = {
    "grocery": ["FreshMart", "GreenBasket", "DailyGrocer"],
    "fuel": ["QuickFuel", "RoadStar Gas"],
    "restaurant": ["Spice Route", "Bella Pasta", "Sushi Go"],
    "utilities": ["CityPower", "AquaWorks"],
    "pharmacy": ["MediPlus", "CareChem"],
    "retail": ["UrbanWear", "HomeNest", "BookBarn"],
    "travel": ["SkyJet Air", "StayWell Hotels"],
    "electronics": ["VoltTech", "GadgetHub"],
    "digital_goods": ["AppVault", "StreamBox"],
    "gift_cards": ["GiftNow", "CardBazaar"],
    "crypto_exchange": ["CoinSwift", "BitHarbor"],
    "money_transfer": ["SendFast", "WireEasy"],
    "gambling": ["LuckySpin Casino"],
}
NORMAL_CATS = ["grocery", "fuel", "restaurant", "utilities", "pharmacy", "retail", "travel", "electronics", "digital_goods"]
NORMAL_WEIGHTS = [25, 10, 18, 5, 6, 16, 3, 5, 12]
SCENARIOS = ["high_value", "rapid_repeat", "unusual_time", "account_takeover", "card_testing", "merchant_anomaly"]


@dataclass
class Customer:
    customer_id: str
    account_id: str
    country: str
    city: tuple
    devices: list[str]
    ip_prefix: str
    mean_amount: float
    active_hours: tuple[int, int]
    channels: list[str]
    token: str
    favourite_merchants: list[tuple[str, str]] = field(default_factory=list)


def _rand_ip(prefix: str, rng: random.Random) -> str:
    return f"{prefix}.{rng.randint(1, 254)}.{rng.randint(1, 254)}"


def make_customers(n: int, rng: random.Random) -> list[Customer]:
    out = []
    for i in range(n):
        c = rng.choice(HOME_COUNTRIES)
        favs = []
        for _ in range(rng.randint(4, 8)):
            cat = rng.choices(NORMAL_CATS, NORMAL_WEIGHTS)[0]
            favs.append((rng.choice(MERCHANTS[cat]), cat))
        start = rng.randint(6, 10)
        out.append(Customer(
            customer_id=f"SYN-C{i:05d}",
            account_id=f"SYN-A{i:05d}",
            country=c,
            city=rng.choice(CITIES[c]),
            devices=[f"dev-{uuid.UUID(int=rng.getrandbits(128)).hex[:10]}" for _ in range(rng.randint(1, 2))],
            ip_prefix=f"{rng.randint(11, 200)}.{rng.randint(0, 255)}",
            mean_amount=round(rng.lognormvariate(3.6, 0.6), 2),
            active_hours=(start, min(23, start + rng.randint(10, 14))),
            channels=rng.sample(["online", "pos", "mobile", "atm"], k=rng.randint(2, 3)),
            token=f"tok_syn_{uuid.UUID(int=rng.getrandbits(128)).hex[:16]}",
            favourite_merchants=favs,
        ))
    return out


class TransactionGenerator:
    def __init__(self, n_customers: int = 300, fraud_ratio: float = 0.02, seed: int | None = 42, scenarios: list[str] | None = None):
        self.rng = random.Random(seed)
        self.customers = make_customers(n_customers, self.rng)
        self.fraud_ratio = fraud_ratio
        self.scenarios = [s for s in (scenarios or SCENARIOS) if s in SCENARIOS] or SCENARIOS
        self._seq = 0

    def _id(self) -> str:
        self._seq += 1
        return f"SYN-T{uuid.UUID(int=self.rng.getrandbits(128)).hex[:20]}"

    def _base(self, c: Customer, ts: datetime) -> dict:
        merchant, cat = self.rng.choice(c.favourite_merchants) if self.rng.random() < 0.85 else (lambda k: (self.rng.choice(MERCHANTS[k]), k))(self.rng.choices(NORMAL_CATS, NORMAL_WEIGHTS)[0])
        amt = max(1.0, round(self.rng.lognormvariate(0, 0.55) * c.mean_amount, 2))
        city = c.city
        return {
            "transaction_id": self._id(),
            "customer_id": c.customer_id,
            "account_id": c.account_id,
            "amount": amt,
            "currency": CURRENCY[c.country],
            "timestamp": ts.isoformat(),
            "merchant": merchant,
            "merchant_category": cat,
            "channel": self.rng.choice(c.channels),
            "device_id": self.rng.choice(c.devices),
            "ip_address": _rand_ip(c.ip_prefix, self.rng),
            "country": c.country,
            "city": city[0],
            "latitude": round(city[1] + self.rng.uniform(-0.05, 0.05), 4),
            "longitude": round(city[2] + self.rng.uniform(-0.05, 0.05), 4),
            "status": "approved" if self.rng.random() > 0.01 else "declined",
            "payment_token": c.token,
            "is_synthetic": True,
            "label": False,
            "scenario": None,
        }

    def normal(self, ts: datetime, c: Customer | None = None) -> dict:
        c = c or self.rng.choice(self.customers)
        lo, hi = c.active_hours
        if not lo <= ts.hour <= hi and self.rng.random() < 0.8:
            ts = ts.replace(hour=self.rng.randint(lo, hi))
        t = self._base(c, ts)
        # Benign-but-unusual behaviour so models face realistic false-positive pressure
        r = self.rng.random()
        if r < 0.02:  # legitimate travel: new country + sometimes new device
            foreign = self.rng.choice([k for k in CITIES if k != c.country])
            city = self.rng.choice(CITIES[foreign])
            t.update(country=foreign, city=city[0], latitude=city[1], longitude=city[2], merchant_category="travel", merchant=self.rng.choice(MERCHANTS["travel"]))
            if self.rng.random() < 0.5:
                t["device_id"] = f"dev-{uuid.UUID(int=self.rng.getrandbits(128)).hex[:10]}"
        elif r < 0.035:  # occasional big-ticket purchase
            t["amount"] = round(c.mean_amount * self.rng.uniform(8, 25), 2)
            t["merchant_category"] = "electronics"
            t["merchant"] = self.rng.choice(MERCHANTS["electronics"])
        elif r < 0.045:  # late-night online shopping
            t["timestamp"] = ts.replace(hour=self.rng.randint(0, 4)).isoformat()
            t["channel"] = "online"
        return t

    def fraud(self, ts: datetime, scenario: str | None = None) -> list[dict]:
        c = self.rng.choice(self.customers)
        s = scenario or self.rng.choice(self.scenarios)
        out: list[dict] = []

        def mark(t: dict) -> dict:
            t["label"] = True
            t["scenario"] = s
            return t

        if s == "high_value":
            t = self._base(c, ts)
            t["amount"] = round(c.mean_amount * self.rng.uniform(15, 60), 2)
            t["merchant_category"] = self.rng.choice(["electronics", "travel", "money_transfer"])
            t["merchant"] = self.rng.choice(MERCHANTS[t["merchant_category"]])
            out.append(mark(t))
        elif s == "rapid_repeat":
            for k in range(self.rng.randint(6, 10)):
                t = self._base(c, ts + timedelta(seconds=40 * k + self.rng.randint(0, 20)))
                t["channel"] = "online"
                t["amount"] = round(c.mean_amount * self.rng.uniform(1.5, 4), 2)
                t["merchant_category"] = "digital_goods"
                t["merchant"] = self.rng.choice(MERCHANTS["digital_goods"])
                out.append(mark(t))
        elif s == "unusual_time":
            t = self._base(c, ts.replace(hour=self.rng.randint(1, 4)))
            t["amount"] = round(c.mean_amount * self.rng.uniform(5, 15), 2)
            out.append(mark(t))
        elif s == "account_takeover":
            foreign = self.rng.choice([k for k in CITIES if k != c.country])
            city = self.rng.choice(CITIES[foreign])
            for k in range(self.rng.randint(1, 3)):
                t = self._base(c, ts + timedelta(minutes=5 * k))
                t.update(device_id=f"dev-{uuid.UUID(int=self.rng.getrandbits(128)).hex[:10]}", country=foreign, city=city[0], latitude=city[1], longitude=city[2], ip_address=_rand_ip(f"{self.rng.randint(201, 250)}.{self.rng.randint(0, 255)}", self.rng), channel="online")
                t["amount"] = round(c.mean_amount * self.rng.uniform(8, 30), 2)
                t["merchant_category"] = self.rng.choice(["electronics", "gift_cards", "money_transfer"])
                t["merchant"] = self.rng.choice(MERCHANTS[t["merchant_category"]])
                out.append(mark(t))
        elif s == "card_testing":
            for k in range(self.rng.randint(3, 6)):
                t = self._base(c, ts + timedelta(seconds=30 * k))
                t.update(amount=round(self.rng.uniform(0.5, 2.5), 2), channel="online", status="failed" if self.rng.random() < 0.6 else "approved", merchant_category="digital_goods", merchant=self.rng.choice(MERCHANTS["digital_goods"]))
                out.append(mark(t))
            t = self._base(c, ts + timedelta(minutes=5))
            t.update(amount=round(self.rng.uniform(400, 2500), 2), channel="online", merchant_category="electronics", merchant=self.rng.choice(MERCHANTS["electronics"]))
            out.append(mark(t))
        elif s == "merchant_anomaly":
            cat = self.rng.choice(["gift_cards", "crypto_exchange", "gambling"])
            t = self._base(c, ts)
            t.update(merchant_category=cat, merchant=self.rng.choice(MERCHANTS[cat]), amount=round(c.mean_amount * self.rng.uniform(6, 20), 2), channel="online")
            out.append(mark(t))
        return out

    def batch(self, n: int, start: datetime, end: datetime) -> list[dict]:
        """Approximately n transactions spread across [start, end], with fraud bursts mixed in."""
        span = (end - start).total_seconds()
        out: list[dict] = []
        while len(out) < n:
            ts = start + timedelta(seconds=self.rng.uniform(0, span))
            if self.rng.random() < self.fraud_ratio:
                out.extend(self.fraud(ts))
            else:
                out.append(self.normal(ts))
        end_iso = end.isoformat()
        for t in out:
            if t["timestamp"] > end_iso:
                t["timestamp"] = end_iso
        out.sort(key=lambda t: t["timestamp"])
        return out
