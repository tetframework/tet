import typing as tp

import jwt
from pyramid.config import Configurator
from pyramid.exceptions import ConfigurationError
from zope.interface import Interface

from tet.security.compat import NO_PERMISSION_REQUIRED

from tet.security.config import (
    AuthLoginResult,
    CookieAttributes,
    IClientAddressCallback,
    ILoginCallback,
    ISecretCallback,
    JWTRegisteredClaims,
    MultiFactorAuthMethodType,
    PasswordChangeData,
    TOTPData,
    DEFAULT_JWT_ALGORITHM,
    DEFAULT_JWT_TOKEN_EXPIRATION_MINS,
    DEFAULT_LONG_TERM_TOKEN_EXPIRATION_MINS,
    DEFAULT_USER_ID_COLUMN,
    DEFAULT_LONG_TERM_TOKEN_NAME,
    DEFAULT_AUTHORIZATION_HEADER,
    DEFAULT_REFRESH_TOKEN_COOKIE_NAME,
    DEFAULT_REGISTERED_CLAIMS,
    DEFAULT_LOGIN_ATTR,
    DEFAULT_LOGIN_RATE_LIMIT_MAX_ATTEMPTS,
    DEFAULT_LOGIN_RATE_LIMIT_WINDOW_SECONDS,
    DEFAULT_PWNED_PASSWORDS_API_URL,
)
from tet.security.models import (
    MultiFactorAuthenticationMethodMixin,
    RateLimitAttemptMixin,
    TOTPReplayStateMixin,
    TokenMixin,
)
from tet.security.policy import TokenAuthenticationPolicy
from tet.security.tokens import TetTokenService
from tet.security.auth import TetAuthService
from tet.security.mfa import TetMultiFactorAuthenticationService
from tet.security.rate_limit import TetRateLimitService
from tet.security.views import AuthViews

__all__ = [
    "AuthLoginResult",
    "AuthViews",
    "CookieAttributes",
    "IClientAddressCallback",
    "ILoginCallback",
    "ISecretCallback",
    "JWTRegisteredClaims",
    "MultiFactorAuthMethodType",
    "MultiFactorAuthenticationMethodMixin",
    "PasswordChangeData",
    "TetAuthService",
    "TetMultiFactorAuthenticationService",
    "TetRateLimitService",
    "TetTokenService",
    "TOTPData",
    "TOTPReplayStateMixin",
    "TokenAuthenticationPolicy",
    "TokenMixin",
    "RateLimitAttemptMixin",
    "NO_PERMISSION_REQUIRED",
]

DEFAULT_SECURITY_POLICY = TokenAuthenticationPolicy()


