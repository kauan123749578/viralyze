"""Pedidos de cadastro (aprovação manual no admin)."""
from __future__ import annotations

import datetime as dt
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.security import hash_password
from models.models import SignupRequest, User

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def is_valid_email(email: str) -> bool:
    return bool(_EMAIL_RE.match(normalize_email(email)))


def list_pending_signup_requests(db: Session, *, limit: int = 100) -> list[SignupRequest]:
    return list(
        db.scalars(
            select(SignupRequest)
            .where(SignupRequest.status == "pending")
            .order_by(SignupRequest.created_at.asc())
            .limit(max(1, min(limit, 200)))
        ).all()
    )


def find_pending_signup(db: Session, *, username: str, email: str) -> SignupRequest | None:
    un = username.strip().lower()
    em = normalize_email(email)
    return db.scalar(
        select(SignupRequest).where(
            SignupRequest.status == "pending",
            SignupRequest.username == un,
        )
    ) or db.scalar(
        select(SignupRequest).where(
            SignupRequest.status == "pending",
            SignupRequest.email == em,
        )
    )


def create_signup_request(
    db: Session,
    *,
    username: str,
    email: str,
    password: str,
) -> SignupRequest:
    row = SignupRequest(
        username=username.strip().lower(),
        email=normalize_email(email),
        password_hash=hash_password(password),
        status="pending",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def approve_signup_request(
    db: Session,
    row: SignupRequest,
    *,
    reviewer: User,
) -> User:
    if row.status != "pending":
        raise ValueError("Pedido já foi processado.")
    if db.scalar(select(User).where(User.username == row.username)) is not None:
        raise ValueError("Já existe usuário com esse nome.")
    if db.scalar(select(User).where(User.email == row.email)) is not None:
        raise ValueError("Já existe usuário com esse e-mail.")

    user = User(
        username=row.username,
        email=row.email,
        password_hash=row.password_hash,
        account_limit=settings.default_account_limit,
        session_version=0,
    )
    db.add(user)
    row.status = "approved"
    row.reviewed_at = dt.datetime.now(dt.timezone.utc)
    row.reviewed_by_id = reviewer.id
    db.commit()
    db.refresh(user)
    return user


def reject_signup_request(
    db: Session,
    row: SignupRequest,
    *,
    reviewer: User,
) -> None:
    if row.status != "pending":
        raise ValueError("Pedido já foi processado.")
    row.status = "rejected"
    row.reviewed_at = dt.datetime.now(dt.timezone.utc)
    row.reviewed_by_id = reviewer.id
    db.commit()