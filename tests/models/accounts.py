import uuid

from tet.security.authentication import (
    TokenMixin,
    MultiFactorAuthenticationMethodMixin,
    TOTPReplayStateMixin,
    RateLimitAttemptMixin,
)
from tests.services.utils.ids import uuid7
from tet.sqlalchemy.password import UserPasswordMixin

from tet.sqlalchemy.simple import DEFAULT_NAMING_CONVENTION

from sqlalchemy import ForeignKey, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.schema import MetaData


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=DEFAULT_NAMING_CONVENTION)


metadata = Base.metadata


class User(UserPasswordMixin, Base):
    __tablename__ = "user_account"  # "user" is reserved in PostgreSQL
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text, unique=True)
    display_name: Mapped[str] = mapped_column(Text, default="")
    is_admin: Mapped[bool] = mapped_column(default=False, server_default="false")


class Token(TokenMixin, Base):
    __tablename__ = "token"
    user_id: Mapped[int] = mapped_column(ForeignKey("user_account.id"))
    user: Mapped[User] = relationship(backref="tokens")


class OwnerToken(TokenMixin, Base):
    """A token model whose user column is not called ``user_id``."""

    __tablename__ = "owner_token"
    owner_id: Mapped[int] = mapped_column(ForeignKey("user_account.id"))


class ConstructorToken(TokenMixin, Base):
    """A token model with a constructor of its own."""

    __tablename__ = "constructor_token"
    user_id: Mapped[int] = mapped_column(ForeignKey("user_account.id"))

    def __init__(self, user: User):
        self.user_id = user.id


class MultiFactorAuthenticationMethod(MultiFactorAuthenticationMethodMixin, Base):
    __tablename__ = "multi_factor_authentication_method"
    user_id: Mapped[int] = mapped_column(ForeignKey(User.id))
    user: Mapped[User] = relationship(backref="multi_factor_authentication_methods")

    # Unique constraint on (user_id, method_type)
    __table_args__ = (
        UniqueConstraint("user_id", "method_type", name="unique_mfa_method_type_per_user"),
    )


class TOTPReplayState(TOTPReplayStateMixin, Base):
    __user_id_fk__ = "user_account.id"
    __table_args__ = {"prefixes": ["UNLOGGED"]}


class RateLimitAttempt(RateLimitAttemptMixin, Base):
    __tablename__ = "rate_limit_attempt"
    __table_args__ = {"prefixes": ["UNLOGGED"]}


class AuditEntry(Base):
    """What an application's subscribers and login callback record about a request."""

    __tablename__ = "audit_entry"
    id: Mapped[int] = mapped_column(primary_key=True)
    event: Mapped[str] = mapped_column(Text)
    identity: Mapped[str | None] = mapped_column(Text)


class UuidUser(UserPasswordMixin, Base):
    """A user whose primary key is a UUID, with its own token and MFA tables."""

    __tablename__ = "uuid_user_account"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    email: Mapped[str] = mapped_column(Text, unique=True)
    display_name: Mapped[str] = mapped_column(Text, default="")


class UuidUserToken(TokenMixin, Base):
    __tablename__ = "uuid_user_token"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("uuid_user_account.id"))


class UuidUserMultiFactorAuthenticationMethod(MultiFactorAuthenticationMethodMixin, Base):
    __tablename__ = "uuid_user_multi_factor_authentication_method"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("uuid_user_account.id"))
    __table_args__ = (UniqueConstraint("user_id", "method_type"),)


class UuidUserTOTPReplayState(TOTPReplayStateMixin, Base):
    __tablename__ = "uuid_user_totp_replay_state"
    __user_id_fk__ = "uuid_user_account.id"
    __table_args__ = {"prefixes": ["UNLOGGED"]}


__all__ = [
    "AuditEntry",
    "Base",
    "OwnerToken",
    "RateLimitAttempt",
    "TOTPReplayState",
    "Token",
    "User",
    "UuidUser",
    "UuidUserMultiFactorAuthenticationMethod",
    "UuidUserTOTPReplayState",
    "UuidUserToken",
    "metadata",
]
