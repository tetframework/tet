"""The model mixins on any declarative base, and rows created without a constructor.

The application chooses the base of its models, and may give a model a
constructor of its own.  The mixins map on all of them, and the services create
their rows without knowing how the model is constructed.
"""

import dataclasses
import secrets
import warnings
from unittest.mock import patch

import pytest
from sqlalchemy import ForeignKey, delete, func, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SADeprecationWarning
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    MappedAsDataclass,
    Session,
    configure_mappers,
    mapped_column,
)

from tests.models.accounts import (
    ConstructorToken,
    MultiFactorAuthenticationMethod,
    RateLimitAttempt,
    Token,
    TOTPReplayState,
)
from tests.models.dataclass_accounts import (
    DataclassBase,
    DataclassMfaMethod,
    DataclassRateLimitAttempt,
    DataclassToken,
    DataclassTOTPReplayState,
    DataclassUser,
)
from tests.services.security.support import (
    Account,
    bearer,
    enrol_totp,
    log_in,
    login_callback_for,
    present_refresh_cookie,
    totp_code,
)
from tests.services.utils.urls import auth_url
from tet.security.models import (
    MultiFactorAuthenticationMethodMixin,
    RateLimitAttemptMixin,
    TokenMixin,
    TOTPReplayStateMixin,
)
from tet.security.tokens import TetTokenService

DATACLASS_MODELS = dict(
    user_model=DataclassUser,
    long_term_token_model=DataclassToken,
    multi_factor_auth_method_model=DataclassMfaMethod,
    totp_replay_state_model=DataclassTOTPReplayState,
    rate_limit_model=DataclassRateLimitAttempt,
    login_callback=login_callback_for(DataclassUser),
)
DATACLASS_ROWS = (
    DataclassToken,
    DataclassMfaMethod,
    DataclassTOTPReplayState,
    DataclassRateLimitAttempt,
    DataclassUser,
)
TIMESTAMP = "TIMESTAMP WITH TIME ZONE"


def clear_dataclass_tables(engine):
    with Session(engine) as session, session.begin():
        for model in DATACLASS_ROWS:
            session.execute(delete(model))


@pytest.fixture()
def dataclass_account(db_engine):
    """A committed user in the dataclass models' own tables, which are emptied around the test."""
    DataclassBase.metadata.create_all(db_engine)
    clear_dataclass_tables(db_engine)
    email = f"{secrets.token_hex(8)}@dataclass-models.invalid"
    password = secrets.token_urlsafe(16)
    with Session(db_engine) as session, session.begin():
        user = DataclassUser(email=email)
        user.password = password
        session.add(user)
        session.flush()
        account = Account(id=user.id, email=email, password=password)
    yield account
    clear_dataclass_tables(db_engine)


def count(engine, model, *conditions):
    with Session(engine) as session:
        return session.scalar(select(func.count()).select_from(model).where(*conditions))


# --- mapping ---


@pytest.mark.parametrize(
    ("model", "own_fields"),
    [
        (DataclassToken, ["user_id"]),
        (DataclassMfaMethod, ["user_id"]),
        (DataclassTOTPReplayState, []),
        (DataclassRateLimitAttempt, []),
    ],
    ids=["token", "mfa-method", "replay-state", "rate-limit"],
)
def test_mixin_columns_are_not_fields_of_a_dataclass_model(model, own_fields):
    assert [field.name for field in dataclasses.fields(model)] == own_fields


def test_mixins_map_on_a_dataclass_base_without_a_deprecation():
    # SQLAlchemy 2.0 only warned about what 2.1 refuses.
    class Base(MappedAsDataclass, DeclarativeBase):
        pass

    with warnings.catch_warnings():
        warnings.simplefilter("error", SADeprecationWarning)

        class Account(Base):
            __tablename__ = "account"
            id: Mapped[int] = mapped_column(primary_key=True, init=False)

        class Token(TokenMixin, Base):
            user_id: Mapped[int] = mapped_column(ForeignKey("account.id"))

        class Method(MultiFactorAuthenticationMethodMixin, Base):
            user_id: Mapped[int] = mapped_column(ForeignKey("account.id"))

        class ReplayState(TOTPReplayStateMixin, Base):
            __user_id_fk__ = "account.id"

        class Attempt(RateLimitAttemptMixin, Base):
            pass

        configure_mappers()

    assert Token(user_id=1).user_id == 1
    assert ReplayState.__table__.c.user_id.primary_key


