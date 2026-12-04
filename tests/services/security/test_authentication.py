import base64
import json
from datetime import timedelta
from unittest.mock import patch, MagicMock

import jwt as pyjwt
import pyotp
import pytest
import requests as req_lib
from pyramid.httpexceptions import (
    HTTPBadRequest,
    HTTPForbidden,
    HTTPInternalServerError,
    HTTPUnauthorized,
)
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from webtest import TestApp

from pyramid.exceptions import ConfigurationError

from tests.models.accounts import MultiFactorAuthenticationMethod, Token, User
from tests.services.constants import LOGIN_ENDPOINT, ACCESS_TOKEN_HEADER_NAME, HOME_ROUTE
from tests.services.utils.authentication import get_cookie
from tet.security.auth import TetAuthService
from tet.util.clock import utc_now
from tet.security.config import MultiFactorAuthMethodType, PasswordChangeData, TOTPData
from tet.security.mfa import TetMultiFactorAuthenticationService
from tet.security.tokens import TetTokenService


@pytest.fixture()
def pyramid_test_app(pyramid_app):
    return TestApp(pyramid_app)


@pytest.fixture()
def authentication_tokens(pyramid_test_app, capture_token, pyramid_request):
    data = json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"})
    response = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=data,
        content_type="application/json",
        status=200,
    )
    data = response.json
    refresh_token_cookie_name = pyramid_request.registry.tet_auth_long_term_token_cookie_name
    refresh_token = get_cookie(pyramid_test_app.cookiejar, refresh_token_cookie_name)
    access_token = data["access_token"]
    return refresh_token, access_token


def create_user(db_session: Session):
    user = db_session.scalars(
        select(User).where(User.email == "exampple2@invalid.invalid")
    ).one_or_none()
    if user:
        # Always reset password to known state
        user.password = "1234@abcd"
        db_session.flush()
        return user

    user = User(
        email="exampple2@invalid.invalid", name="example2", display_name="example2", is_admin=True
    )
    user.password = "1234@abcd"
    db_session.add(user)
    db_session.flush()
    return user


@pytest.fixture()
def token_service(pyramid_request):
    return pyramid_request.find_service(TetTokenService)


def test_create_user(db_session, pyramid_test_app):
    default_user = create_user(db_session)
    user = db_session.scalars(select(User).where(User.id == default_user.id)).first()
    assert user is not None


@pytest.fixture
def capture_token(monkeypatch, token_service, db_session):
    captured_data = {}

    create_long_term_token = TetTokenService.create_long_term_token
    create_short_term_jwt = TetTokenService.create_short_term_jwt

    def create_long_term_token_wrapper(*args, **kwargs):
        token = create_long_term_token(*args, **kwargs)
        captured_data["refresh_token"] = token
        return token

    def create_short_term_jwt_wrapper(*args, **kwargs):
        token = create_short_term_jwt(*args, **kwargs)
        captured_data["access_token"] = token
        return token

    monkeypatch.setattr(TetTokenService, "create_long_term_token", create_long_term_token_wrapper)
    monkeypatch.setattr(TetTokenService, "create_short_term_jwt", create_short_term_jwt_wrapper)
    return captured_data


def test_login_view_should_return_long_term_token(pyramid_test_app, capture_token, pyramid_request):
    data = json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"})
    response = pyramid_test_app.post(
        url=LOGIN_ENDPOINT,
        params=data,
        content_type="application/json",
        status=200,
    )
    assert response.status_code == 200
    # Validate the token captured by monkeypatch
    refresh_token_cookie_name = pyramid_request.registry.tet_auth_long_term_token_cookie_name
    refresh_token = get_cookie(pyramid_test_app.cookiejar, refresh_token_cookie_name)
    assert capture_token["refresh_token"] == refresh_token

    assert isinstance(refresh_token, str)
    assert len(refresh_token) > 0


def test_login_should_return_refresh_token_in_body(
    pyramid_test_app, capture_token, pyramid_request
):
    data = json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"})
    response = pyramid_test_app.post(
        url=LOGIN_ENDPOINT,
        params=data,
        content_type="application/json",
        status=200,
    )
    assert response.status_code == 200
    response_data = response.json
    assert "refresh_token" in response_data
    assert response_data["refresh_token"] == capture_token["refresh_token"]


def test_auth_should_return_access_token(pyramid_test_app, capture_token, pyramid_request):
    data = json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"})
    response = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=data,
        content_type="application/json",
        status=200,
    )
    assert response.status_code == 200
    response_data = response.json
    assert "success" in response_data
    assert "access_token" in response_data
    assert response_data["access_token"] == capture_token["access_token"]


def test_access_token_should_work_to_access_protected_route(
    authentication_tokens, pyramid_test_app
):
    refresh_token, access_token = authentication_tokens
    headers = {ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"}
    response = pyramid_test_app.get(HOME_ROUTE, headers=headers, status=200)

    assert response.status_code == 200
    assert "message" in response.json
    assert response.json["message"] == "Hello, World!"


def test_login_view_should_raise_401_when_identity_not_found_in_the_db(
    pyramid_test_app, pyramid_request
):
    response = pyramid_test_app.post(
        url=LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "invalid_user", "password": "wrong_password"}),
        content_type="application/json",
        status=401,
        expect_errors=True,
    )
    assert response.status_code == 401


def test_it_should_store_the_token_in_the_database(
    capture_token, pyramid_test_app, pyramid_request
):
    project_prefix = pyramid_request.registry.settings["project_prefix"]
    tet_token_service = TetTokenService(request=pyramid_request)
    data = json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"})
    response = pyramid_test_app.post(
        url=LOGIN_ENDPOINT,
        params=data,
        content_type="application/json",
        status=200,
    )
    data = response.json
    assert response.status_code == 200
    refresh_token_cookie_name = pyramid_request.registry.tet_auth_long_term_token_cookie_name
    refresh_token = get_cookie(pyramid_test_app.cookiejar, refresh_token_cookie_name)
    # Validate the token captured by monkeypatch
    assert capture_token["refresh_token"] == refresh_token
    assert capture_token["access_token"] == data["access_token"]
    assert isinstance(refresh_token, str)
    assert len(refresh_token) > 0

    token = tet_token_service.retrieve_and_validate_token(
        token=refresh_token, prefix=project_prefix
    )
    assert token is not None


def test_it_should_fail_to_access_the_protected_route_without_the_access_token(
    pyramid_test_app,
):
    response = pyramid_test_app.get(HOME_ROUTE, status=403, expect_errors=True)
    assert response.status_code == 403


def test_it_should_fail_to_access_the_protected_route_with_invalid_access_token(
    pyramid_test_app,
):
    headers = {
        ACCESS_TOKEN_HEADER_NAME: "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJ1c2VyX2lkIjoxLCJleHAiOjE3MzgwNjk5ODd9"
        ".oeTClyh2CDWH1eHJPuxlm8TwR4zzBK4QZkop17fROa"
    }
    response = pyramid_test_app.get(
        HOME_ROUTE,
        headers=headers,
        status=403,
        expect_errors=True,
    )
    assert response.status_code == 403


def test_verify_jwt_returns_none_for_expired_token(token_service, jwt_signing_key):
    """Expired JWT should return None, not raise."""
    secret = jwt_signing_key
    expired_payload = {
        "user_id": 1,
        "exp": utc_now() - timedelta(hours=1),
        "iat": utc_now() - timedelta(hours=2),
    }
    expired_token = pyjwt.encode(expired_payload, secret, algorithm="HS256")
    result = token_service.verify_jwt(expired_token)
    assert result is None


