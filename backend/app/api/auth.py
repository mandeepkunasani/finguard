from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..infra import client_key, rate_limit
from ..models import RefreshToken, User
from ..security import (ADMIN, ROLES, audit, create_access_token, create_refresh_token, decode_token, get_current_user, hash_password,
                        verify_password)
from ..config import get_settings

router = APIRouter(prefix="/auth", tags=["auth"])
settings = get_settings()


EMAIL_RE = r"^[^@\s]+@[^@\s]+\.[A-Za-z0-9-]+$"


class LoginIn(BaseModel):
    email: str = Field(pattern=EMAIL_RE, max_length=255)
    password: str


class RefreshIn(BaseModel):
    refresh_token: str | None = None


class UserOut(BaseModel):
    id: int
    email: str
    full_name: str
    role: str
    is_active: bool

    model_config = {"from_attributes": True}


class UserCreate(BaseModel):
    email: str = Field(pattern=EMAIL_RE, max_length=255)
    full_name: str = Field(min_length=2, max_length=255)
    role: str
    password: str = Field(min_length=10)


class UserUpdate(BaseModel):
    full_name: str | None = None
    role: str | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=10)


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    rate_limit(f"login:{client_key(request)}", settings.auth_rate_limit_per_minute)
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if not user or not user.is_active or not verify_password(body.password, user.hashed_password):
        audit(db, None, "auth.login_failed", "user", None, {"email": body.email}, request)
        raise HTTPException(401, "Invalid email or password")
    audit(db, user, "auth.login", "user", user.id, None, request)
    return {"access_token": create_access_token(user), "refresh_token": create_refresh_token(db, user), "token_type": "bearer"}


@router.post("/refresh")
def refresh(body: RefreshIn, db: Session = Depends(get_db)):
    if not body.refresh_token:
        raise HTTPException(401, "Missing refresh token")
    data = decode_token(body.refresh_token, "refresh")
    rt = db.scalar(select(RefreshToken).where(RefreshToken.jti == data["jti"]))
    if not rt or rt.revoked or rt.expires_at < datetime.now(timezone.utc).replace(tzinfo=None):
        raise HTTPException(401, "Refresh token revoked or expired")
    user = db.get(User, rt.user_id)
    if not user or not user.is_active:
        raise HTTPException(401, "User inactive")
    rt.revoked = True  # rotate
    db.commit()
    return {"access_token": create_access_token(user), "refresh_token": create_refresh_token(db, user), "token_type": "bearer"}


@router.post("/logout")
def logout(body: RefreshIn, db: Session = Depends(get_db)):
    if body.refresh_token:
        try:
            data = decode_token(body.refresh_token, "refresh")
            rt = db.scalar(select(RefreshToken).where(RefreshToken.jti == data["jti"]))
            if rt:
                rt.revoked = True
                db.commit()
        except HTTPException:
            pass
    return {"ok": True}


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user


users = APIRouter(prefix="/users", tags=["users"])


@users.get("", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.role not in ("admin", "analyst", "risk_manager", "auditor"):
        raise HTTPException(403, "Forbidden")
    return list(db.scalars(select(User).order_by(User.id)))


@users.post("", response_model=UserOut, status_code=201)
def create_user(body: UserCreate, request: Request, db: Session = Depends(get_db), admin: User = Depends(ADMIN)):
    if body.role not in ROLES:
        raise HTTPException(422, f"role must be one of {ROLES}")
    if db.scalar(select(User).where(User.email == body.email.lower())):
        raise HTTPException(409, "Email already registered")
    u = User(email=body.email.lower(), full_name=body.full_name, role=body.role, hashed_password=hash_password(body.password))
    db.add(u)
    db.commit()
    audit(db, admin, "user.create", "user", u.id, {"email": u.email, "role": u.role}, request)
    return u


@users.patch("/{user_id}", response_model=UserOut)
def update_user(user_id: int, body: UserUpdate, request: Request, db: Session = Depends(get_db), admin: User = Depends(ADMIN)):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "User not found")
    changes = body.model_dump(exclude_none=True)
    if "role" in changes and changes["role"] not in ROLES:
        raise HTTPException(422, f"role must be one of {ROLES}")
    if u.id == admin.id and (changes.get("is_active") is False or changes.get("role", "admin") != "admin"):
        raise HTTPException(400, "You cannot deactivate or demote yourself")
    if "password" in changes:
        u.hashed_password = hash_password(changes.pop("password"))
        changes["password"] = "***"
    for k, v in changes.items():
        if k != "password":
            setattr(u, k, v)
    db.commit()
    audit(db, admin, "user.update", "user", u.id, changes, request)
    return u