def test_a_dataclass_model_can_make_a_mixin_column_a_field():
    class Base(MappedAsDataclass, DeclarativeBase):
        pass

    class Account(Base):
        __tablename__ = "account"
        id: Mapped[int] = mapped_column(primary_key=True, init=False)

    class Token(TokenMixin, Base):
        id: Mapped[int] = mapped_column(primary_key=True, init=False)
        user_id: Mapped[int] = mapped_column(ForeignKey("account.id"))

    first, second = Token(user_id=1), Token(user_id=1)
    first.id, second.id = 1, 2

    assert [field.name for field in dataclasses.fields(Token)] == ["id", "user_id"]
    assert first != second
    assert list(Token.__table__.primary_key.columns.keys()) == ["id"]


COLUMNS = {
    Token: {
        "id": ("INTEGER", False),
        "secret_hash": ("VARCHAR", False),
        "created_at": (TIMESTAMP, True),
        "expires_at": (TIMESTAMP, True),
    },
    MultiFactorAuthenticationMethod: {
        "id": ("INTEGER", False),
        "method_type": ("multifactorauthmethodtype", False),
        "data": ("JSONB", False),
        "is_active": ("BOOLEAN", False),
        "verified": ("BOOLEAN", False),
        "created_at": (TIMESTAMP, True),
        "last_used_at": (TIMESTAMP, True),
    },
    TOTPReplayState: {
        "user_id": ("INTEGER", False),
        "last_used_time_step": ("BIGINT", False),
    },
    RateLimitAttempt: {
        "id": ("INTEGER", False),
        "key": ("VARCHAR", False),
        "attempted_at": (TIMESTAMP, False),
    },
}


@pytest.mark.parametrize("model", COLUMNS, ids=lambda model: model.__name__)
def test_mixin_columns_keep_their_type_and_nullability(model):
    # Nothing derives these from an annotation any more.
    dialect = postgresql.dialect()
    columns = {
        column.name: (column.type.compile(dialect=dialect), column.nullable)
        for column in model.__table__.columns
        if column.name in COLUMNS[model]
    }

    assert columns == COLUMNS[model]


# --- rows created by the services ---


def test_token_authentication_with_dataclass_models(make_auth_app, dataclass_account, db_engine):
    account = dataclass_account
    app = make_auth_app(**DATACLASS_MODELS)
    of_account = DataclassToken.user_id == account.id

    first = log_in(app, account)
    assert count(db_engine, DataclassToken, of_account) == 1

    secret = enrol_totp(app, first)
    with Session(db_engine) as session:
        method = session.scalars(select(DataclassMfaMethod)).one()
        assert (method.user_id, method.is_active, method.verified) == (account.id, True, True)
        assert method.created_at is not None
        assert secret not in repr(method)
        token = session.scalars(select(DataclassToken)).one()
        assert token.secret_hash not in repr(token)

    code = totp_code(secret)
    second = log_in(app, account, totp_token=code)
    assert count(db_engine, DataclassTOTPReplayState) == 1
    log_in(app, account, totp_token=code, status=403)
    assert count(db_engine, DataclassToken, of_account) == 2

    present_refresh_cookie(app, second.json["refresh_token"])
    new_password = secrets.token_urlsafe(16)
    app.post_json(
        auth_url("users", "me", "password"),
        {"currentPassword": account.password, "newPassword": new_password},
        headers=bearer(second),
        status=200,
    )
    with Session(db_engine) as session:
        assert session.get(DataclassUser, account.id).validate_password(new_password)
    assert count(db_engine, DataclassToken, of_account) == 1

    app.post_json(auth_url("logout"), {}, status=200)
    assert count(db_engine, DataclassToken, of_account) == 0
    assert count(db_engine, DataclassRateLimitAttempt) == 3


def test_login_that_fails_after_inserting_the_token_leaves_no_row(
    make_auth_app, dataclass_account, db_engine
):
    app = make_auth_app(**DATACLASS_MODELS)

    with patch.object(
        TetTokenService, "create_short_term_jwt", side_effect=RuntimeError("no signing key")
    ):
        log_in(app, dataclass_account, status=500)

    assert count(db_engine, DataclassToken) == 0


def test_login_with_a_token_model_that_has_a_constructor_of_its_own(
    make_auth_app, account, db_engine
):
    app = make_auth_app(long_term_token_model=ConstructorToken)

    response = log_in(app, account)

    assert response.json["refresh_token"]
    with Session(db_engine) as session:
        tokens = session.scalars(
            select(ConstructorToken).where(ConstructorToken.user_id == account.id)
        ).all()
    assert len(tokens) == 1
    assert tokens[0].created_at is not None
