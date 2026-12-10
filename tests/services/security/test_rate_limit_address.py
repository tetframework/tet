"""Which client the login rate limit counts an attempt against."""

import secrets

import pytest
from pyramid.exceptions import ConfigurationError

from tests.services.security.support import log_in

WRONG_PASSWORD = secrets.token_urlsafe(16)


def attempt(app, account, *, status, **headers):
    return log_in(
        app,
        account,
        password=WRONG_PASSWORD,
        status=status,
        headers={name.replace("_", "-"): value for name, value in headers.items()},
    )


def test_a_forwarded_for_header_from_the_client_does_not_reset_the_limit(make_auth_app, account):
    app = make_auth_app(login_rate_limit_max_attempts=2)

    attempt(app, account, status=401, X_Forwarded_For="198.51.100.1")
    attempt(app, account, status=401, X_Forwarded_For="198.51.100.2")

    attempt(app, account, status=429, X_Forwarded_For="198.51.100.3")


def test_the_limit_is_per_address_of_the_client_address_callback(make_auth_app, account):
    app = make_auth_app(
        login_rate_limit_max_attempts=1,
        client_address_callback=lambda request: request.headers.get("X-Real-Ip"),
    )

    attempt(app, account, status=401, X_Real_Ip="198.51.100.1")
    attempt(app, account, status=429, X_Real_Ip="198.51.100.1")

    attempt(app, account, status=401, X_Real_Ip="198.51.100.2")


def test_requests_without_an_address_share_one_bucket(make_auth_app, account):
    app = make_auth_app(
        login_rate_limit_max_attempts=1, client_address_callback=lambda request: None
    )

    attempt(app, account, status=401)

    attempt(app, account, status=429)


def test_client_address_callback_must_be_callable(make_auth_app):
    with pytest.raises(ConfigurationError, match="client_address_callback"):
        make_auth_app(client_address_callback="X-Real-Ip")
