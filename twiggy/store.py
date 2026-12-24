"""Evaluation accounts, pending confirmations and persistent order receipts."""

import hashlib
import secrets
import time
from typing import ClassVar

from sqlalchemy import JSON, ForeignKey, UniqueConstraint, create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship,
    sessionmaker,
)

from .catalog import Profile


class Base(DeclarativeBase):
    pass


class PreferencesRecord(Base):
    """One optional row per account. No transcript or recording is stored."""

    __tablename__ = "account_preferences"
    user_id: Mapped[int] = mapped_column(
        ForeignKey("eval_accounts.id"), primary_key=True
    )
    limits: Mapped[dict] = mapped_column(JSON, default=dict)
    history_after: Mapped[int] = mapped_column(default=0)


class Account(Base):
    __tablename__ = "eval_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    token_digest: Mapped[str] = mapped_column(unique=True)
    expires_at: Mapped[int]
    profile: Mapped[dict] = mapped_column(JSON)
    cart: Mapped[dict] = mapped_column(JSON, default=dict)
    settings: Mapped[PreferencesRecord | None] = relationship(
        cascade="all, delete-orphan"
    )
    version: Mapped[int] = mapped_column()
    __mapper_args__: ClassVar = {
        "version_id_col": version
    }  # reject stale concurrent writes

    def save_limits(self, limits: dict):
        if self.settings is None and limits:
            self.settings = PreferencesRecord()
        if self.settings is not None:
            self.settings.limits = limits

    def clear_cart(self):
        self.cart = {}
        self.save_limits({})


class Login(Base):
    """Evaluation accounts have no login, registered accounts have exactly one."""

    __tablename__ = "logins"
    user_id: Mapped[int] = mapped_column(ForeignKey(Account.id), primary_key=True)
    email: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]


class Pending(Base):
    """One live preview per account. Re-previewing replaces its credential."""

    __tablename__ = "order_previews"
    user_id: Mapped[int] = mapped_column(ForeignKey(Account.id), primary_key=True)
    confirmation_digest: Mapped[str] = mapped_column(unique=True)
    summary: Mapped[dict] = mapped_column(JSON)
    expires_at: Mapped[int]
    second_digest: Mapped[str | None]


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (UniqueConstraint("user_id", "cart_version"),)
    id: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(Account.id), index=True)
    cart_version: Mapped[int]
    summary: Mapped[dict] = mapped_column(JSON)
    placed_at: Mapped[int]
    cancelled_at: Mapped[int | None]


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    def __init__(self, url: str):
        parsed = make_url(url)
        if parsed.drivername in {"postgres", "postgresql"}:
            parsed = parsed.set(drivername="postgresql+psycopg")
        self.engine = create_engine(parsed, pool_pre_ping=True, hide_parameters=True)
        self.session = sessionmaker(self.engine)

    def issue(self, profile: Profile) -> str:
        token = secrets.token_urlsafe(32)
        with self.session.begin() as session:
            session.add(
                Account(
                    token_digest=digest(token),
                    expires_at=int(time.time()) + 86400,
                    profile=profile.model_dump(),
                )
            )
        return token

    def authenticate(self, authorization: str) -> int | None:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token:
            return None
        with self.session() as session:
            return session.scalar(
                select(Account.id).where(
                    Account.token_digest == digest(token),
                    Account.expires_at > int(time.time()),
                )
            )