def test_verify_jwt_returns_none_for_invalid_signature(token_service):
    """JWT signed with wrong key should return None, not raise."""
    wrong_payload = {
        "user_id": 1,
        "exp": utc_now() + timedelta(hours=1),
        "iat": utc_now(),
    }
    bad_token = pyjwt.encode(
        wrong_payload, "wrong-secret-key-at-least-32-bytes!", algorithm="HS256"
    )
    result = token_service.verify_jwt(bad_token)
    assert result is None


def test_verify_jwt_returns_none_for_malformed_token(token_service):
    """Completely malformed token should return None, not raise."""
    result = token_service.verify_jwt("not.a.valid.jwt.token")
    assert result is None


def test_refresh_token_endpoint_returns_401_when_no_token(pyramid_test_app):
    """Missing refresh token should return 401."""
    response = pyramid_test_app.post(
        "/api/v1/auth/token/refresh",
        params=json.dumps({}),
        content_type="application/json",
        status=401,
        expect_errors=True,
    )
    assert response.status_code == 401


def test_refresh_token_from_request_body(pyramid_test_app, capture_token, pyramid_request):
    """Refresh token should be accepted from request body as well as cookie."""
    # First login to get a refresh token
    data = json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"})
    login_response = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=data,
        content_type="application/json",
        status=200,
    )
    refresh_token = login_response.json["refresh_token"]

    # Clear cookies so it must come from request body
    pyramid_test_app.cookiejar.clear()

    response = pyramid_test_app.post(
        "/api/v1/auth/token/refresh",
        params=json.dumps({"refresh_token": refresh_token}),
        content_type="application/json",
        status=200,
    )
    assert response.status_code == 200
    assert "access_token" in response.json
    assert response.json["success"] is True


def test_breach_api_timeout_graceful_degradation(pyramid_request):
    """Breach API timeout should return False, not crash."""
    pyramid_request.registry.tet_auth_pwned_passwords_api_url = (
        "https://api.pwnedpasswords.com/range/"
    )
    auth_service = TetAuthService(request=pyramid_request)

    with patch("tet.security.auth.requests.get", side_effect=req_lib.ConnectionError("timeout")):
        result = auth_service.is_password_breached("test_password_123")
    assert result is False


# --- Token validation edge cases ---


def test_retrieve_token_with_invalid_prefix(token_service, pyramid_request):
    """Token with wrong prefix should raise ValueError."""
    with pytest.raises(ValueError, match="Invalid token prefix"):
        token_service.retrieve_and_validate_token(token="WRONG_PREFIX_ABC123", prefix="tet")


def test_retrieve_token_not_found_in_db(token_service, capture_token, pyramid_request, db_session):
    """Token ID not in DB should raise ValueError."""
    # Create a valid-looking token with a non-existent ID
    import secrets
    from tet.security.config import TOKEN_ID_BYTE_LENGTH

    prefix = pyramid_request.registry.settings["project_prefix"]
    fake_id = (999999).to_bytes(TOKEN_ID_BYTE_LENGTH, "little")
    fake_secret = secrets.token_bytes(32)
    payload = fake_id + fake_secret
    fake_token = f"{prefix}{payload.hex().upper()}"

    with pytest.raises(ValueError, match="Token not found"):
        token_service.retrieve_and_validate_token(token=fake_token, prefix=prefix)


def test_retrieve_token_with_wrong_secret(
    token_service, capture_token, pyramid_request, db_session
):
    """Token with wrong secret should raise ValueError."""
    import secrets
    from tet.security.config import TOKEN_ID_BYTE_LENGTH

    prefix = pyramid_request.registry.settings["project_prefix"]
    user = create_user(db_session)

    # Create a real token to get a valid token ID
    real_token = token_service.create_long_term_token(user_id=user.id, project_prefix=prefix)
    payload_hex = real_token[len(prefix) :]
    payload_bytes = bytes.fromhex(payload_hex)
    token_id_bytes = payload_bytes[:TOKEN_ID_BYTE_LENGTH]

    # Replace the secret with garbage
    wrong_secret = secrets.token_bytes(32)
    tampered_payload = token_id_bytes + wrong_secret
    tampered_token = f"{prefix}{tampered_payload.hex().upper()}"

    with pytest.raises(ValueError, match="Invalid token"):
        token_service.retrieve_and_validate_token(token=tampered_token, prefix=prefix)


def test_create_short_term_jwt_requires_user_id(token_service):
    """create_short_term_jwt should raise ValueError when user_id is falsy."""
    with pytest.raises(ValueError, match="User ID is required"):
        token_service.create_short_term_jwt(None)


# --- Auth service tests ---


@pytest.fixture()
def auth_service(pyramid_request):
    return pyramid_request.find_service(TetAuthService)


def test_validate_and_create_jwt(
    auth_service, capture_token, pyramid_test_app, pyramid_request, db_session
):
    """validate_and_create_jwt should return a valid JWT from a refresh token."""
    create_user(db_session)
    data = json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"})
    login_response = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=data,
        content_type="application/json",
        status=200,
    )
    refresh_token = login_response.json["refresh_token"]
    access_token = auth_service.validate_and_create_jwt(refresh_token=refresh_token)
    assert access_token is not None
    assert isinstance(access_token, str)


def test_validate_and_create_jwt_invalid_token_raises_401(auth_service):
    """Invalid refresh token should raise HTTPUnauthorized."""
    with pytest.raises(HTTPUnauthorized):
        auth_service.validate_and_create_jwt(refresh_token="tet_INVALID_TOKEN_DATA")


def test_verify_password(auth_service, db_session):
    """verify_password should delegate to user model."""
    user = create_user(db_session)
    # The test User model uses validate_password (from UserPasswordMixin),
    # but TetAuthService.verify_password calls user.verify_password.
    # Downstream apps must provide verify_password on their user model.
    user.verify_password = user.validate_password
    assert auth_service.verify_password(user=user, password="1234@abcd") is True
    assert auth_service.verify_password(user=user, password="wrong") is False


def test_get_current_user(auth_service, db_session):
    """get_current_user should return the user or None."""
    user = create_user(db_session)
    found = auth_service.get_current_user(user.id)
    assert found is not None
    assert found.id == user.id

    not_found = auth_service.get_current_user(999999)
    assert not_found is None


def test_assess_password_strength():
    """Password strength scoring."""
    assert TetAuthService.assess_password_strength("") == 0
    assert TetAuthService.assess_password_strength("short") == 1
    assert TetAuthService.assess_password_strength("a_long_enough_pw") == 5


def test_is_password_breached_returns_true_when_found(pyramid_request):
    """Should return True when password hash suffix is found in API response."""
    pyramid_request.registry.tet_auth_pwned_passwords_api_url = (
        "https://api.pwnedpasswords.com/range/"
    )
    auth_service = TetAuthService(request=pyramid_request)

    # SHA1 of "password" starts with 5BAA6 -> suffix is 1E4C9B93F3F0682250B6CF8331B7EE68FD8
    import hashlib

    sha1 = hashlib.sha1(b"password").hexdigest().upper()
    suffix = sha1[5:]

    mock_response = MagicMock()
    mock_response.text = f"{suffix}:12345\nOTHERHASH:1"
    mock_response.raise_for_status = MagicMock()

    with patch("tet.security.auth.requests.get", return_value=mock_response):
        assert auth_service.is_password_breached("password") is True


def test_is_password_breached_returns_false_when_not_found(pyramid_request):
    """Should return False when password hash suffix is not in API response."""
    pyramid_request.registry.tet_auth_pwned_passwords_api_url = (
        "https://api.pwnedpasswords.com/range/"
    )
    auth_service = TetAuthService(request=pyramid_request)

    mock_response = MagicMock()
    mock_response.text = (
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA0:1\nBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB0:2"
    )
    mock_response.raise_for_status = MagicMock()

    with patch("tet.security.auth.requests.get", return_value=mock_response):
        assert auth_service.is_password_breached("test_password_unique_42") is False