def _validate_token_authentication_params(
    *,
    long_term_token_model: tp.Any,
    multi_factor_auth_method_model: tp.Any,
    user_model: tp.Any,
    project_prefix: tp.Any,
    login_callback: tp.Any,
    jwk_resolver: tp.Any,
    user_id_column: tp.Any,
    jwt_algorithm: tp.Any,
    jwt_token_expiration_mins: tp.Any,
    long_term_token_expiration_mins: tp.Any,
    login_rate_limit_max_attempts: tp.Any,
    login_rate_limit_window_seconds: tp.Any,
    security_policy: tp.Any,
    pwned_passwords_api_url: tp.Any,
    client_address_callback: tp.Any,
    cookie_attributes: tp.Any,
    long_term_token_cookie_name: tp.Any,
) -> None:
    """Validate ``set_token_authentication`` arguments at configuration time.

    Surfacing bad configuration here (rather than on the first request) turns
    silent misconfiguration into an immediate, descriptive ``ConfigurationError``.
    """
    required_models = {
        "long_term_token_model": long_term_token_model,
        "multi_factor_auth_method_model": multi_factor_auth_method_model,
        "user_model": user_model,
    }
    for name, value in required_models.items():
        if value is None:
            raise ConfigurationError(f"set_token_authentication: {name} is required")

    if not isinstance(project_prefix, str) or not project_prefix:
        raise ConfigurationError(
            "set_token_authentication: project_prefix must be a non-empty string"
        )

    for name, value in (("login_callback", login_callback), ("jwk_resolver", jwk_resolver)):
        if not callable(value):
            raise ConfigurationError(f"set_token_authentication: {name} must be callable")

    if client_address_callback is not None and not callable(client_address_callback):
        raise ConfigurationError(
            "set_token_authentication: client_address_callback must be callable or None"
        )

    for name, value in (("user_id_column", user_id_column), ("jwt_algorithm", jwt_algorithm)):
        if not isinstance(value, str) or not value:
            raise ConfigurationError(f"set_token_authentication: {name} must be a non-empty string")

    positive_ints = {
        "jwt_token_expiration_mins": jwt_token_expiration_mins,
        "long_term_token_expiration_mins": long_term_token_expiration_mins,
        "login_rate_limit_max_attempts": login_rate_limit_max_attempts,
        "login_rate_limit_window_seconds": login_rate_limit_window_seconds,
    }
    for name, value in positive_ints.items():
        # bool is an int subclass; reject it explicitly to catch True/False mistakes.
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ConfigurationError(f"set_token_authentication: {name} must be a positive integer")

    if security_policy is None:
        raise ConfigurationError("set_token_authentication: security_policy must not be None")

    if jwt_algorithm.lower() == "none":
        raise ConfigurationError(
            'set_token_authentication: jwt_algorithm "none" would issue unsigned tokens'
        )
    try:
        jwt.get_algorithm_by_name(jwt_algorithm)
    except NotImplementedError as e:
        raise ConfigurationError(
            f"set_token_authentication: jwt_algorithm {jwt_algorithm!r} is not available: {e}"
        ) from e

    if pwned_passwords_api_url is not None and (
        not isinstance(pwned_passwords_api_url, str)
        or not pwned_passwords_api_url.startswith("https://")
        or not pwned_passwords_api_url.endswith("/")
    ):
        # The hash prefix is appended to the URL as it is, and it must not
        # travel in the clear.
        raise ConfigurationError(
            "set_token_authentication: pwned_passwords_api_url must be None or an "
            "https:// URL that ends in /"
        )

    if (
        cookie_attributes is not None
        and cookie_attributes.name is not None
        and cookie_attributes.name != long_term_token_cookie_name
    ):
        # The cookie would be set under one name and read under the other.
        raise ConfigurationError(
            "set_token_authentication: cookie_attributes.name must be omitted or equal "
            f"long_term_token_cookie_name ({long_term_token_cookie_name!r})"
        )


