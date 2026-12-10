"""Models on a ``MappedAsDataclass`` base, for the mixins of ``tet.security``."""

from sqlalchemy import ForeignKey, MetaData, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, MappedAsDataclass, mapped_column

from tet.security.models import (
    MultiFactorAuthenticationMethodMixin,
    RateLimitAttemptMixin,
    TokenMixin,
    TOTPReplayStateMixin,
)
from tet.sqlalchemy.simple import DEFAULT_NAMING_CONVENTION
from tet.util.crypt import crypt, verify


class DataclassBase(MappedAsDataclass, DeclarativeBase):
    metadata = MetaData(naming_convention=DEFAULT_NAMING_CONVENTION)


class DataclassUser(DataclassBase):
    """A user that hashes its password itself.

    Not with ``UserPasswordMixin``: its column is annotated in this branch,
    so it cannot be used on a dataclass model.
    """

    __tablename__ = "dataclass_user"
    id: Mapped[int] = mapped_column(primary_key=True, init=False)
    email: Mapped[str] = mapped_column(Text, unique=True)
    display_name: Mapped[str] = mapped_column(Text, default="")
    password_hash: Mapped[str | None] = mapped_column(Text, default=None, repr=False)

    @property
    def password(self):
        return self.password_hash

    @password.setter
    def password(self, password):
        self.password_hash = crypt(password)

    def validate_password(self, password):
        return self.password_hash is not None and verify(password, self.password_hash)


class DataclassToken(TokenMixin, DataclassBase):
    __tablename__ = "dataclass_token"
    # Not a constructor argument: no call of DataclassToken() can set it.
    user_id: Mapped[int] = mapped_column(ForeignKey("dataclass_user.id"), init=False)


class DataclassMfaMethod(MultiFactorAuthenticationMethodMixin, DataclassBase):
    __tablename__ = "dataclass_mfa_method"
    __table_args__ = (UniqueConstraint("user_id", "method_type"),)
    user_id: Mapped[int] = mapped_column(ForeignKey("dataclass_user.id"))


class DataclassTOTPReplayState(TOTPReplayStateMixin, DataclassBase):
    __tablename__ = "dataclass_totp_replay_state"
    __user_id_fk__ = "dataclass_user.id"


class DataclassRateLimitAttempt(RateLimitAttemptMixin, DataclassBase):
    __tablename__ = "dataclass_rate_limit_attempt"