def test_change_password_success(auth_service, db_session):
    """Successful password change."""
    user = create_user(db_session)
    user.verify_password = user.validate_password
    payload = PasswordChangeData(
        current_password="1234@abcd", new_password="new_secure_password_123"
    )

    with patch.object(auth_service, "is_password_breached", return_value=False):
        result = auth_service.change_password(payload=payload, user=user)
    assert result is True


def test_change_password_wrong_current_password(auth_service, db_session):
    """Wrong current password should raise ValueError."""
    user = create_user(db_session)
    user.verify_password = user.validate_password
    payload = PasswordChangeData(
        current_password="wrong_password", new_password="new_secure_password_123"
    )

    with patch.object(auth_service, "is_password_breached", return_value=False):
        with pytest.raises(ValueError, match="INVALID_CREDENTIALS"):
            auth_service.change_password(payload=payload, user=user)


def test_change_password_too_short(auth_service, db_session):
    """Password shorter than MIN_PASSWORD_LENGTH should fail validation."""
    user = create_user(db_session)
    user.verify_password = user.validate_password
    payload = PasswordChangeData(current_password="1234@abcd", new_password="short")

    with patch.object(auth_service, "is_password_breached", return_value=False):
        with pytest.raises(
            ValueError, match="PASSWORD_STRENGTH_TOO_WEAK|INCORRECT_PASSWORD_LENGTH"
        ):
            auth_service.change_password(payload=payload, user=user)


def test_change_password_breached(auth_service, db_session):
    """Breached password should raise ValueError."""
    user = create_user(db_session)
    payload = PasswordChangeData(
        current_password="1234@abcd", new_password="new_secure_password_123"
    )

    with patch.object(auth_service, "is_password_breached", return_value=True):
        with pytest.raises(ValueError, match="PASSWORD_LEAKED"):
            auth_service.change_password(payload=payload, user=user)


# --- View endpoint integration tests ---


def _set_refresh_cookie(test_app, refresh_token, cookie_name="refresh-token"):
    """Manually set the refresh token cookie to work around webtest domain matching."""
    test_app.set_cookie(cookie_name, refresh_token)


def test_refresh_token_from_cookie(pyramid_test_app, capture_token, pyramid_request):
    """Refresh token in cookie should work for token refresh."""
    data = json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"})
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=data,
        content_type="application/json",
        status=200,
    )
    refresh_token = login_resp.json["refresh_token"]

    # Webtest has domain matching issues with localhost, so set cookie manually
    pyramid_test_app.cookiejar.clear()
    _set_refresh_cookie(pyramid_test_app, refresh_token)

    response = pyramid_test_app.post(
        "/api/v1/auth/token/refresh",
        params=json.dumps({}),
        content_type="application/json",
        status=200,
    )
    assert response.json["success"] is True
    assert "access_token" in response.json


def test_login_mfa_required_returns_mfa_flag(
    pyramid_test_app, capture_token, pyramid_request, db_session
):
    """When MFA is enabled and no TOTP token provided, should return mfa_required."""
    create_user(db_session)
    from tet.security.mfa import TetMultiFactorAuthenticationService

    with patch.object(
        TetMultiFactorAuthenticationService, "is_totp_mfa_enabled", return_value=True
    ):
        data = json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"})
        response = pyramid_test_app.post(
            LOGIN_ENDPOINT,
            params=data,
            content_type="application/json",
            status=200,
        )
    assert response.json["success"] is True
    assert response.json.get("mfa_required") is True
    assert "access_token" not in response.json


def test_logout_endpoint(pyramid_test_app, capture_token, pyramid_request, db_session):
    """Logout should succeed for an authenticated user."""
    create_user(db_session)
    data = json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"})
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=data,
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]
    refresh_token = login_resp.json["refresh_token"]

    # Set cookie manually for webtest domain compatibility
    _set_refresh_cookie(pyramid_test_app, refresh_token)

    response = pyramid_test_app.post(
        "/api/v1/auth/logout",
        headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
        content_type="application/json",
        status=200,
    )
    assert response.json["success"] is True


def test_change_password_endpoint(pyramid_test_app, capture_token, pyramid_request, db_session):
    """Change password via HTTP endpoint."""
    data = json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"})
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=data,
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]
    refresh_token = login_resp.json["refresh_token"]
    _set_refresh_cookie(pyramid_test_app, refresh_token)

    # Mock change_password to avoid actual DB mutation (unit-tested separately above)
    with (
        patch.object(TetAuthService, "change_password", return_value=True),
        patch.object(TetTokenService, "delete_other_tokens"),
    ):
        response = pyramid_test_app.post(
            "/api/v1/auth/users/me/password",
            params=json.dumps(
                {
                    "currentPassword": "1234@abcd",
                    "newPassword": "new_secure_password_123",
                }
            ),
            headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
            content_type="application/json",
            status=200,
        )
    assert response.json["success"] is True


def test_change_password_endpoint_wrong_current(
    pyramid_test_app, capture_token, pyramid_request, db_session
):
    """Change password with wrong current password should return 403."""
    data = json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"})
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=data,
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]
    refresh_token = login_resp.json["refresh_token"]
    _set_refresh_cookie(pyramid_test_app, refresh_token)

    with patch.object(
        TetAuthService, "change_password", side_effect=ValueError("INVALID_CREDENTIALS")
    ):
        response = pyramid_test_app.post(
            "/api/v1/auth/users/me/password",
            params=json.dumps(
                {
                    "currentPassword": "wrong_password",
                    "newPassword": "new_secure_password_123",
                }
            ),
            headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
            content_type="application/json",
            status=403,
            expect_errors=True,
        )
    assert response.status_code == 403


# --- MFA / TOTP service tests ---


@pytest.fixture()
def mfa_service(pyramid_request):
    return pyramid_request.find_service(TetMultiFactorAuthenticationService)


def _cleanup_mfa_methods(db_session, user_id):
    """Remove all MFA methods for a user to avoid unique constraint violations."""
    db_session.execute(
        delete(MultiFactorAuthenticationMethod).where(
            MultiFactorAuthenticationMethod.user_id == user_id
        )
    )
    db_session.flush()


@pytest.fixture()
def clean_mfa(db_engine):
    """Clean up all MFA methods via committed transaction (visible to webtest)."""
    from sqlalchemy import text

    with db_engine.connect() as conn:
        conn.execute(text("DELETE FROM multi_factor_authentication_method"))
        conn.commit()
    yield
    with db_engine.connect() as conn:
        conn.execute(text("DELETE FROM multi_factor_authentication_method"))
        conn.commit()


def test_verify_totp_valid_token():
    """verify_totp should return True for a currently valid token."""
    secret = pyotp.random_base32()
    token = pyotp.TOTP(secret).now()
    assert TetMultiFactorAuthenticationService.verify_totp(secret=secret, token=token) is True


def test_verify_totp_invalid_token():
    """verify_totp should return False for an invalid token."""
    secret = pyotp.random_base32()
    assert TetMultiFactorAuthenticationService.verify_totp(secret=secret, token="000000") is False


