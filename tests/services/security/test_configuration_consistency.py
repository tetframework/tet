"""Settings of set_token_authentication() that the code must honour everywhere."""

import jwt
import pytest
from pyramid.exceptions import ConfigurationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.models.accounts import OwnerToken
from tests.services.security.support import (
    REFRESH_COOKIE_NAME,
    SIGNING_KEY,
    audit_events,
    bearer,
    log_in,
    present_refresh_cookie,
    stored_token_ids,
    token_id,
)
from tests.services.utils.urls import auth_url
from tet.security.config import AuthLoginResult, CookieAttributes
from tet.util.clock import utc_now

# --- user_id_column ---


def owner_token_ids(engine, account) -> set[int]:
    with Session(engine) as session:
        return set(session.scalars(select(OwnerToken.id).where(OwnerToken.owner_id == account.id)))


def test_logout_revokes_the_token_of_a_model_with_another_user_column(
    make_auth_app, account, db_engine
):
    app = make_auth_app(long_term_token_model=OwnerToken, user_id_column="owner_id")
    other = log_in(app, account)
    current = log_in(app, account)
    present_refresh_cookie(app, current.json["refresh_token"])

    app.post_json(auth_url("logout"), {}, headers=bearer(current), status=200)

    assert owner_token_ids(db_engine, account) == {token_id(other.json["refresh_token"])}


def test_revoking_other_tokens_works_with_another_user_column(make_auth_app, account, db_engine):
    app = make_auth_app(long_term_token_model=OwnerToken, user_id_column="owner_id")
    log_in(app, account)
    current = log_in(app, account)
    present_refresh_cookie(app, current.json["refresh_token"])

    app.delete_json(
        auth_url("users", "me", "tokens", "others"),
        {"password": account.password},
        headers=bearer(current),
        status=200,
    )

    assert owner_token_ids(db_engine, account) == {token_id(current.json["refresh_token"])}


# --- AuthLoginResult.success ---


def test_login_callback_that_says_no_is_not_logged_in(make_auth_app, account, db_engine):
    def refusing_callback(request):
        return AuthLoginResult(user_id=account.id, named_identity=account.email, success=False)

    app = make_auth_app(login_callback=refusing_callback)

    response = log_in(app, account, status=401)

    assert "access_token" not in response.json
    assert stored_token_ids(db_engine, account) == set()
    assert audit_events(db_engine) == ["AuthnLoginFail"]


@pytest.mark.parametrize(
    "result, logged_in",
    [
        (AuthLoginResult(user_id=1), True),
        (AuthLoginResult(user_id=1, success=True), True),
        (AuthLoginResult(user_id=1, success=False), False),
        (AuthLoginResult(user_id=None), False),
        (AuthLoginResult(user_id=None, success=True), False),
    ],
)
def test_auth_login_result_is_true_only_for_a_user_that_was_not_refused(result, logged_in):
    assert bool(result) is logged_in


# --- access tokens must expire ---


def forge(**claims) -> dict[str, str]:
    """Sign claims with the application's key, as only the application can."""
    return {"Authorization": f"Bearer {jwt.encode(claims, SIGNING_KEY, algorithm='HS256')}"}


def test_access_token_without_expiry_is_refused(make_auth_app, account):
    app = make_auth_app()
    methods = auth_url("mfa", "methods")

    app.get(methods, headers=forge(user_id=account.id, exp=utc_now().timestamp() + 60), status=200)

    app.get(methods, headers=forge(user_id=account.id), status=403)


# --- cookie_attributes ---


def test_cookie_attributes_without_a_name_use_the_refresh_cookie_name(
    make_auth_app, account, db_engine
):
    app = make_auth_app(cookie_attributes=CookieAttributes(samesite="Strict"))

    response = log_in(app, account)

    cookie = response.headers["Set-Cookie"]
    assert cookie.startswith(f"{REFRESH_COOKIE_NAME}=")
    assert "SameSite=Strict" in cookie


@pytest.mark.parametrize(
    "overrides, match",
    [
        ({"cookie_attributes": CookieAttributes(name="another-name")}, "cookie_attributes"),
        ({"jwt_algorithm": "none"}, "jwt_algorithm"),
        ({"jwt_algorithm": "HS999"}, "jwt_algorithm"),
        ({"pwned_passwords_api_url": "http://hibp.invalid/range/"}, "pwned_passwords_api_url"),
        ({"pwned_passwords_api_url": "https://hibp.invalid/range"}, "pwned_passwords_api_url"),
    ],
    ids=["cookie-name", "alg-none", "alg-unknown", "hibp-not-https", "hibp-no-slash"],
)
def test_settings_that_cannot_work_are_refused_at_startup(make_auth_app, overrides, match):
    with pytest.raises(ConfigurationError, match=match):
        make_auth_app(**overrides)


@pytest.mark.parametrize(
    "overrides",
    [
        {
            "cookie_attributes": CookieAttributes(name="session-refresh"),
            "long_term_token_cookie_name": "session-refresh",
        },
        {"jwt_algorithm": "HS512"},
        {"pwned_passwords_api_url": "https://hibp.invalid/range/"},
    ],
    ids=["cookie-name", "alg", "hibp"],
)
def test_settings_that_work_are_accepted(make_auth_app, overrides):
    make_auth_app(**overrides)