def set_token_authentication(
    config: Configurator,
    *,
    long_term_token_model: tp.Any,
    multi_factor_auth_method_model: tp.Any,
    user_model: tp.Any,
    project_prefix: str,
    login_callback: ILoginCallback,
    jwk_resolver: ISecretCallback,
    user_id_column: str = DEFAULT_USER_ID_COLUMN,
    jwt_algorithm: str = DEFAULT_JWT_ALGORITHM,
    jwt_token_expiration_mins: int = DEFAULT_JWT_TOKEN_EXPIRATION_MINS,
    long_term_token_expiration_mins: int = DEFAULT_LONG_TERM_TOKEN_EXPIRATION_MINS,
    authorization_header: str = DEFAULT_AUTHORIZATION_HEADER,
    long_term_token_header: str = DEFAULT_LONG_TERM_TOKEN_NAME,
    long_term_token_cookie_name: str = DEFAULT_REFRESH_TOKEN_COOKIE_NAME,
    jwt_claims: JWTRegisteredClaims = DEFAULT_REGISTERED_CLAIMS,
    cookie_attributes: tp.Optional[CookieAttributes] = None,
    security_policy: tp.Optional[type["TokenAuthenticationPolicy"]] = DEFAULT_SECURITY_POLICY,
    totp_replay_state_model: tp.Any = None,
    rate_limit_model: tp.Any = None,
    login_rate_limit_max_attempts: int = DEFAULT_LOGIN_RATE_LIMIT_MAX_ATTEMPTS,
    login_rate_limit_window_seconds: int = DEFAULT_LOGIN_RATE_LIMIT_WINDOW_SECONDS,
    pwned_passwords_api_url: tp.Optional[str] = DEFAULT_PWNED_PASSWORDS_API_URL,
    client_address_callback: tp.Optional[IClientAddressCallback] = None,
) -> None:
    """
    Configure token-based authentication for a Pyramid application (with conflict detection).

    Args:
        config: The current Pyramid :class:`pyramid.config.Configurator` instance.
        long_term_token_model: A token model class or object representing user tokens.
        multi_factor_auth_method_model: A model class for storing MFA methods.
        user_model: The user model class.
        project_prefix: A project-specific prefix (could be used for namespacing).
        login_callback: A callable to verify user credentials/status from the database.
        jwk_resolver: A callable that returns a secret key or keys for token signing.
        user_id_column: Column name or attribute for user ID in the token model.
        jwt_algorithm: The JWT algorithm to use (default: ``"HS256"``).
        jwt_token_expiration_mins: JWT expiration time in minutes (default: 15).
        long_term_token_expiration_mins: Long-term token expiration in minutes (default: 720).
        authorization_header: The header name for the access token.
        long_term_token_header: The header name for the long-term token.
        long_term_token_cookie_name: Cookie name for the refresh token.
        jwt_claims: Default JWT registered claims to include in the token payload.
        cookie_attributes: Optional cookie attributes for refresh token cookies. Leave
            ``name`` unset: the cookie is named ``long_term_token_cookie_name``.
        security_policy: A security policy instance to use for token authentication.
        totp_replay_state_model: Optional model for TOTP replay protection -- a single
            high-water-mark row per user (UNLOGGED table). Omit to disable.
        rate_limit_model: Optional model for rate limiting (UNLOGGED table).
        login_rate_limit_max_attempts: Max login attempts per client address within the
            window (default: 10).
        login_rate_limit_window_seconds: Rate limit window in seconds (default: 300).
        pwned_passwords_api_url: Optional Have I Been Pwned range API URL (must end in
            ``/``). When ``None`` (the default) the breached-password check is disabled
            and password changes never contact an external service.
        client_address_callback: Optional callable ``(request) -> str | None`` naming the
            client an attempt is counted against. The default is ``request.remote_addr``,
            the peer of the connection as the WSGI server reports it; a header the client
            can set, such as ``X-Forwarded-For``, is never read. Behind a reverse proxy,
            have the WSGI server take the address from the proxy, or pass a callback that
            reads the header the proxy sets.

    Raises:
        pyramid.exceptions.ConfigurationError: If any parameter is missing or invalid.
    """

    _validate_token_authentication_params(
        long_term_token_model=long_term_token_model,
        multi_factor_auth_method_model=multi_factor_auth_method_model,
        user_model=user_model,
        project_prefix=project_prefix,
        login_callback=login_callback,
        jwk_resolver=jwk_resolver,
        user_id_column=user_id_column,
        jwt_algorithm=jwt_algorithm,
        jwt_token_expiration_mins=jwt_token_expiration_mins,
        long_term_token_expiration_mins=long_term_token_expiration_mins,
        login_rate_limit_max_attempts=login_rate_limit_max_attempts,
        login_rate_limit_window_seconds=login_rate_limit_window_seconds,
        security_policy=security_policy,
        pwned_passwords_api_url=pwned_passwords_api_url,
        client_address_callback=client_address_callback,
        cookie_attributes=cookie_attributes,
        long_term_token_cookie_name=long_term_token_cookie_name,
    )

    def register():
        config.registry.tet_auth_long_term_token_model = long_term_token_model
        config.registry.tet_multi_factor_auth_method_model = multi_factor_auth_method_model
        config.registry.tet_auth_user_model = user_model
        config.registry.tet_auth_project_prefix = project_prefix
        config.registry.tet_auth_user_id_column = user_id_column
        config.registry.tet_authz_header = authorization_header
        config.registry.tet_auth_long_term_token_header = long_term_token_header
        config.registry.tet_auth_long_term_token_cookie_name = long_term_token_cookie_name
        config.registry.tet_auth_jwt_claims = jwt_claims
        config.registry.tet_auth_cookie_attributes = cookie_attributes

        config.registry.tet_auth_login_callback = login_callback
        config.registry.tet_auth_jwk_resolver = jwk_resolver
        config.registry.tet_auth_jwt_algorithm = jwt_algorithm
        config.registry.tet_auth_jwt_expiration_mins = jwt_token_expiration_mins
        config.registry.tet_auth_long_term_token_expiration_mins = long_term_token_expiration_mins
        config.registry.tet_auth_security_policy = security_policy

        config.registry.tet_auth_totp_replay_state_model = totp_replay_state_model
        config.registry.tet_auth_rate_limit_model = rate_limit_model
        config.registry.tet_auth_login_rate_limit_max_attempts = login_rate_limit_max_attempts
        config.registry.tet_auth_login_rate_limit_window_seconds = login_rate_limit_window_seconds
        config.registry.tet_auth_pwned_passwords_api_url = pwned_passwords_api_url
        config.registry.tet_auth_client_address_callback = client_address_callback

    config.action(discriminator="set_token_authentication", callable=register)

    config.set_security_policy(security_policy)


