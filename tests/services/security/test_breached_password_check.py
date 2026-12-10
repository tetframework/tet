"""The Have I Been Pwned range check of a new password."""

import hashlib
import logging
import secrets
from unittest.mock import MagicMock, patch

import pytest
import requests

from tests.models.accounts import User
from tet.security.auth import TetAuthService
from tet.security.config import PasswordChangeData

RANGE_URL = "https://hibp.invalid/range/"
CURRENT_PASSWORD = secrets.token_urlsafe(16)
NEW_PASSWORD = secrets.token_urlsafe(16)


def sha1_parts(password: str) -> tuple[str, str]:
    digest = hashlib.sha1(password.encode(), usedforsecurity=False).hexdigest().upper()
    return digest[:5], digest[5:]


@pytest.fixture()
def auth_service(pyramid_request):
    pyramid_request.registry.tet_auth_pwned_passwords_api_url = RANGE_URL
    return TetAuthService(request=pyramid_request)


@pytest.fixture()
def user():
    user = User(email="hibp@breach-check.invalid", name="hibp")
    user.password = CURRENT_PASSWORD
    return user


def range_response(text: str) -> MagicMock:
    return MagicMock(text=text, raise_for_status=MagicMock())


@pytest.mark.parametrize(
    "body",
    [
        "<html><body>Sign in to the network</body></html>",
        "no colon on this line\n\n   \n",
        "A:B:C\n:::\n",
    ],
    ids=["html", "no-colon", "too-many-colons"],
)
def test_response_that_is_not_a_range_does_not_block_the_change(auth_service, body):
    with patch("tet.security.auth.requests.get", return_value=range_response(body)):
        assert auth_service.is_password_breached(NEW_PASSWORD) is False


def test_padding_entry_with_count_zero_is_not_a_breach(auth_service):
    _, suffix = sha1_parts(NEW_PASSWORD)
    body = f"{suffix}:0\r\n"

    with patch("tet.security.auth.requests.get", return_value=range_response(body)):
        assert auth_service.is_password_breached(NEW_PASSWORD) is False


def test_suffix_with_a_count_is_a_breach(auth_service):
    _, suffix = sha1_parts(NEW_PASSWORD)
    body = f"0000000000000000000000000000000000A:3\r\n{suffix.lower()}:17\r\n"

    with patch("tet.security.auth.requests.get", return_value=range_response(body)):
        assert auth_service.is_password_breached(NEW_PASSWORD) is True


def test_unavailable_service_is_logged_without_the_hash_prefix(auth_service, caplog):
    prefix, _ = sha1_parts(NEW_PASSWORD)
    error = requests.ConnectionError(f"Max retries exceeded with url: /range/{prefix}")

    with (
        caplog.at_level(logging.DEBUG),
        patch("tet.security.auth.requests.get", side_effect=error),
    ):
        assert auth_service.is_password_breached(NEW_PASSWORD) is False

    assert "Password breach check unavailable" in caplog.text
    assert "ConnectionError" in caplog.text
    assert prefix not in caplog.text


def test_wrong_current_password_is_refused_before_anything_is_sent(auth_service, user):
    payload = PasswordChangeData(
        current_password=secrets.token_urlsafe(16), new_password=NEW_PASSWORD
    )

    with (
        patch("tet.security.auth.requests.get") as get,
        pytest.raises(ValueError, match="INVALID_CREDENTIALS"),
    ):
        auth_service.password_change_validation(payload=payload, user=user)

    get.assert_not_called()


def test_too_short_password_is_refused_before_anything_is_sent(auth_service, user):
    payload = PasswordChangeData(current_password=CURRENT_PASSWORD, new_password="short")

    with (
        patch("tet.security.auth.requests.get") as get,
        pytest.raises(ValueError, match="PASSWORD_STRENGTH_TOO_WEAK"),
    ):
        auth_service.password_change_validation(payload=payload, user=user)

    get.assert_not_called()
