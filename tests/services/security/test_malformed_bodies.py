"""A request body the auth views cannot read is answered with ``400``.

Not with ``500`` (nothing is wrong with the server), and not with the ``403``
of a wrong password (nothing was checked).
"""

import json
import time

import pytest

from tests.services.security.support import (
    audit_events,
    bearer,
    enrol_totp,
    log_in,
    password_is,
    stored_token_ids,
    token_id,
    totp_code,
    totp_methods,
)
from tests.services.utils.urls import auth_url

JSON = {"Content-Type": "application/json"}

UNREADABLE = {
    "empty": b"",
    "truncated": b'{"method_type": "totp"',
    "not-utf-8": b'{"token": "\xff\xfe"}',
    "array": b"[]",
    "null": b"null",
    "string": b'"totp"',
    "number": b"42",
}

unreadable_bodies = pytest.mark.parametrize("body", UNREADABLE.values(), ids=UNREADABLE.keys())


def send(app, method, url, body, *, headers=None, status=400):
    """Send *body*: bytes as they are, anything else as JSON."""
    if not isinstance(body, bytes):
        body = json.dumps(body).encode()
    return app.request(
        url, method=method, body=body, headers={**JSON, **(headers or {})}, status=status
    )


def assert_bad_request(response):
    assert response.status_int == 400
    assert response.content_type == "application/json"
    assert isinstance(response.json["message"], str)
    assert "Set-Cookie" not in response.headers
    assert "X-Tm" not in response.headers


# --- login ---


@unreadable_bodies
def test_login_with_an_unreadable_body_is_a_bad_request(make_auth_app, account, db_engine, body):
    app = make_auth_app()

    response = send(app, "POST", auth_url("login"), body)

    assert_bad_request(response)
    assert stored_token_ids(db_engine, account) == set()
    assert audit_events(db_engine) == ["AuthnLoginFail"]


@pytest.mark.parametrize(
    "fields",
    [
        {"user_identity": ["someone"]},
        {"user_identity": {"$ne": None}},
        {"password": 12345678},
        {"password": None},
        {"totp_token": {"code": "123456"}},
    ],
    ids=["identity-array", "identity-object", "password-number", "password-null", "totp-object"],
)
def test_login_with_a_field_of_the_wrong_type_is_a_bad_request(
    make_auth_app, account, db_engine, fields
):
    app = make_auth_app()
    secret_holder = log_in(app, account)
    enrol_totp(app, secret_holder)
    body = {"user_identity": account.email, "password": account.password, **fields}

    response = send(app, "POST", auth_url("login"), body)

    assert_bad_request(response)
    assert audit_events(db_engine)[-1] == "AuthnLoginFail"


def test_login_with_a_numeric_totp_code_still_works(make_auth_app, account, db_engine):
    # Clients do send the six digits as a number.  One that starts with a zero
    # cannot be told from a shorter one, so the test waits for another.
    app = make_auth_app()
    secret = enrol_totp(app, log_in(app, account))
    code = totp_code(secret)
    while code.startswith("0"):
        time.sleep(1)
        code = totp_code(secret)

    response = log_in(app, account, totp_token=int(code))

    assert response.json["success"] is True


# --- views of a logged-in user ---

AUTHENTICATED_VIEWS = {
    "mfa-verify": ("POST", ("mfa", "app", "verify")),
    "mfa-setup": ("POST", ("mfa", "app", "setup")),
    "mfa-disable": ("POST", ("mfa", "app", "disable")),
    "password": ("POST", ("users", "me", "password")),
    "revoke-others": ("DELETE", ("users", "me", "tokens", "others")),
}

authenticated_views = pytest.mark.parametrize(
    "view", AUTHENTICATED_VIEWS.values(), ids=AUTHENTICATED_VIEWS.keys()
)


@authenticated_views
@unreadable_bodies
def test_an_unreadable_body_is_a_bad_request(make_auth_app, account, db_engine, view, body):
    method, path = view
    app = make_auth_app()
    current = log_in(app, account)

    response = send(app, method, auth_url(*path), body, headers=bearer(current))

    assert_bad_request(response)
    assert password_is(db_engine, account, account.password)
    assert stored_token_ids(db_engine, account) == {token_id(current.json["refresh_token"])}


