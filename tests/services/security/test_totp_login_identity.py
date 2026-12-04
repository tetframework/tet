"""Whose name the audit record of a login with TOTP carries."""

import pyotp
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.models.accounts import User
from tests.services.security.support import audit_entries, enrol_totp, log_in
from tests.services.utils.urls import auth_url
from tet.security.config import AuthLoginResult

SOMEONE_ELSE = "someone-else@totp-identity.invalid"


def email_login_callback(request) -> AuthLoginResult:
    """A callback whose wire contract names the identity ``email``."""
    payload = request.json_body
    session = request.find_service(Session)
    user = session.scalars(select(User).where(User.email == payload["email"])).one_or_none()
    if user is None or not user.validate_password(payload["password"]):
        return AuthLoginResult(user_id=None, named_identity=payload["email"])
    return AuthLoginResult(
        user_id=user.id, named_identity=user.email, totp_token=payload.get("totp_token")
    )


def test_totp_login_is_recorded_under_the_identity_the_callback_returned(
    make_auth_app, account, db_engine
):
    secret = enrol_totp(make_auth_app(), log_in(make_auth_app(), account))
    app = make_auth_app(login_callback=email_login_callback)

    app.post_json(
        auth_url("login"),
        {
            "email": account.email,
            "password": account.password,
            "totp_token": pyotp.TOTP(secret).now(),
            "user_identity": SOMEONE_ELSE,
        },
    )

    assert audit_entries(db_engine)[-1] == ("AuthnLoginSuccess", account.email)
