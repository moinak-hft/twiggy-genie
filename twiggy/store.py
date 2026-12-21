"""Short-lived evaluation accounts. Each row owns one versioned cart."""

import hashlib
import secrets
import time
from typing import ClassVar

from sqlalchemy import JSON, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from .catalog import Profile


class Base(DeclarativeBase):
    pass


class Account(Base):
    __tablename__ = "eval_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    token_digest: Mapped[str] = mapped_column(unique=True)
    expires_at: Mapped[int]
    profile: Mapped[dict] = mapped_column(JSON)
    cart: Mapped[dict] = mapped_column(JSON, default=dict)
    version: Mapped[int] = mapped_column()
    __mapper_args__: ClassVar = {
        "version_id_col": version
    }  # reject stale concurrent writes


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    def __init__(self, url: str):
        self.engine = create_engine(url)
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
