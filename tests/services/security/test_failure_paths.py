"""What an auth request that fails leaves behind.

A failing auth view returns its error response instead of raising it, so that
the transaction commits what the application recorded about the failure: an
audit row, a failed-attempt counter.  These tests pin down the other half of
that contract: nothing the view itself did before it failed is committed with
the record, and no token leaves with the error response.
"""

import secrets
from unittest.mock import patch

import pyotp
import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session

from tests.models.accounts import Token
from tests.services.security.support import (
    FAILED_ATTEMPT,
    REFRESH_COOKIE_NAME,
    audit_events,
    bearer,
    log_in,
    password_is,
    present_refresh_cookie,
    stored_token_ids,
    token_id,
)
from tests.services.utils.urls import auth_url
from tet.security.config import CookieAttributes
from tet.security.events import AuthnPasswordChange, AuthnRefreshTokensRevoked
from tet.security.mfa import TetMultiFactorAuthenticationService
from tet.security.tokens import TetTokenService
from tet.util.clock import utc_now

NEW_PASSWORD = secrets.token_urlsafe(16)
WRONG_PASSWORD = secrets.token_urlsafe(16)

with_and_without_commit_veto = pytest.mark.parametrize(
    "commit_veto", [False, True], ids=["no-veto", "default-commit-veto"]
)


def failing_subscriber(event):
    raise RuntimeError("the audit store is down")


def change_password(app, login_response, *, current_password, status):
    return app.post_json(
        auth_url("users", "me", "password"),
        {"currentPassword": current_password, "newPassword": NEW_PASSWORD},
        headers=bearer(login_response),
        status=status,
    )


# --- login ---


@with_and_without_commit_veto
def test_failed_login_commits_what_the_application_recorded(
    make_auth_app, account, db_engine, commit_veto
):
    app = make_auth_app(commit_veto=commit_veto)

    response = log_in(app, account, password=WRONG_PASSWORD, status=401)

    assert audit_events(db_engine) == [FAILED_ATTEMPT, "AuthnLoginFail"]
    assert stored_token_ids(db_engine, account) == set()
    assert "X-Tm" not in response.headers


@with_and_without_commit_veto
def test_login_that_fails_after_creating_the_refresh_token_leaves_no_token(
    make_auth_app, account, db_engine, commit_veto
):
    app = make_auth_app(commit_veto=commit_veto)

    with patch.object(
        TetTokenService, "create_short_term_jwt", side_effect=RuntimeError("no signing key")
    ):
        response = log_in(app, account, status=500)

    assert stored_token_ids(db_engine, account) == set()
    assert "Set-Cookie" not in response.headers
    assert "refresh_token" not in response.json
    assert audit_events(db_engine) == ["AuthnLoginFail"]


def test_successful_login_stores_one_token_and_sets_the_cookie(make_auth_app, account, db_engine):
    app = make_auth_app()

    response = log_in(app, account)

    assert stored_token_ids(db_engine, account) == {token_id(response.json["refresh_token"])}
    assert REFRESH_COOKIE_NAME in response.headers["Set-Cookie"]
    assert audit_events(db_engine) == ["AuthnLoginSuccess"]


# --- password change ---


def test_change_password_spares_only_the_session_in_the_cookie(make_auth_app, account, db_engine):
    app = make_auth_app()
    log_in(app, account)
    current = log_in(app, account)
    present_refresh_cookie(app, current.json["refresh_token"])

    response = change_password(app, current, current_password=account.password, status=200)

    assert response.json == {"success": True}
    assert password_is(db_engine, account, NEW_PASSWORD)
    assert stored_token_ids(db_engine, account) == {token_id(current.json["refresh_token"])}


def test_change_password_without_refresh_cookie_ends_every_session(
    make_auth_app, account, db_engine
):
    app = make_auth_app()
    log_in(app, account)
    current = log_in(app, account)
    present_refresh_cookie(app, None)

    response = change_password(app, current, current_password=account.password, status=200)

    assert response.json == {"success": True}
    assert password_is(db_engine, account, NEW_PASSWORD)
    assert stored_token_ids(db_engine, account) == set()
    assert audit_events(db_engine)[-1] == "AuthnPasswordChange"


@pytest.mark.parametrize("stale", ["expired", "deleted", "garbage"])
def test_change_password_with_stale_refresh_cookie_ends_every_session(
    make_auth_app, account, db_engine, stale
):
    app = make_auth_app()
    other = log_in(app, account)
    current = log_in(app, account)
    refresh_token = current.json["refresh_token"]
    with Session(db_engine) as session, session.begin():
        row = session.get(Token, token_id(refresh_token))
        if stale == "expired":
            session.execute(
                update(Token).where(Token.id == row.id).values(expires_at=utc_now().replace(2000))
            )
        elif stale == "deleted":
            session.delete(row)
    present_refresh_cookie(app, "not a token" if stale == "garbage" else refresh_token)

    change_password(app, current, current_password=account.password, status=200)

    assert password_is(db_engine, account, NEW_PASSWORD)
    assert stored_token_ids(db_engine, account) == set()
    assert token_id(other.json["refresh_token"]) not in stored_token_ids(db_engine, account)


