"""JWT auth and role checks. The Next.js app logs in through Auth.js (credentials provider),
which calls POST /api/auth/login and forwards the returned token as a Bearer header."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db
from .models import User

_bearer = HTTPBearer(auto_error=False)


@dataclass
class Principal:
    user_id: int
    email: str
    name: str
    role: str
    customer_id: int | None


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:
        return False


def authenticate(db: Session, email: str, password: str) -> User | None:
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    return user if user and verify_password(password, user.password_hash) else None


def create_token(user: User) -> str:
    s = get_settings()
    now = datetime.now(UTC)
    claims = {"sub": str(user.id), "email": user.email, "name": user.name, "role": user.role,
              "cid": user.customer_id, "iat": now, "exp": now + timedelta(minutes=s.jwt_ttl_minutes)}
    return jwt.encode(claims, s.jwt_secret, algorithm="HS256")


def decode_token(token: str) -> Principal:
    try:
        c = jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token") from exc
    return Principal(int(c["sub"]), c["email"], c.get("name", ""), c["role"], c.get("cid"))


def current_user(creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
                 db: Session = Depends(get_db)) -> Principal:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    return decode_token(creds.credentials)


def require_customer(user: Principal = Depends(current_user)) -> Principal:
    if user.role != "customer" or user.customer_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Customer account required")
    return user


def require_admin(user: Principal = Depends(current_user)) -> Principal:
    if user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin role required")
    return user