@authenticated_views
@unreadable_bodies
def test_an_unreadable_body_without_an_access_token_is_still_unauthorized(
    make_auth_app, account, view, body
):
    method, path = view
    app = make_auth_app()

    response = send(app, method, auth_url(*path), body, status="*")

    assert response.status_int in (401, 403)


WRONG_FIELDS = {
    "verify-no-token": ("mfa-verify", {}),
    "verify-token-object": ("mfa-verify", {"token": {"code": "123456"}}),
    "verify-token-array": ("mfa-verify", {"token": ["123456"]}),
    "verify-token-null": ("mfa-verify", {"token": None}),
    "setup-no-method": ("mfa-setup", {}),
    "setup-method-array": ("mfa-setup", {"method_type": ["totp"]}),
    "setup-method-unknown": ("mfa-setup", {"method_type": "carrier-pigeon"}),
    "disable-no-method": ("mfa-disable", {"password": "x"}),
    "disable-method-array": ("mfa-disable", {"method_type": ["totp"], "password": "x"}),
    "disable-method-unknown": ("mfa-disable", {"method_type": "carrier-pigeon", "password": "x"}),
    "disable-password-number": ("mfa-disable", {"method_type": "totp", "password": 1}),
    "password-no-current": ("password", {"newPassword": "x" * 20}),
    "password-no-new": ("password", {"currentPassword": "x" * 20}),
    "password-current-number": ("password", {"currentPassword": 1, "newPassword": "x" * 20}),
    "password-new-array": ("password", {"currentPassword": "x" * 20, "newPassword": ["x"]}),
    "password-new-null": ("password", {"currentPassword": "x" * 20, "newPassword": None}),
    "revoke-password-number": ("revoke-others", {"password": 1}),
    "revoke-password-object": ("revoke-others", {"password": {"$ne": None}}),
}


@pytest.mark.parametrize("case", WRONG_FIELDS.values(), ids=WRONG_FIELDS.keys())
def test_a_missing_or_mistyped_field_is_a_bad_request(make_auth_app, account, db_engine, case):
    view, body = case
    method, path = AUTHENTICATED_VIEWS[view]
    app = make_auth_app()
    other = log_in(app, account)
    current = log_in(app, account)

    response = send(app, method, auth_url(*path), body, headers=bearer(current))

    assert_bad_request(response)
    assert password_is(db_engine, account, account.password)
    assert stored_token_ids(db_engine, account) == {
        token_id(other.json["refresh_token"]),
        token_id(current.json["refresh_token"]),
    }
    assert totp_methods(db_engine, account) == []


RECORDED = {
    "mfa-disable": "AuthnMfaMethodDisableFail",
    "password": "AuthnPasswordChangeFail",
    "revoke-others": "AuthnRefreshTokenRevokeFail",
}


@pytest.mark.parametrize("view", RECORDED, ids=RECORDED)
@pytest.mark.parametrize("commit_veto", [False, True], ids=["no-veto", "default-commit-veto"])
def test_a_bad_request_to_a_recorded_view_is_recorded(
    make_auth_app, account, db_engine, view, commit_veto
):
    method, path = AUTHENTICATED_VIEWS[view]
    app = make_auth_app(commit_veto=commit_veto)
    current = log_in(app, account)

    send(app, method, auth_url(*path), b"[]", headers=bearer(current))

    assert audit_events(db_engine)[-1] == RECORDED[view]


# --- refresh and logout: the body is optional ---


@pytest.mark.parametrize("path", [("token", "refresh"), ("logout",)], ids=["refresh", "logout"])
@pytest.mark.parametrize(
    "body",
    [b"", b"{", b"[]", b"null", b'{"refresh_token": 5}', b'{"refresh_token": ["x"]}'],
    ids=["empty", "truncated", "array", "null", "token-number", "token-array"],
)
def test_no_readable_refresh_token_is_unauthorized_not_an_error(make_auth_app, path, body):
    app = make_auth_app()

    response = send(app, "POST", auth_url(*path), body, status=401)

    assert response.json["message"]
