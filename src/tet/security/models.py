"""Model mixins for the tables of token authentication.

The mixins work on any declarative base: a plain ``DeclarativeBase``, one
with ``MappedAsDataclass``, the deprecated ``declarative_base()``.  Two rules
keep it so.

**No annotations on the columns.**  On a ``MappedAsDataclass`` model every
*annotated* attribute is a dataclass field, also one that comes from a mixin
that is not a dataclass.  SQLAlchemy 2.1 refuses to map such a model, and 2.0
made the mixin's columns constructor arguments, required ones first.  So the
columns are assigned without an annotation, with their SQL type and
nullability spelled out, and ``typing.cast()`` tells type checkers what the
annotation would have.  The same goes for the return annotation of a
``declared_attr``.  On a dataclass model the columns then stay out of
``__init__()``, ``repr()`` and ``==``, which suits a token hash and a TOTP
secret.

**No constructor calls.**  The application's model may be a dataclass or have
an ``__init__()`` of its own, so the services do not call it: they create rows
with :func:`insert_row`.
"""

import typing as tp
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Enum, ForeignKey, Integer, String, insert
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, declared_attr, mapped_column

from tet.security.config import MultiFactorAuthMethodType
from tet.util.clock import utc_now


def insert_row(session: Session, model: tp.Any, **values: tp.Any) -> tp.Any:
    """Insert a row of *model* and return it as an instance in *session*.

    *values* are named by the attributes of the model.  The row is inserted
    with ``INSERT ... RETURNING``, so the model's constructor is not called:
    the model may be a dataclass, or have an ``__init__()`` of its own.
    Column defaults apply as in any insert.

    The statement does not go through the unit of work.  The model's
    ``@validates`` methods and the ``before_flush``, ``before_insert`` and
    ``after_insert`` events do not run for the row; the ``do_orm_execute``
    event of the session does.  Nor does the session track the instance as
    new: after a rollback to a savepoint that was taken before the insert,
    the row is gone and the instance must not be used.
    """
    return session.execute(insert(model).values(values).returning(model)).scalar_one()


class MultiFactorAuthenticationMethodMixin:
    """
    Mixin to store and manage a user's multi-factor authentication method.

    Attributes:
        id (int): Primary key for the Multi-factor authentication record.
        method_type (MultiFactorAuthMethodType): Enum indicating the type of 2FA method (e.g. TOTP, U2F, etc.).
        data (dict): JSONB field holding method-specific configuration or secret data.
        is_active (bool): Flag indicating if the 2FA method is currently enabled.
        verified (bool): Flag indicating if the 2FA method has been verified for the user.
        created_at (datetime): Time when the record was created (timezone-aware).
        last_used_at (datetime, optional): Timestamp of the most recent use of the 2FA method.
    """

    __tablename__ = "multi_factor_authentication_method"
    id = tp.cast("Mapped[int]", mapped_column(Integer, primary_key=True))
    method_type = tp.cast(
        "Mapped[MultiFactorAuthMethodType]",
        mapped_column(
            Enum(MultiFactorAuthMethodType, values_callable=lambda cls: [e.value for e in cls]),
            index=True,
            nullable=False,
        ),
    )
    data = tp.cast("Mapped[dict]", mapped_column(JSONB, default=dict, nullable=False))
    is_active = tp.cast("Mapped[bool]", mapped_column(Boolean, default=False, nullable=False))
    verified = tp.cast("Mapped[bool]", mapped_column(Boolean, default=False, nullable=False))
    created_at = tp.cast("Mapped[datetime | None]", mapped_column(DateTime(True), default=utc_now))
    last_used_at = tp.cast("Mapped[datetime | None]", mapped_column(DateTime(True)))

    def mark_used(self):
        self.last_used_at = utc_now()


class TOTPReplayStateMixin:
    """
    Per-user replay-protection state for TOTP: a single high-water-mark row
    holding the most recent time-step accepted for the user.  A code is rejected
    when its time-step is less than or equal to ``last_used_time_step``.

    Unlike a used-code history, this stores **one row per user** (updated in
    place), so it never grows and needs no periodic cleanup.

    The mixin owns the primary key: ``user_id`` is a foreign key declared
    ``primary_key=True``, so there is exactly one row per user by construction.
    The application only supplies the foreign-key target (the user table's PK
    name varies per app) via ``__user_id_fk__`` and marks the table
    ``UNLOGGED`` -- ephemeral state that is safe to lose on a crash, kept out of
    the write-ahead log so it adds no WAL traffic on the login path::

        class TOTPReplayState(TOTPReplayStateMixin, Base):
            __user_id_fk__ = "user_account.id"
            __table_args__ = {"prefixes": ["UNLOGGED"]}
    """

    __tablename__ = "totp_replay_state"

    #: Application-supplied target of the ``user_id`` foreign key, e.g.
    #: ``"user_account.id"``.  It cannot be hardcoded here because the user table name
    #: is application-specific.
    __user_id_fk__ = None

    @declared_attr
    def user_id(cls):
        # The column takes its type from the user key it references: an
        # integer, a UUID.
        if not cls.__user_id_fk__:
            raise TypeError(
                f"{cls.__name__}: set __user_id_fk__ to the user primary key to "
                'reference, e.g. __user_id_fk__ = "user_account.id"'
            )
        return mapped_column(ForeignKey(cls.__user_id_fk__), primary_key=True)

    last_used_time_step = tp.cast("Mapped[int]", mapped_column(BigInteger, nullable=False))


class RateLimitAttemptMixin:
    """
    Records individual rate-limited attempts keyed by an arbitrary string.

    The table should be created as ``UNLOGGED``
    (``__table_args__ = {'prefixes': ['UNLOGGED']}``).
    """

    __tablename__ = "rate_limit_attempt"
    id = tp.cast("Mapped[int]", mapped_column(Integer, primary_key=True))
    key = tp.cast("Mapped[str]", mapped_column(String, index=True, nullable=False))
    attempted_at = tp.cast(
        "Mapped[datetime]", mapped_column(DateTime(True), default=utc_now, nullable=False)
    )


class TokenMixin:
    """
    Stores long-term tokens for users with creation and optional expiration timestamps.

    User ID foreign key needs to be provided by the application.


    **Attributes:**

    * ``id:`` Primary key for the token.
    * ``secret_hash:`` The SHA-256 hashed secret.
    * ``created_at:`` Timestamp when the token was created.
    * ``expires_at:`` Optional timestamp for token expiration.

    """

    __tablename__ = "token"
    id = tp.cast("Mapped[int]", mapped_column(Integer, primary_key=True))
    secret_hash = tp.cast("Mapped[str]", mapped_column(String, nullable=False))
    created_at = tp.cast("Mapped[datetime | None]", mapped_column(DateTime(True), default=utc_now))
    expires_at = tp.cast("Mapped[datetime | None]", mapped_column(DateTime(True)))
