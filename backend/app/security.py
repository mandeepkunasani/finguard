"""Authentication, RBAC, secret encryption and audit helpers."""
import base64
import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import bcrypt
from cryptography.fernet import Fernet
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db
from .models import AuditLog, RefreshToken, User

settings = get_settings()
bearer = HTTPBearer(auto_error=False)

ROLES = ("admin", "analyst", "risk_manager", "auditor")


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=12)).decode()


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode(), hashed.encode())
    except ValueError:
        return False


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_access_token(user: User) -> str:
    payload = {"sub": str(user.id), "role": user.role, "type": "access", "exp": _now() + timedelta(minutes=settings.access_token_minutes)}
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def create_refresh_token(db: Session, user: User) -> str:
    jti = uuid.uuid4().hex
    exp = _now() + timedelta(days=settings.refresh_token_days)
    db.add(RefreshToken(user_id=user.id, jti=jti, expires_at=exp.replace(tzinfo=None)))
    db.commit()
    return jwt.encode({"sub": str(user.id), "jti": jti, "type": "refresh", "exp": exp}, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_token(token: str, expected_type: str) -> dict:
    try:
        data = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except JWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")
    if data.get("type") != expected_type:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong token type")
    return data


def user_from_token(db: Session, token: str) -> User:
    data = decode_token(token, "access")
    user = db.get(User, int(data["sub"]))
    if not user or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User inactive or missing")
    return user


def get_current_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> User:
    if not creds:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    return user_from_token(db, creds.credentials)


def require_roles(*roles: str):
    def dep(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires role: {', '.join(roles)}")
        return user

    return dep


# Role groups used by routes
ANY_ROLE = require_roles(*ROLES)
INVESTIGATORS = require_roles("admin", "analyst")
RISK_VIEW = require_roles("admin", "analyst", "risk_manager", "auditor")
MODEL_ADMIN = require_roles("admin", "risk_manager")
ADMIN = require_roles("admin")
AUDIT_VIEW = require_roles("admin", "auditor")


def _fernet() -> Fernet:
    key = settings.fernet_key
    if not key:
        # Derive a stable dev key from the JWT secret so local runs work; production must set FERNET_KEY.
        key = base64.urlsafe_b64encode(hashlib.sha256(settings.jwt_secret.encode()).digest()).decode()
    return Fernet(key.encode())


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt_secret(value: str) -> str:
    return _fernet().decrypt(value.encode()).decode()


def mask_ip(ip: str | None) -> str | None:
    if not ip:
        return ip
    parts = ip.split(".")
    return ".".join(parts[:2] + ["x", "x"]) if len(parts) == 4 else ip[:6] + "…"


def audit(db: Session, user: User | None, action: str, entity_type: str | None = None, entity_id=None, details: dict | None = None, request: Request | None = None, commit: bool = True):
    ip = request.client.host if request and request.client else None
    db.add(AuditLog(user_id=user.id if user else None, action=action, entity_type=entity_type, entity_id=str(entity_id) if entity_id is not None else None, details=details, ip_address=mask_ip(ip)))
    if commit:
        db.commit()