def includeme(config: Configurator):
    """Routes and stuff to register maybe under a prefix"""
    config.registry.tet_auth_route_prefix = config.route_prefix or ""

    config.add_route("tet_auth_login", "/login")
    config.add_route("tet_auth_logout", "/logout")
    config.add_route("tet_auth_refresh_token", "/token/refresh")
    config.add_route("tet_auth_change_password", "/users/me/password")
    config.add_route("tet_auth_revoke_other_tokens", "/users/me/tokens/others")
    config.add_route("tet_auth_mfa_verify", "/mfa/app/verify")
    config.add_route("tet_auth_disable_mfa_method", "/mfa/app/disable")
    config.add_route("tet_auth_generate_mfa_totp", "/mfa/app/setup")
    config.add_route("tet_auth_get_mfa_methods", "/mfa/methods")

    config.add_view(
        AuthViews,
        attr="generate_mfa_totp",
        route_name="tet_auth_generate_mfa_totp",
        request_method="POST",
        renderer="json",
        require_csrf=False,
    )
    config.add_view(
        AuthViews,
        attr="get_mfa_methods",
        route_name="tet_auth_get_mfa_methods",
        request_method="GET",
        renderer="json",
        require_csrf=False,
    )
    config.add_view(
        AuthViews,
        attr="revoke_other_tokens",
        route_name="tet_auth_revoke_other_tokens",
        request_method="DELETE",
        renderer="json",
        require_csrf=False,
    )
    config.add_view(
        AuthViews,
        attr="disable_mfa_method",
        route_name="tet_auth_disable_mfa_method",
        request_method="POST",
        renderer="json",
        require_csrf=False,
    )
    config.add_view(
        AuthViews,
        attr="logout",
        route_name="tet_auth_logout",
        request_method="POST",
        renderer="json",
        require_csrf=False,
        permission=NO_PERMISSION_REQUIRED,
    )
    config.add_view(
        AuthViews,
        attr="change_password",
        route_name="tet_auth_change_password",
        request_method="POST",
        renderer="json",
        require_csrf=False,
    )
    config.add_view(
        AuthViews,
        attr="refresh_token",
        route_name="tet_auth_refresh_token",
        renderer="json",
        request_method="POST",
        require_csrf=False,
        permission=NO_PERMISSION_REQUIRED,
    )

    config.add_view(
        AuthViews,
        attr="mfa_verify",
        route_name="tet_auth_mfa_verify",
        renderer="json",
        request_method="POST",
        require_csrf=False,
    )

    config.add_view(
        AuthViews,
        attr=DEFAULT_LOGIN_ATTR,
        route_name="tet_auth_login",
        renderer="json",
        request_method="POST",
        require_csrf=False,
        permission=NO_PERMISSION_REQUIRED,
    )

    config.add_directive("set_token_authentication", set_token_authentication)

    config.include("pyramid_di")
    config.register_service_factory(
        lambda ctx, req: TetTokenService(request=req), TetTokenService, Interface
    )
    config.register_service_factory(
        lambda ctx, req: TetMultiFactorAuthenticationService(request=req),
        TetMultiFactorAuthenticationService,
        Interface,
    )
    config.register_service_factory(
        lambda ctx, req: TetAuthService(request=req),
        TetAuthService,
        Interface,
    )
    config.register_service_factory(
        lambda ctx, req: TetRateLimitService(request=req),
        TetRateLimitService,
        Interface,
    )

    config.set_default_permission("view")
