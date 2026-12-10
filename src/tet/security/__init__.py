"""
Security utilities for Tet applications.

This package provides security features including:

- :mod:`tet.security.authorization` - Custom authorization policy with request access
- :mod:`tet.security.csrf` - CSRF token protection
- Token authentication with JWTs, refresh tokens, TOTP multi-factor
  authentication and login rate limiting (needs the ``security`` extra and
  Pyramid 2.0 or newer)

The names below are imported on first access, so that importing
:mod:`tet.security.csrf` or :mod:`tet.security.authorization` does not load the
token authentication modules or their dependencies.
"""

import importlib
import typing as tp

_EXPORTS = {
    "Allowed": "tet.security.compat",
    "Denied": "tet.security.compat",
    "NO_PERMISSION_REQUIRED": "tet.security.compat",
    "AuthLoginResult": "tet.security.config",
    "CookieAttributes": "tet.security.config",
    "IClientAddressCallback": "tet.security.config",
    "ILoginCallback": "tet.security.config",
    "ISecretCallback": "tet.security.config",
    "JWTRegisteredClaims": "tet.security.config",
    "MultiFactorAuthMethodType": "tet.security.config",
    "PasswordChangeData": "tet.security.config",
    "TOTPData": "tet.security.config",
    "MultiFactorAuthenticationMethodMixin": "tet.security.models",
    "RateLimitAttemptMixin": "tet.security.models",
    "TOTPReplayStateMixin": "tet.security.models",
    "TokenMixin": "tet.security.models",
    "TokenAuthenticationPolicy": "tet.security.policy",
    "TetTokenService": "tet.security.tokens",
    "TetAuthService": "tet.security.auth",
    "TetMultiFactorAuthenticationService": "tet.security.mfa",
    "TetRateLimitService": "tet.security.rate_limit",
    "AuthViews": "tet.security.views",
}

__all__ = [
    "Allowed",
    "AuthLoginResult",
    "AuthViews",
    "CookieAttributes",
    "Denied",
    "IClientAddressCallback",
    "ILoginCallback",
    "ISecretCallback",
    "JWTRegisteredClaims",
    "MultiFactorAuthMethodType",
    "NO_PERMISSION_REQUIRED",
    "MultiFactorAuthenticationMethodMixin",
    "PasswordChangeData",
    "RateLimitAttemptMixin",
    "TetAuthService",
    "TetMultiFactorAuthenticationService",
    "TetRateLimitService",
    "TetTokenService",
    "TOTPData",
    "TOTPReplayStateMixin",
    "TokenAuthenticationPolicy",
    "TokenMixin",
]


def __getattr__(name: str) -> tp.Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(module), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


if tp.TYPE_CHECKING:
    from tet.security.auth import TetAuthService
    from tet.security.compat import NO_PERMISSION_REQUIRED, Allowed, Denied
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
    )
    from tet.security.mfa import TetMultiFactorAuthenticationService
    from tet.security.models import (
        MultiFactorAuthenticationMethodMixin,
        RateLimitAttemptMixin,
        TokenMixin,
        TOTPReplayStateMixin,
    )
    from tet.security.policy import TokenAuthenticationPolicy
    from tet.security.rate_limit import TetRateLimitService
    from tet.security.tokens import TetTokenService
    from tet.security.views import AuthViews