def test_create_mfa_method(mfa_service, db_session):
    """create_method should persist a new MFA method."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)

    method = mfa_service.create_method(
        method_type=MultiFactorAuthMethodType.TOTP,
        user_id=user.id,
        data={"secret": "test_secret"},
    )
    assert method is not None
    assert method.method_type == MultiFactorAuthMethodType.TOTP
    assert method.user_id == user.id
    assert method.data == {"secret": "test_secret"}
    assert method.is_active is False
    assert method.verified is False


def test_get_method_unverified(mfa_service, db_session):
    """get_method should find an unverified method."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)

    mfa_service.create_method(
        method_type=MultiFactorAuthMethodType.TOTP,
        user_id=user.id,
        data={"secret": "test_secret"},
    )
    found = mfa_service.get_method(
        user_id=user.id,
        method_type=MultiFactorAuthMethodType.TOTP,
        is_active=False,
        verified=False,
    )
    assert found is not None
    assert found.user_id == user.id


def test_get_method_returns_none_when_not_found(mfa_service, db_session):
    """get_method should return None when no matching method exists."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)

    result = mfa_service.get_method(
        user_id=user.id,
        method_type=MultiFactorAuthMethodType.TOTP,
        is_active=True,
        verified=True,
    )
    assert result is None


def test_is_totp_mfa_enabled_false(mfa_service, db_session):
    """is_totp_mfa_enabled should return False when no active TOTP exists."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)
    assert mfa_service.is_totp_mfa_enabled(user_id=user.id) is False


def test_is_totp_mfa_enabled_true(mfa_service, db_session):
    """is_totp_mfa_enabled should return True when active verified TOTP exists."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)

    method = mfa_service.create_method(
        method_type=MultiFactorAuthMethodType.TOTP,
        user_id=user.id,
        data={"secret": pyotp.random_base32()},
    )
    method.is_active = True
    method.verified = True
    db_session.flush()

    assert mfa_service.is_totp_mfa_enabled(user_id=user.id) is True


def test_get_active_methods_by_user_id(mfa_service, db_session):
    """get_active_methods_by_user_id should return only active+verified methods."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)

    method = mfa_service.create_method(
        method_type=MultiFactorAuthMethodType.TOTP,
        user_id=user.id,
        data={"secret": pyotp.random_base32()},
    )

    # Inactive method should not be returned
    methods = mfa_service.get_active_methods_by_user_id(user_id=user.id)
    assert len(methods) == 0

    # Activate it
    method.is_active = True
    method.verified = True
    db_session.flush()

    methods = mfa_service.get_active_methods_by_user_id(user_id=user.id)
    assert len(methods) == 1
    assert methods[0].method_type == MultiFactorAuthMethodType.TOTP


def test_disable_method(mfa_service, db_session):
    """disable_method should deactivate and unverify the method."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)

    method = mfa_service.create_method(
        method_type=MultiFactorAuthMethodType.TOTP,
        user_id=user.id,
        data={"secret": "test_secret"},
    )
    method.is_active = True
    method.verified = True
    db_session.flush()

    mfa_service.disable_method(user_id=user.id, method_type=MultiFactorAuthMethodType.TOTP)
    db_session.flush()

    active = mfa_service.get_method(
        user_id=user.id,
        method_type=MultiFactorAuthMethodType.TOTP,
        is_active=True,
        verified=True,
    )
    assert active is None


def test_handle_totp_setup(mfa_service, db_session):
    """handle_totp_setup should create a TOTP method and return secret + QR code."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)
    user.display_name = "Test User"
    db_session.flush()

    result = mfa_service.handle_totp_setup(user=user, project_prefix="tet")
    assert "secret" in result
    assert "qr_code" in result
    assert result["qr_code"].startswith("data:image/svg+xml;base64,")
    assert len(result["secret"]) > 0


def test_handle_totp_verify_success(mfa_service, db_session):
    """handle_totp_verify should activate the method on valid TOTP token."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)
    user.display_name = "Test User"
    db_session.flush()

    setup_result = mfa_service.handle_totp_setup(user=user, project_prefix="tet")
    secret = setup_result["secret"]

    # Generate a valid TOTP token for the current time
    valid_token = pyotp.TOTP(secret).now()

    result = mfa_service.handle_totp_verify(
        user_id=user.id,
        token=valid_token,
    )
    assert result["success"] is True

    # Method should now be active and verified
    method = mfa_service.get_method(
        user_id=user.id,
        method_type=MultiFactorAuthMethodType.TOTP,
        is_active=True,
        verified=True,
    )
    assert method is not None


def test_handle_totp_verify_invalid_token(mfa_service, db_session):
    """handle_totp_verify should raise HTTPForbidden on invalid TOTP token."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)
    user.display_name = "Test User"
    db_session.flush()

    mfa_service.handle_totp_setup(user=user, project_prefix="tet")

    with pytest.raises(HTTPForbidden):
        mfa_service.handle_totp_verify(
            user_id=user.id,
            token="000000",
        )


def test_handle_totp_verify_no_method(mfa_service, db_session):
    """handle_totp_verify should raise HTTPForbidden when no unverified method exists."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)

    with pytest.raises(HTTPForbidden):
        mfa_service.handle_totp_verify(
            user_id=user.id,
            token="123456",
        )


def test_handle_totp_verify_missing_secret_in_db(mfa_service, db_session):
    """handle_totp_verify should raise HTTPBadRequest when DB record has no secret."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)
    user.display_name = "Test User"
    db_session.flush()

    mfa_service.create_method(
        method_type=MultiFactorAuthMethodType.TOTP,
        user_id=user.id,
        data={},
    )

    with pytest.raises(HTTPBadRequest):
        mfa_service.handle_totp_verify(
            user_id=user.id,
            token="123456",
        )


def test_handle_totp_challenge_success(mfa_service, db_session, pyramid_request):
    """handle_totp_challenge should verify TOTP and return access + refresh tokens."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)

    secret = pyotp.random_base32()
    method = mfa_service.create_method(
        method_type=MultiFactorAuthMethodType.TOTP,
        user_id=user.id,
        data={"secret": secret},
    )
    method.is_active = True
    method.verified = True
    db_session.flush()

    # Set up request body for the event notification
    pyramid_request.body = json.dumps({"user_identity": "exampple2@invalid.invalid"}).encode(
        "utf-8"
    )
    pyramid_request.content_type = "application/json"

    valid_token = pyotp.TOTP(secret).now()
    result = mfa_service.handle_totp_challenge(
        user_id=user.id,
        totp_token=valid_token,
    )
    assert result["success"] is True
    assert "access_token" in result
    assert "refresh_token" in result


def test_handle_totp_challenge_invalid_token(mfa_service, db_session):
    """handle_totp_challenge should raise HTTPForbidden on invalid TOTP."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)

    secret = pyotp.random_base32()
    method = mfa_service.create_method(
        method_type=MultiFactorAuthMethodType.TOTP,
        user_id=user.id,
        data={"secret": secret},
    )
    method.is_active = True
    method.verified = True
    db_session.flush()

    with pytest.raises(HTTPForbidden):
        mfa_service.handle_totp_challenge(
            user_id=user.id,
            totp_token="000000",
        )


def test_handle_totp_challenge_no_method(mfa_service, db_session):
    """handle_totp_challenge should raise HTTPForbidden when no active method exists."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)

    with pytest.raises(HTTPForbidden):
        mfa_service.handle_totp_challenge(
            user_id=user.id,
            totp_token="123456",
        )


def test_handle_totp_challenge_missing_secret_in_data(mfa_service, db_session):
    """handle_totp_challenge should raise HTTPBadRequest when method data has no secret."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)

    method = mfa_service.create_method(
        method_type=MultiFactorAuthMethodType.TOTP,
        user_id=user.id,
        data={},  # No secret
    )
    method.is_active = True
    method.verified = True
    db_session.flush()

    with pytest.raises(HTTPBadRequest):
        mfa_service.handle_totp_challenge(
            user_id=user.id,
            totp_token="123456",
        )


