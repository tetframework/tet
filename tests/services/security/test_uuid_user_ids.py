"""The whole token flow for an application whose user primary key is a UUID."""

import secrets
import uuid

import pyotp
import pytest
from pyramid.request import Request
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from tests.models.accounts import (
    UuidUser,
    UuidUserMultiFactorAuthenticationMethod,
    UuidUserToken,
    UuidUserTOTPReplayState,
)
from tests.services.security.support import (
    Account,
    bearer,
    enrol_totp,
    log_in,
    present_refresh_cookie,
    token_id,
)
from tests.services.utils.urls import auth_url
from tet.security.config import AuthLoginResult
from tet.security.policy import TokenAuthenticationPolicy
from tet.security.tokens import TetTokenService


def login_callback(request: Request) -> AuthLoginResult:
    payload = request.json_body
    session = request.find_service(Session)
    user = session.scalars(
        select(UuidUser).where(UuidUser.email == payload["user_identity"])
    ).one_or_none()
    if user is None or not user.validate_password(payload["password"]):
        return AuthLoginResult(user_id=None, named_identity=payload["user_identity"])
    return AuthLoginResult(
        user_id=user.id,
        named_identity=user.email,
        totp_token=payload.get("totp_token"),
    )


@pytest.fixture()
def uuid_account(db_engine):
    email = f"{secrets.token_hex(8)}@uuid-user.invalid"
    password = secrets.token_urlsafe(16)
    with Session(db_engine) as session, session.begin():
        user = UuidUser(email=email, display_name="UUID User")
        user.password = password
        session.add(user)
        session.flush()
        account = Account(id=user.id, email=email, password=password)
    yield account
    with Session(db_engine) as session, session.begin():
        for model in (
            UuidUserToken,
            UuidUserMultiFactorAuthenticationMethod,
            UuidUserTOTPReplayState,
        ):
            session.execute(delete(model).where(model.user_id == account.id))
        session.execute(delete(UuidUser).where(UuidUser.id == account.id))


@pytest.fixture()
def uuid_app(make_auth_app):
    return make_auth_app(
        login_callback=login_callback,
        user_model=UuidUser,
        long_term_token_model=UuidUserToken,
        multi_factor_auth_method_model=UuidUserMultiFactorAuthenticationMethod,
        totp_replay_state_model=UuidUserTOTPReplayState,
    )


def stored_token_ids(engine, account) -> set[int]:
    with Session(engine) as session:
        return set(
            session.scalars(select(UuidUserToken.id).where(UuidUserToken.user_id == account.id))
        )


def test_user_id_is_a_uuid(uuid_account):
    assert isinstance(uuid_account.id, uuid.UUID)
    assert uuid_account.id.version == 7


def test_login_refresh_password_change_and_logout(uuid_app, uuid_account, db_engine):
    other = log_in(uuid_app, uuid_account)
    current = log_in(uuid_app, uuid_account)
    refresh_token = current.json["refresh_token"]
    present_refresh_cookie(uuid_app, refresh_token)

    refreshed = uuid_app.post_json(auth_url("token", "refresh"), {})
    assert uuid_app.get(auth_url("mfa", "methods"), headers=bearer(refreshed)).json == {
        "method_types": []
    }

    uuid_app.post_json(
        auth_url("users", "me", "password"),
        {"currentPassword": uuid_account.password, "newPassword": secrets.token_urlsafe(16)},
        headers=bearer(current),
    )
    assert stored_token_ids(db_engine, uuid_account) == {token_id(refresh_token)}
    assert token_id(other.json["refresh_token"]) != token_id(refresh_token)

    uuid_app.post_json(auth_url("logout"), {}, headers=bearer(current))
    assert stored_token_ids(db_engine, uuid_account) == set()


def test_login_with_totp(uuid_app, uuid_account):
    secret = enrol_totp(uuid_app, log_in(uuid_app, uuid_account))

    assert log_in(uuid_app, uuid_account).json == {"success": True, "mfa_required": True}

    response = log_in(uuid_app, uuid_account, totp_token=pyotp.TOTP(secret).now())
    assert "access_token" in response.json


def test_authenticated_userid_is_the_uuid_again(uuid_app, uuid_account):
    with uuid_app.app.request_context({}) as request:
        access_token = request.find_service(TetTokenService).create_short_term_jwt(uuid_account.id)
        request.headers["Authorization"] = f"Bearer {access_token}"

        user_id = TokenAuthenticationPolicy().authenticated_userid(request)

    assert user_id == uuid_account.id
    assert isinstance(user_id, uuid.UUID)