@with_and_without_commit_veto
def test_change_password_with_wrong_current_password_changes_nothing_and_is_recorded(
    make_auth_app, account, db_engine, commit_veto
):
    app = make_auth_app(commit_veto=commit_veto)
    other = log_in(app, account)
    current = log_in(app, account)
    present_refresh_cookie(app, current.json["refresh_token"])

    response = change_password(app, current, current_password=WRONG_PASSWORD, status=403)

    assert response.json["success"] is False
    assert password_is(db_engine, account, account.password)
    assert stored_token_ids(db_engine, account) == {
        token_id(other.json["refresh_token"]),
        token_id(current.json["refresh_token"]),
    }
    assert audit_events(db_engine)[-1] == "AuthnPasswordChangeFail"
    assert "X-Tm" not in response.headers


def test_change_password_that_fails_after_setting_the_password_keeps_the_old_one(
    make_auth_app, account, db_engine
):
    app = make_auth_app(subscribers=((failing_subscriber, AuthnPasswordChange),))
    other = log_in(app, account)
    current = log_in(app, account)
    present_refresh_cookie(app, current.json["refresh_token"])

    response = change_password(app, current, current_password=account.password, status=403)

    assert response.json["success"] is False
    assert password_is(db_engine, account, account.password)
    assert token_id(other.json["refresh_token"]) in stored_token_ids(db_engine, account)
    recorded = audit_events(db_engine)
    assert recorded[-1] == "AuthnPasswordChangeFail"
    assert "AuthnPasswordChange" not in recorded


# --- revoking the other sessions ---


def test_revoking_other_tokens_that_fails_revokes_nothing(make_auth_app, account, db_engine):
    app = make_auth_app(subscribers=((failing_subscriber, AuthnRefreshTokensRevoked),))
    other = log_in(app, account)
    current = log_in(app, account)
    present_refresh_cookie(app, current.json["refresh_token"])

    app.delete_json(
        auth_url("users", "me", "tokens", "others"),
        {"password": account.password},
        headers=bearer(current),
        status=403,
    )

    assert token_id(other.json["refresh_token"]) in stored_token_ids(db_engine, account)
    assert audit_events(db_engine)[-1] == "AuthnRefreshTokenRevokeFail"


# --- refresh and logout: the cookie ---


def test_refresh_with_a_stale_cookie_deletes_the_cookie(make_auth_app, account, db_engine):
    app = make_auth_app()
    present_refresh_cookie(app, "tetnot-a-token")

    response = app.post_json(auth_url("token", "refresh"), {}, status=401)

    deletion = response.headers["Set-Cookie"]
    assert deletion.startswith(f"{REFRESH_COOKIE_NAME}=;")
    assert "Max-Age=0" in deletion
    assert f"Path={auth_url()}/" in deletion


def test_logout_deletes_the_cookie_where_cookie_attributes_put_it(
    make_auth_app, account, db_engine
):
    app = make_auth_app(
        cookie_attributes=CookieAttributes(name=REFRESH_COOKIE_NAME, path="/", domain="localhost")
    )
    current = log_in(app, account)
    assert "Domain=localhost" in current.headers["Set-Cookie"]
    present_refresh_cookie(app, current.json["refresh_token"])

    response = app.post_json(auth_url("logout"), {}, headers=bearer(current), status=200)

    deletion = response.headers["Set-Cookie"]
    assert deletion.startswith(f"{REFRESH_COOKIE_NAME}=;")
    assert "Path=/;" in deletion
    assert "Domain=localhost" in deletion
    assert stored_token_ids(db_engine, account) == set()


# --- TOTP setup ---


def test_totp_setup_that_fails_keeps_the_pending_secret(make_auth_app, account, db_engine):
    app = make_auth_app()
    current = log_in(app, account)
    setup_url = auth_url("mfa", "app", "setup")
    first = app.post_json(setup_url, {"method_type": "totp"}, headers=bearer(current))

    with patch.object(
        TetMultiFactorAuthenticationService,
        "generate_qr_img",
        side_effect=RuntimeError("no QR code"),
    ):
        app.post_json(setup_url, {"method_type": "totp"}, headers=bearer(current), status=500)

    code_for_first_secret = pyotp.TOTP(first.json["secret"]).now()
    verified = app.post_json(
        auth_url("mfa", "app", "verify"), {"token": code_for_first_secret}, headers=bearer(current)
    )
    assert verified.json == {"success": True}