def test_generate_qr_img():
    """generate_qr_img should return a base64-encoded SVG."""

    class FakeUser:
        display_name = "Test User"

    secret = pyotp.random_base32()
    data = TOTPData(secret=secret, issuer="test")

    result = TetMultiFactorAuthenticationService.generate_qr_img(
        user=FakeUser(),
        mfa_secret=secret,
        data=data,
    )
    decoded = base64.b64decode(result)
    assert b"svg" in decoded.lower()


# --- MFA view integration tests ---


def test_mfa_setup_and_verify_flow(pyramid_test_app, capture_token, pyramid_request, clean_mfa):
    """Full TOTP setup + verify flow through HTTP endpoints."""
    # Login to get access token
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]
    auth_headers = {ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"}

    # Setup TOTP
    setup_resp = pyramid_test_app.post(
        "/api/v1/auth/mfa/app/setup",
        params=json.dumps({"method_type": "totp"}),
        headers=auth_headers,
        content_type="application/json",
        status=200,
    )
    secret = setup_resp.json["secret"]
    assert "qr_code" in setup_resp.json
    assert setup_resp.json["qr_code"].startswith("data:image/svg+xml;base64,")

    # Generate valid TOTP token and verify
    valid_token = pyotp.TOTP(secret).now()
    verify_resp = pyramid_test_app.post(
        "/api/v1/auth/mfa/app/verify",
        params=json.dumps({"token": valid_token}),
        headers=auth_headers,
        content_type="application/json",
        status=200,
    )
    assert verify_resp.json["success"] is True


def test_mfa_get_methods_returns_active(
    pyramid_test_app, capture_token, pyramid_request, clean_mfa
):
    """GET /mfa/methods should list active MFA methods after setup+verify."""
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]
    auth_headers = {ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"}

    # Setup + verify TOTP
    setup_resp = pyramid_test_app.post(
        "/api/v1/auth/mfa/app/setup",
        params=json.dumps({"method_type": "totp"}),
        headers=auth_headers,
        content_type="application/json",
        status=200,
    )
    secret = setup_resp.json["secret"]
    valid_token = pyotp.TOTP(secret).now()
    pyramid_test_app.post(
        "/api/v1/auth/mfa/app/verify",
        params=json.dumps({"token": valid_token}),
        headers=auth_headers,
        content_type="application/json",
        status=200,
    )

    # Check methods
    methods_resp = pyramid_test_app.get(
        "/api/v1/auth/mfa/methods",
        headers=auth_headers,
        status=200,
    )
    assert "method_types" in methods_resp.json
    assert "totp" in methods_resp.json["method_types"]


def test_mfa_disable_method(pyramid_test_app, capture_token, pyramid_request, clean_mfa):
    """POST /mfa/app/disable should deactivate a TOTP method."""
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]
    auth_headers = {ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"}

    # Setup + verify TOTP
    setup_resp = pyramid_test_app.post(
        "/api/v1/auth/mfa/app/setup",
        params=json.dumps({"method_type": "totp"}),
        headers=auth_headers,
        content_type="application/json",
        status=200,
    )
    secret = setup_resp.json["secret"]
    valid_token = pyotp.TOTP(secret).now()
    pyramid_test_app.post(
        "/api/v1/auth/mfa/app/verify",
        params=json.dumps({"token": valid_token}),
        headers=auth_headers,
        content_type="application/json",
        status=200,
    )

    # Disable TOTP
    disable_resp = pyramid_test_app.post(
        "/api/v1/auth/mfa/app/disable",
        params=json.dumps({"method_type": "totp", "password": "1234@abcd"}),
        headers=auth_headers,
        content_type="application/json",
        status=200,
    )
    assert disable_resp.json["success"] is True

    # Verify it's gone
    methods_resp = pyramid_test_app.get(
        "/api/v1/auth/mfa/methods",
        headers=auth_headers,
        status=200,
    )
    assert "totp" not in methods_resp.json.get("method_types", [])


def test_login_with_totp_challenge(pyramid_test_app, capture_token, pyramid_request, clean_mfa):
    """Login with TOTP token should succeed when MFA is enabled."""
    # Login without MFA first
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]
    auth_headers = {ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"}

    # Setup + verify TOTP
    setup_resp = pyramid_test_app.post(
        "/api/v1/auth/mfa/app/setup",
        params=json.dumps({"method_type": "totp"}),
        headers=auth_headers,
        content_type="application/json",
        status=200,
    )
    secret = setup_resp.json["secret"]
    valid_token = pyotp.TOTP(secret).now()
    pyramid_test_app.post(
        "/api/v1/auth/mfa/app/verify",
        params=json.dumps({"token": valid_token}),
        headers=auth_headers,
        content_type="application/json",
        status=200,
    )

    # Now login with TOTP - generate a fresh token
    totp_token = pyotp.TOTP(secret).now()
    mfa_login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps(
            {
                "user_identity": "exampple2@invalid.invalid",
                "password": "1234@abcd",
                "totp_token": totp_token,
            }
        ),
        content_type="application/json",
        status=200,
    )
    assert mfa_login_resp.json["success"] is True
    assert "access_token" in mfa_login_resp.json
    assert "refresh_token" in mfa_login_resp.json


def test_login_without_totp_returns_mfa_required(
    pyramid_test_app, capture_token, pyramid_request, clean_mfa
):
    """Login without TOTP token should return mfa_required when MFA is enabled."""
    # Login and setup TOTP
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]
    auth_headers = {ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"}

    setup_resp = pyramid_test_app.post(
        "/api/v1/auth/mfa/app/setup",
        params=json.dumps({"method_type": "totp"}),
        headers=auth_headers,
        content_type="application/json",
        status=200,
    )
    secret = setup_resp.json["secret"]
    valid_token = pyotp.TOTP(secret).now()
    pyramid_test_app.post(
        "/api/v1/auth/mfa/app/verify",
        params=json.dumps({"token": valid_token}),
        headers=auth_headers,
        content_type="application/json",
        status=200,
    )

    # Login WITHOUT totp_token -> should get mfa_required
    mfa_login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps(
            {
                "user_identity": "exampple2@invalid.invalid",
                "password": "1234@abcd",
            }
        ),
        content_type="application/json",
        status=200,
    )
    assert mfa_login_resp.json["success"] is True
    assert mfa_login_resp.json.get("mfa_required") is True
    assert "access_token" not in mfa_login_resp.json


# --- MFA service error path tests ---


def test_handle_totp_verify_key_error(mfa_service, db_session):
    """KeyError in handle_totp_verify should raise HTTPBadRequest."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)
    user.display_name = "Test User"
    db_session.flush()

    mfa_service.handle_totp_setup(user=user, project_prefix="tet")

    with patch.object(
        TetMultiFactorAuthenticationService, "verify_totp", side_effect=KeyError("missing")
    ):
        with pytest.raises(HTTPBadRequest):
            mfa_service.handle_totp_verify(
                user_id=user.id,
                token="123456",
            )


def test_handle_totp_verify_generic_exception(mfa_service, db_session):
    """Generic exception in handle_totp_verify should raise HTTPInternalServerError."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)
    user.display_name = "Test User"
    db_session.flush()

    mfa_service.handle_totp_setup(user=user, project_prefix="tet")

    with patch.object(
        TetMultiFactorAuthenticationService, "verify_totp", side_effect=RuntimeError("unexpected")
    ):
        with pytest.raises(HTTPInternalServerError):
            mfa_service.handle_totp_verify(
                user_id=user.id,
                token="123456",
            )


