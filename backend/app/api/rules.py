from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Rule, User
from ..security import ADMIN, RISK_VIEW, audit
from ..services.pipeline import get_scoring_config
from ..services.rules_engine import RULE_TYPES

router = APIRouter(tags=["rules & scoring"])


def rule_out(r: Rule) -> dict:
    return {"id": r.id, "code": r.code, "name": r.name, "description": r.description, "rule_type": r.rule_type, "params": r.params,
            "weight": r.weight, "enabled": r.enabled, "updated_at": r.updated_at.isoformat() if r.updated_at else None}


class RuleIn(BaseModel):
    code: str = Field(pattern=r"^[A-Z0-9_]{2,32}$")
    name: str = Field(min_length=3, max_length=255)
    description: str = ""
    rule_type: str
    params: dict = {}
    weight: float = Field(0.3, ge=0, le=1)
    enabled: bool = True


class RulePatch(BaseModel):
    name: str | None = None
    description: str | None = None
    params: dict | None = None
    weight: float | None = Field(default=None, ge=0, le=1)
    enabled: bool | None = None


class ScoringIn(BaseModel):
    w_ml: float = Field(ge=0, le=1)
    w_rules: float = Field(ge=0, le=1)
    w_anomaly: float = Field(ge=0, le=1)
    medium_threshold: float = Field(ge=0, le=1)
    high_threshold: float = Field(ge=0, le=1)
    critical_threshold: float = Field(ge=0, le=1)
    alert_min_category: str = Field(pattern="^(medium|high|critical)$")

    @model_validator(mode="after")
    def _order(self):
        if not self.medium_threshold < self.high_threshold < self.critical_threshold:
            raise ValueError("thresholds must satisfy medium < high < critical")
        if self.w_ml + self.w_rules + self.w_anomaly <= 0:
            raise ValueError("at least one weight must be positive")
        return self


def _check_params(rule_type: str, params: dict):
    if rule_type not in RULE_TYPES:
        raise HTTPException(422, f"rule_type must be one of {sorted(RULE_TYPES)}")
    for k, v in params.items():
        if not isinstance(v, (int, float, bool, str, list)):
            raise HTTPException(422, f"param {k} has unsupported type")


@router.get("/rules")
def list_rules(db: Session = Depends(get_db), user: User = Depends(RISK_VIEW)):
    return {"rule_types": sorted(RULE_TYPES), "items": [rule_out(r) for r in db.scalars(select(Rule).order_by(Rule.code))]}


@router.post("/rules", status_code=201)
def create_rule(body: RuleIn, request: Request, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    _check_params(body.rule_type, body.params)
    if db.scalar(select(Rule).where(Rule.code == body.code)):
        raise HTTPException(409, "Rule code exists")
    r = Rule(**body.model_dump(), updated_by=user.id)
    db.add(r)
    db.commit()
    audit(db, user, "rule.create", "rule", r.code, body.model_dump(), request)
    return rule_out(r)


@router.patch("/rules/{rule_id}")
def update_rule(rule_id: int, body: RulePatch, request: Request, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    r = db.get(Rule, rule_id)
    if not r:
        raise HTTPException(404, "Rule not found")
    changes = body.model_dump(exclude_none=True)
    if "params" in changes:
        _check_params(r.rule_type, changes["params"])
    before = rule_out(r)
    for k, v in changes.items():
        setattr(r, k, v)
    r.updated_by = user.id
    db.commit()
    audit(db, user, "rule.update", "rule", r.code, {"before": {k: before[k] for k in changes}, "after": changes}, request)
    return rule_out(r)


@router.get("/scoring-config")
def get_cfg(db: Session = Depends(get_db), user: User = Depends(RISK_VIEW)):
    c = get_scoring_config(db)
    return {k: getattr(c, k) for k in ScoringIn.model_fields} | {"formula": "score = max( (w_ml·p_ml + w_rules·rule + w_anomaly·anomaly) / Σw_used , 0.9·rule )"}


@router.put("/scoring-config")
def put_cfg(body: ScoringIn, request: Request, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    c = get_scoring_config(db)
    for k, v in body.model_dump().items():
        setattr(c, k, v)
    db.commit()
    audit(db, user, "scoring.update", "scoring_config", c.id, body.model_dump(), request)
    return get_cfg(db, user)
