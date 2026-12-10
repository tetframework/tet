"""Logging out ends the session of the refresh token that is presented."""

import jwt

from tests.services.security.support import (
    REFRESH_COOKIE_NAME,
    SIGNING_KEY,
    audit_entries,
    bearer,
    log_in,
    present_refresh_cookie,
    stored_token_ids,
    token_id,
)
from tests.services.utils.urls import auth_url
from tet.util.clock import utc_now

LOGOUT = auth_url("logout")


def expired_access_token(account) -> dict[str, str]:
    claims = {"user_id": account.id, "exp": utc_now().timestamp() - 3600}
    return {"Authorization": f"Bearer {jwt.encode(claims, SIGNING_KEY, algorithm='HS256')}"}


def assert_cookie_deleted(response) -> None:
    deletion = response.headers["Set-Cookie"]
    assert deletion.startswith(f"{REFRESH_COOKIE_NAME}=;")
    assert "Max-Age=0" in deletion


def test_logout_needs_only_the_refresh_cookie(make_auth_app, account, db_engine):
    app = make_auth_app()
    other = log_in(app, account)
    current = log_in(app, account)
    present_refresh_cookie(app, current.json["refresh_token"])

    response = app.post_json(LOGOUT, {})

    assert response.json == {"success": True}
    assert_cookie_deleted(response)
    assert stored_token_ids(db_engine, account) == {token_id(other.json["refresh_token"])}
    assert audit_entries(db_engine)[-2:] == [
        ("AuthnCurrentRefreshTokenRevoked", str(account.id)),
        ("AuthnLogoutSuccess", str(account.id)),
    ]


def test_logout_works_after_the_access_token_expired(make_auth_app, account, db_engine):
    app = make_auth_app()
    current = log_in(app, account)
    present_refresh_cookie(app, current.json["refresh_token"])

    app.post_json(LOGOUT, {}, headers=expired_access_token(account), status=200)

    assert stored_token_ids(db_engine, account) == set()


def test_logout_takes_the_refresh_token_from_the_body(make_auth_app, account, db_engine):
    app = make_auth_app()
    current = log_in(app, account)
    present_refresh_cookie(app, None)

    app.post_json(LOGOUT, {"refresh_token": current.json["refresh_token"]}, headers=bearer(current))

    assert stored_token_ids(db_engine, account) == set()


def test_logout_without_any_token_is_unauthorized(make_auth_app, account, db_engine):
    app = make_auth_app()
    current = log_in(app, account)
    present_refresh_cookie(app, None)

    app.post_json(LOGOUT, {}, status=401)

    assert stored_token_ids(db_engine, account) == {token_id(current.json["refresh_token"])}


def test_logout_with_an_access_token_but_no_refresh_token_fails(make_auth_app, account, db_engine):
    app = make_auth_app()
    current = log_in(app, account)
    present_refresh_cookie(app, None)

    response = app.post_json(LOGOUT, {}, headers=bearer(current), status=403)

    assert response.json["success"] is False
    assert stored_token_ids(db_engine, account) == {token_id(current.json["refresh_token"])}
    assert audit_entries(db_engine)[-1] == ("AuthnLogoutFail", str(account.id))


def test_logout_with_a_stale_cookie_deletes_the_cookie(make_auth_app, account, db_engine):
    app = make_auth_app()
    current = log_in(app, account)
    present_refresh_cookie(app, "tetnot-a-token")

    response = app.post_json(LOGOUT, {}, headers=bearer(current), status=403)

    assert_cookie_deleted(response)
    assert stored_token_ids(db_engine, account) == {token_id(current.json["refresh_token"])}


def test_logout_ends_the_session_of_the_cookie_not_of_the_access_token(
    make_auth_app, account, db_engine
):
    app = make_auth_app()
    first = log_in(app, account)
    second = log_in(app, account)
    present_refresh_cookie(app, first.json["refresh_token"])

    app.post_json(LOGOUT, {}, headers=bearer(second))

    assert stored_token_ids(db_engine, account) == {token_id(second.json["refresh_token"])}