def test_handle_totp_setup_generic_exception(mfa_service, db_session):
    """Generic exception in handle_totp_setup should raise, so that nothing is committed."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)

    with (
        patch.object(
            TetMultiFactorAuthenticationService,
            "_create_totp_data",
            side_effect=RuntimeError("fail"),
        ),
        pytest.raises(HTTPInternalServerError),
    ):
        mfa_service.handle_totp_setup(user=user, project_prefix="tet")


# --- View error path tests ---


def test_refresh_token_with_no_body(pyramid_test_app):
    """refresh_token with empty body and no cookie should hit except path and return 401."""
    pyramid_test_app.cookiejar.clear()
    response = pyramid_test_app.post(
        "/api/v1/auth/token/refresh",
        status=401,
        expect_errors=True,
    )
    assert response.status_code == 401


def test_refresh_token_with_non_object_json_body(pyramid_test_app):
    """A JSON body that is not an object carries no refresh token: 401, not 500."""
    pyramid_test_app.cookiejar.clear()
    response = pyramid_test_app.post(
        "/api/v1/auth/token/refresh",
        params=json.dumps(["refresh_token"]),
        content_type="application/json",
        status=401,
        expect_errors=True,
    )
    assert response.status_code == 401


def test_login_key_error_returns_400(pyramid_test_app, capture_token, pyramid_request):
    """KeyError inside login try block should return 400."""
    with patch.object(TetTokenService, "create_long_term_token", side_effect=KeyError("field")):
        response = pyramid_test_app.post(
            LOGIN_ENDPOINT,
            params=json.dumps(
                {"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}
            ),
            content_type="application/json",
            status=400,
            expect_errors=True,
        )
    assert response.status_code == 400


def test_login_generic_exception_returns_500(pyramid_test_app, capture_token, pyramid_request):
    """Generic exception inside login try block should return 500."""
    with patch.object(
        TetTokenService, "create_long_term_token", side_effect=RuntimeError("unexpected")
    ):
        response = pyramid_test_app.post(
            LOGIN_ENDPOINT,
            params=json.dumps(
                {"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}
            ),
            content_type="application/json",
            status=500,
            expect_errors=True,
        )
    assert response.status_code == 500


def test_logout_unauthenticated_returns_401(pyramid_test_app):
    """Logout without authentication should return 401 (user not found)."""
    pyramid_test_app.cookiejar.clear()
    response = pyramid_test_app.post(
        "/api/v1/auth/logout",
        content_type="application/json",
        status=401,
        expect_errors=True,
    )
    assert response.status_code == 401


def test_logout_db_error_returns_403(pyramid_test_app, capture_token, pyramid_request):
    """SQLAlchemy error during logout should return 403."""
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]
    refresh_token = login_resp.json["refresh_token"]
    _set_refresh_cookie(pyramid_test_app, refresh_token)

    with patch.object(TetTokenService, "delete_token", side_effect=SQLAlchemyError("db error")):
        response = pyramid_test_app.post(
            "/api/v1/auth/logout",
            headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
            content_type="application/json",
            status=403,
            expect_errors=True,
        )
    assert response.status_code == 403


def test_logout_generic_exception_returns_403(pyramid_test_app, capture_token, pyramid_request):
    """Generic exception during logout should return 403."""
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]
    refresh_token = login_resp.json["refresh_token"]
    _set_refresh_cookie(pyramid_test_app, refresh_token)

    with patch.object(TetTokenService, "delete_token", side_effect=RuntimeError("unexpected")):
        response = pyramid_test_app.post(
            "/api/v1/auth/logout",
            headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
            content_type="application/json",
            status=403,
            expect_errors=True,
        )
    assert response.status_code == 403


def test_change_password_http_exception(pyramid_test_app, capture_token, pyramid_request):
    """HTTPException during change_password should be re-raised."""
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]
    refresh_token = login_resp.json["refresh_token"]
    _set_refresh_cookie(pyramid_test_app, refresh_token)

    with patch.object(TetAuthService, "change_password", side_effect=HTTPUnauthorized()):
        response = pyramid_test_app.post(
            "/api/v1/auth/users/me/password",
            params=json.dumps({"currentPassword": "x", "newPassword": "new_pw_123456"}),
            headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
            content_type="application/json",
            status=401,
            expect_errors=True,
        )
    assert response.status_code == 401


def test_change_password_generic_exception(pyramid_test_app, capture_token, pyramid_request):
    """Generic exception during change_password should return 403."""
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]
    refresh_token = login_resp.json["refresh_token"]
    _set_refresh_cookie(pyramid_test_app, refresh_token)

    with patch.object(TetAuthService, "change_password", side_effect=RuntimeError("unexpected")):
        response = pyramid_test_app.post(
            "/api/v1/auth/users/me/password",
            params=json.dumps({"currentPassword": "x", "newPassword": "new_pw_123456"}),
            headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
            content_type="application/json",
            status=403,
            expect_errors=True,
        )
    assert response.status_code == 403


def test_revoke_other_tokens_success(pyramid_test_app, capture_token, pyramid_request):
    """Revoking other tokens with correct password should succeed."""
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]

    with (
        patch.object(TetAuthService, "verify_password", return_value=True),
        patch.object(TetTokenService, "delete_other_tokens"),
    ):
        response = pyramid_test_app.delete(
            "/api/v1/auth/users/me/tokens/others",
            params=json.dumps({"password": "1234@abcd"}),
            headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
            content_type="application/json",
            status=200,
        )
    assert response.json["success"] is True


def test_revoke_other_tokens_wrong_password(pyramid_test_app, capture_token, pyramid_request):
    """Revoking other tokens with wrong password should return 401."""
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]

    with patch.object(TetAuthService, "verify_password", return_value=False):
        response = pyramid_test_app.delete(
            "/api/v1/auth/users/me/tokens/others",
            params=json.dumps({"password": "wrong"}),
            headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
            content_type="application/json",
            status=401,
            expect_errors=True,
        )
    assert response.status_code == 401


def test_revoke_other_tokens_generic_exception(pyramid_test_app, capture_token, pyramid_request):
    """Generic exception during revoke should return 403."""
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]

    with (
        patch.object(TetAuthService, "verify_password", return_value=True),
        patch.object(TetTokenService, "delete_other_tokens", side_effect=RuntimeError("fail")),
    ):
        response = pyramid_test_app.delete(
            "/api/v1/auth/users/me/tokens/others",
            params=json.dumps({"password": "1234@abcd"}),
            headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
            content_type="application/json",
            status=403,
            expect_errors=True,
        )
    assert response.status_code == 403


def test_disable_mfa_generic_exception(pyramid_test_app, capture_token, pyramid_request, clean_mfa):
    """Generic exception during disable_mfa should return 403."""
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]

    with patch.object(
        TetMultiFactorAuthenticationService, "disable_method", side_effect=RuntimeError("fail")
    ):
        response = pyramid_test_app.post(
            "/api/v1/auth/mfa/app/disable",
            params=json.dumps({"method_type": "totp", "password": "1234@abcd"}),
            headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
            content_type="application/json",
            status=403,
            expect_errors=True,
        )
    assert response.status_code == 403


def test_get_mfa_methods_exception(pyramid_test_app, capture_token, pyramid_request, clean_mfa):
    """Exception in get_mfa_methods should return 500."""
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]

    with patch.object(
        TetMultiFactorAuthenticationService,
        "get_active_methods_by_user_id",
        side_effect=RuntimeError("fail"),
    ):
        response = pyramid_test_app.get(
            "/api/v1/auth/mfa/methods",
            headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
            status=500,
            expect_errors=True,
        )
    assert response.status_code == 500


def test_generate_mfa_totp_exception(pyramid_test_app, capture_token, pyramid_request, clean_mfa):
    """Exception in generate_mfa_totp should return 500."""
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]

    with patch.object(
        TetMultiFactorAuthenticationService, "handle_totp_setup", side_effect=RuntimeError("fail")
    ):
        response = pyramid_test_app.post(
            "/api/v1/auth/mfa/app/setup",
            params=json.dumps({"method_type": "totp"}),
            headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
            content_type="application/json",
            status=500,
            expect_errors=True,
        )
    assert response.status_code == 500


# --- views.py: additional coverage ---


def test_logout_user_not_found_returns_401(pyramid_test_app, capture_token, pyramid_request):
    """Logout with valid token but user not found in DB should return 401."""
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]
    refresh_token = login_resp.json["refresh_token"]
    _set_refresh_cookie(pyramid_test_app, refresh_token)

    with patch.object(TetAuthService, "get_current_user", return_value=None):
        response = pyramid_test_app.post(
            "/api/v1/auth/logout",
            headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
            content_type="application/json",
            status=401,
            expect_errors=True,
        )
    assert response.status_code == 401


def test_disable_mfa_http_exception(pyramid_test_app, capture_token, pyramid_request, clean_mfa):
    """HTTPException in disable_mfa should fire audit event and return error."""
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]

    with patch.object(
        TetMultiFactorAuthenticationService, "disable_method", side_effect=HTTPForbidden()
    ):
        response = pyramid_test_app.post(
            "/api/v1/auth/mfa/app/disable",
            params=json.dumps({"method_type": "totp", "password": "1234@abcd"}),
            headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
            content_type="application/json",
            status=403,
            expect_errors=True,
        )
    assert response.status_code == 403


def test_revoke_other_tokens_user_not_found(pyramid_test_app, capture_token, pyramid_request):
    """Revoke tokens when user not found in DB should return 401."""
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]

    with patch.object(TetAuthService, "get_current_user", return_value=None):
        response = pyramid_test_app.delete(
            "/api/v1/auth/users/me/tokens/others",
            params=json.dumps({"password": "1234@abcd"}),
            headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
            content_type="application/json",
            status=401,
            expect_errors=True,
        )
    assert response.status_code == 401


def test_get_mfa_methods_http_exception(
    pyramid_test_app, capture_token, pyramid_request, clean_mfa
):
    """HTTPException in get_mfa_methods should be re-raised."""
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]

    with patch.object(
        TetMultiFactorAuthenticationService,
        "get_active_methods_by_user_id",
        side_effect=HTTPForbidden(),
    ):
        response = pyramid_test_app.get(
            "/api/v1/auth/mfa/methods",
            headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
            status=403,
            expect_errors=True,
        )
    assert response.status_code == 403


def test_generate_mfa_totp_non_totp_method(
    pyramid_test_app, capture_token, pyramid_request, clean_mfa
):
    """generate_mfa_totp with non-TOTP method_type should return 400."""
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]

    response = pyramid_test_app.post(
        "/api/v1/auth/mfa/app/setup",
        params=json.dumps({"method_type": "hotp"}),
        headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
        content_type="application/json",
        status=400,
        expect_errors=True,
    )
    assert response.status_code == 400


def test_generate_mfa_totp_http_exception(
    pyramid_test_app, capture_token, pyramid_request, clean_mfa
):
    """HTTPException in generate_mfa_totp should be re-raised."""
    login_resp = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=200,
    )
    access_token = login_resp.json["access_token"]

    with patch.object(
        TetMultiFactorAuthenticationService, "handle_totp_setup", side_effect=HTTPForbidden()
    ):
        response = pyramid_test_app.post(
            "/api/v1/auth/mfa/app/setup",
            params=json.dumps({"method_type": "totp"}),
            headers={ACCESS_TOKEN_HEADER_NAME: f"Bearer {access_token}"},
            content_type="application/json",
            status=403,
            expect_errors=True,
        )
    assert response.status_code == 403


# --- tokens.py: remaining uncovered lines ---


def test_retrieve_and_validate_token_expired(token_service, db_session):
    """Expired token should raise ValueError."""
    expired_time = utc_now() - timedelta(hours=1)
    token = token_service.create_long_term_token(
        user_id=1,
        project_prefix="tet",
        expire_timestamp=expired_time,
    )
    with pytest.raises(ValueError, match="Token expired"):
        token_service.retrieve_and_validate_token(token=token, prefix="tet")


def test_delete_other_tokens(token_service, db_session, pyramid_request):
    """delete_other_tokens should delete all tokens except the current one."""
    user = create_user(db_session)
    # Create two tokens for the same user
    token1 = token_service.create_long_term_token(user_id=user.id, project_prefix="tet")
    token2 = token_service.create_long_term_token(user_id=user.id, project_prefix="tet")

    # Set the cookie to the second token (current session)
    pyramid_request.cookies["refresh-token"] = token2

    token_service.delete_other_tokens(user=user)

    # token1 should be gone (deleted)
    with pytest.raises(ValueError, match="Token not found"):
        token_service.retrieve_and_validate_token(token=token1, prefix="tet")

    # token2 should still be valid (current session token)
    result = token_service.retrieve_and_validate_token(token=token2, prefix="tet")
    assert result is not None


# --- auth.py: cookie_attributes with no max_age ---


def test_set_cookies_with_cookie_attributes_no_max_age(auth_service, pyramid_request):
    """set_cookies should set default max_age when cookie_attributes has no max_age."""
    from tet.security.config import CookieAttributes

    attrs = CookieAttributes(name="refresh-token")
    assert attrs.max_age is None

    auth_service.set_cookies(cookie_attributes=attrs, refresh_token="test-token")

    # Original attrs should be unchanged (dataclasses.replace creates a copy)
    assert attrs.max_age is None
    assert attrs.value is None

    # The cookie should have been set on the response with the correct max_age
    expected_max_age = auth_service.long_term_token_expiration_mins * 60
    response_headers = pyramid_request.response.headerlist
    set_cookie_headers = [v for k, v in response_headers if k == "Set-Cookie"]
    assert any("test-token" in h for h in set_cookie_headers)
    assert any(f"Max-Age={expected_max_age}" in h for h in set_cookie_headers)


# --- config.py: AuthLoginResult.__bool__ ---


def test_auth_login_result_bool():
    """AuthLoginResult.__bool__ should return success value."""
    from tet.security.config import AuthLoginResult

    success_result = AuthLoginResult(user_id=1, success=True)
    assert bool(success_result) is True

    fail_result = AuthLoginResult(user_id=None, success=False)
    assert bool(fail_result) is False


# --- policy.py: forget() ---


def test_policy_forget_returns_empty_list(pyramid_request):
    """TokenAuthenticationPolicy.forget should return an empty list."""
    from tet.security.policy import TokenAuthenticationPolicy

    policy = TokenAuthenticationPolicy()
    result = policy.forget(pyramid_request)
    assert result == []


# --- TOTP replay protection ---


def test_totp_replay_protection_blocks_reuse(mfa_service, db_session, pyramid_request):
    """Using the same TOTP code twice should raise HTTPForbidden on the second attempt."""
    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)
    user.display_name = "Test User"
    db_session.flush()

    mfa_service.handle_totp_setup(user=user, project_prefix="tet")
    totp_mfa_method = mfa_service.get_method(
        user_id=user.id,
        method_type=MultiFactorAuthMethodType.TOTP,
        is_active=False,
        verified=False,
    )
    secret = totp_mfa_method.data["secret"]
    token = pyotp.TOTP(secret).now()

    # Verify and activate
    mfa_service.handle_totp_verify(user_id=user.id, token=token)

    # Set json_body on the request (needed by event notification in handle_totp_challenge)
    pyramid_request.json_body = {"user_identity": user.email}

    # Login with TOTP — first attempt succeeds
    from tet.security.config import CookieAttributes

    valid_token = pyotp.TOTP(secret).now()
    result = mfa_service.handle_totp_challenge(
        user_id=user.id,
        totp_token=valid_token,
        cookie_attributes=CookieAttributes(name="refresh-token"),
    )
    assert result["success"] is True

    # Same code again — should be blocked (replay or verification failure)
    with pytest.raises(HTTPForbidden):
        mfa_service.handle_totp_challenge(
            user_id=user.id,
            totp_token=valid_token,
            cookie_attributes=CookieAttributes(name="refresh-token"),
        )


def test_totp_replay_high_water_mark(mfa_service, db_session):
    """_enforce_totp_replay keeps one row per user and blocks reused/older steps."""
    from tests.models.accounts import TOTPReplayState

    user = create_user(db_session)
    _cleanup_mfa_methods(db_session, user.id)

    # First use records the high-water mark (one row, created on demand).
    mfa_service._enforce_totp_replay(user.id, 1000)
    db_session.flush()
    rows = db_session.scalars(
        select(TOTPReplayState).where(TOTPReplayState.user_id == user.id)
    ).all()
    assert len(rows) == 1
    assert rows[0].last_used_time_step == 1000

    # Same step — replay — blocked.
    with pytest.raises(HTTPForbidden):
        mfa_service._enforce_totp_replay(user.id, 1000)

    # Older step — blocked.
    with pytest.raises(HTTPForbidden):
        mfa_service._enforce_totp_replay(user.id, 999)

    # Newer step — accepted, updated in place (still a single row).
    mfa_service._enforce_totp_replay(user.id, 1001)
    db_session.flush()
    rows = db_session.scalars(
        select(TOTPReplayState).where(TOTPReplayState.user_id == user.id)
    ).all()
    assert len(rows) == 1
    assert rows[0].last_used_time_step == 1001


def test_totp_replay_disabled_when_no_model(mfa_service, db_session):
    """With no replay-state model configured the check is a no-op."""
    user = create_user(db_session)
    mfa_service.totp_replay_state_model = None
    # Must not raise and must not touch the database.
    mfa_service._enforce_totp_replay(user.id, 1)
    mfa_service._enforce_totp_replay(user.id, 1)


# --- Rate limiting ---


def test_rate_limit_blocks_excessive_login(pyramid_test_app, capture_token, pyramid_request):
    """Login should return 429 after exceeding rate limit."""
    # Set a very low rate limit for testing
    pyramid_request.registry.tet_auth_login_rate_limit_max_attempts = 2
    pyramid_request.registry.tet_auth_login_rate_limit_window_seconds = 60

    for _ in range(2):
        pyramid_test_app.post(
            LOGIN_ENDPOINT,
            params=json.dumps(
                {"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}
            ),
            content_type="application/json",
            status=200,
        )

    response = pyramid_test_app.post(
        LOGIN_ENDPOINT,
        params=json.dumps({"user_identity": "exampple2@invalid.invalid", "password": "1234@abcd"}),
        content_type="application/json",
        status=429,
        expect_errors=True,
    )
    assert response.status_code == 429


def test_rate_limit_service_disabled(pyramid_request):
    """Rate limit service with no model should always return False."""
    from tet.security.rate_limit import TetRateLimitService

    service = TetRateLimitService(request=pyramid_request)
    original = service.rate_limit_model
    service.rate_limit_model = None
    assert service.check_rate_limit("test", 1, 60) is False
    assert service.cleanup() == 0
    service.rate_limit_model = original


def test_rate_limit_cleanup(pyramid_request, db_session):
    """cleanup should delete old rate limit entries."""
    from tet.security.rate_limit import TetRateLimitService
    from tests.models.accounts import RateLimitAttempt

    service = TetRateLimitService(request=pyramid_request)

    engine = db_session.get_bind()
    table = RateLimitAttempt.__table__
    old_time = utc_now() - timedelta(hours=2)
    with engine.begin() as conn:
        conn.execute(table.insert().values(key="old_key", attempted_at=old_time))

    deleted = service.cleanup(older_than_seconds=3600)
    assert deleted >= 1


# --- Token cleanup ---


def test_cleanup_expired_tokens(token_service, db_session):
    """cleanup_expired_tokens should delete expired tokens and leave valid ones."""
    user = create_user(db_session)
    expired_time = utc_now() - timedelta(hours=1)
    valid_time = utc_now() + timedelta(hours=12)

    token_service.create_long_term_token(
        user_id=user.id, project_prefix="tet", expire_timestamp=expired_time
    )
    valid_token = token_service.create_long_term_token(
        user_id=user.id, project_prefix="tet", expire_timestamp=valid_time
    )

    deleted = token_service.cleanup_expired_tokens()
    assert deleted >= 1

    # Valid token should still work
    result = token_service.retrieve_and_validate_token(token=valid_token, prefix="tet")
    assert result is not None


# --- Breach check is opt-in (HIBP not required) ---


def test_is_password_breached_disabled_when_no_url(pyramid_request):
    """With no API URL configured the breach check is skipped and never calls out."""
    pyramid_request.registry.tet_auth_pwned_passwords_api_url = None
    auth_service = TetAuthService(request=pyramid_request)

    with patch("tet.security.auth.requests.get") as mock_get:
        result = auth_service.is_password_breached("password")

    assert result is False
    mock_get.assert_not_called()


# --- Configuration-time parameter validation ---


def _valid_token_auth_kwargs(**overrides):
    kwargs = dict(
        long_term_token_model=Token,
        multi_factor_auth_method_model=MultiFactorAuthenticationMethod,
        user_model=User,
        project_prefix="tet",
        login_callback=lambda request: None,
        jwk_resolver=lambda request: "secret",
    )
    kwargs.update(overrides)
    return kwargs


@pytest.mark.parametrize(
    "overrides, match",
    [
        ({"long_term_token_model": None}, "long_term_token_model"),
        ({"multi_factor_auth_method_model": None}, "multi_factor_auth_method_model"),
        ({"user_model": None}, "user_model"),
        ({"project_prefix": ""}, "project_prefix"),
        ({"project_prefix": 123}, "project_prefix"),
        ({"login_callback": "not-callable"}, "login_callback"),
        ({"jwk_resolver": None}, "jwk_resolver"),
        ({"user_id_column": ""}, "user_id_column"),
        ({"jwt_algorithm": ""}, "jwt_algorithm"),
        ({"jwt_token_expiration_mins": 0}, "jwt_token_expiration_mins"),
        ({"jwt_token_expiration_mins": -5}, "jwt_token_expiration_mins"),
        ({"long_term_token_expiration_mins": True}, "long_term_token_expiration_mins"),
        ({"login_rate_limit_max_attempts": 0}, "login_rate_limit_max_attempts"),
        ({"login_rate_limit_window_seconds": -1}, "login_rate_limit_window_seconds"),
        ({"security_policy": None}, "security_policy"),
        ({"pwned_passwords_api_url": ""}, "pwned_passwords_api_url"),
        ({"pwned_passwords_api_url": 42}, "pwned_passwords_api_url"),
    ],
)
def test_set_token_authentication_rejects_invalid_params(pyramid_config, overrides, match):
    """Invalid configuration must raise ConfigurationError at setup time."""
    with pytest.raises(ConfigurationError, match=match):
        pyramid_config.set_token_authentication(**_valid_token_auth_kwargs(**overrides))


def test_set_token_authentication_accepts_valid_params(pyramid_config):
    """A fully valid configuration must not raise."""
    pyramid_config.set_token_authentication(**_valid_token_auth_kwargs())
