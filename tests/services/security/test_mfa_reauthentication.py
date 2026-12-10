"""An access token alone must not be able to replace or remove the second factor."""

import secrets

import pytest

from tests.services.security.support import (
    audit_events,
    bearer,
    enrol_totp,
    log_in,
    totp_code,
    totp_methods,
)
from tests.services.utils.urls import auth_url
from tet.security.config import MultiFactorAuthMethodType
from tet.security.mfa import TetMultiFactorAuthenticationService

SETUP = auth_url("mfa", "app", "setup")
VERIFY = auth_url("mfa", "app", "verify")
DISABLE = auth_url("mfa", "app", "disable")


def test_setup_refuses_to_replace_an_active_method(make_auth_app, account, db_engine):
    app = make_auth_app()
    session = log_in(app, account)
    secret = enrol_totp(app, session)

    response = app.post_json(SETUP, {"method_type": "totp"}, headers=bearer(session), status=409)

    assert "secret" not in response.json
    assert totp_methods(db_engine, account) == [(True, True, secret)]


def test_verify_does_not_accept_the_active_method_as_a_pending_one(
    make_auth_app, account, db_engine
):
    app = make_auth_app()
    session = log_in(app, account)
    secret = enrol_totp(app, session)

    app.post_json(VERIFY, {"token": totp_code(secret)}, headers=bearer(session), status=403)

    assert totp_methods(db_engine, account) == [(True, True, secret)]


@pytest.mark.parametrize(
    ("credentials", "status"),
    [
        ({}, 403),
        ({"password": secrets.token_urlsafe(16)}, 403),
        ({"password": None}, 403),
        ({"password": 12345678}, 400),
    ],
    ids=["no-password", "wrong-password", "null-password", "numeric-password"],
)
def test_disable_needs_the_password(make_auth_app, account, db_engine, credentials, status):
    app = make_auth_app()
    session = log_in(app, account)
    secret = enrol_totp(app, session)

    app.post_json(
        DISABLE, {"method_type": "totp", **credentials}, headers=bearer(session), status=status
    )

    assert totp_methods(db_engine, account) == [(True, True, secret)]
    assert audit_events(db_engine)[-1] == "AuthnMfaMethodDisableFail"


def test_disable_with_the_password_then_setup_replaces_the_method(
    make_auth_app, account, db_engine
):
    app = make_auth_app()
    session = log_in(app, account)
    enrol_totp(app, session)

    response = app.post_json(
        DISABLE,
        {"method_type": "totp", "password": account.password},
        headers=bearer(session),
    )

    assert response.json == {"success": True}
    assert totp_methods(db_engine, account) == [(False, False, None)]
    assert audit_events(db_engine)[-1] == "AuthnMfaMethodDisabled"

    new_secret = enrol_totp(app, session)
    assert totp_methods(db_engine, account) == [(True, True, new_secret)]


def test_setup_again_before_verifying_replaces_the_pending_secret(
    make_auth_app, account, db_engine
):
    app = make_auth_app()
    session = log_in(app, account)
    app.post_json(SETUP, {"method_type": "totp"}, headers=bearer(session))

    second = app.post_json(SETUP, {"method_type": "totp"}, headers=bearer(session))

    assert totp_methods(db_engine, account) == [(False, False, second.json["secret"])]


def test_get_method_filters_on_false_flags(
    make_auth_app, account, db_engine, pyramid_request, db_session
):
    app = make_auth_app()
    enrol_totp(app, log_in(app, account))
    service = pyramid_request.find_service(TetMultiFactorAuthenticationService)

    def find(**flags):
        return service.get_method(
            user_id=account.id, method_type=MultiFactorAuthMethodType.TOTP, **flags
        )

    assert find(is_active=False, verified=False) is None
    assert find(is_active=True, verified=True) is not None
    assert find(is_active=None, verified=None) is not None
