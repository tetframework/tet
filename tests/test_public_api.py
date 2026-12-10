"""
Public API contract tests.

Every symbol listed here is part of the published API.  If an import
fails or a type check breaks, a downstream consumer's code would break
too — fix the library, not this test.
"""

import dataclasses
import enum
import types

import pytest
from pyramid.request import Request


# ── tet.services ────────────────────────────────────────────────────


def test_tet_services_exports():
    from tet.services import (
        ApplicationScopedBaseService,
        BaseService,
        RequestScopedBaseService,
        autowired,
        includeme,
        service,
    )

    assert callable(service)
    assert callable(autowired)
    assert callable(includeme)
    assert isinstance(RequestScopedBaseService, type)
    assert isinstance(ApplicationScopedBaseService, type)
    assert isinstance(BaseService, type)


# ── tet.security (package) ──────────────────────────────────────────


def test_tet_security_exports():
    from tet.security import (
        Allowed,
        AuthLoginResult,
        AuthViews,
        CookieAttributes,
        Denied,
        IClientAddressCallback,
        ILoginCallback,
        ISecretCallback,
        JWTRegisteredClaims,
        MultiFactorAuthMethodType,
        MultiFactorAuthenticationMethodMixin,
        NO_PERMISSION_REQUIRED,
        PasswordChangeData,
        RateLimitAttemptMixin,
        TetAuthService,
        TetMultiFactorAuthenticationService,
        TetRateLimitService,
        TetTokenService,
        TOTPData,
        TOTPReplayStateMixin,
        TokenAuthenticationPolicy,
        TokenMixin,
    )

    assert dataclasses.is_dataclass(AuthLoginResult)
    assert dataclasses.is_dataclass(CookieAttributes)
    assert dataclasses.is_dataclass(JWTRegisteredClaims)
    assert dataclasses.is_dataclass(PasswordChangeData)
    assert dataclasses.is_dataclass(TOTPData)
    assert issubclass(MultiFactorAuthMethodType, enum.Enum)
    assert isinstance(NO_PERMISSION_REQUIRED, str)


# ── tet.security.authentication ─────────────────────────────────────


def test_tet_security_authentication_exports():
    from tet.security.authentication import (
        AuthLoginResult,
        AuthViews,
        CookieAttributes,
        IClientAddressCallback,
        ILoginCallback,
        ISecretCallback,
        JWTRegisteredClaims,
        MultiFactorAuthMethodType,
        MultiFactorAuthenticationMethodMixin,
        NO_PERMISSION_REQUIRED,
        PasswordChangeData,
        RateLimitAttemptMixin,
        TetAuthService,
        TetMultiFactorAuthenticationService,
        TetRateLimitService,
        TetTokenService,
        TOTPData,
        TOTPReplayStateMixin,
        TokenAuthenticationPolicy,
        TokenMixin,
        includeme,
        set_token_authentication,
    )

    assert callable(includeme)
    assert callable(set_token_authentication)


# ── tet.security.authorization ───────────────────────────────────────


def test_tet_security_authorization_exports():
    from tet.security.authorization import (
        ACLHelper,
        Allow,
        Allowed,
        Authenticated,
        AuthorizationPolicyWrapper,
        Denied,
        Deny,
        Everyone,
        INewAuthorizationPolicy,
        NO_PERMISSION_REQUIRED,
        includeme,
    )

    assert callable(includeme)


# ── tet.security.compat ──────────────────────────────────────────────


def test_tet_security_compat_exports():
    from tet.security.compat import (
        ACLHelper,
        ALL_PERMISSIONS,
        Allow,
        Allowed,
        Authenticated,
        DENY_ALL,
        Denied,
        Deny,
        Everyone,
        NO_PERMISSION_REQUIRED,
    )

    assert isinstance(NO_PERMISSION_REQUIRED, str)


# ── tet.security.events ─────────────────────────────────────────────


def test_tet_security_events_exports():
    from tet.security.events import (
        AuthnCurrentRefreshTokenRevokeFail,
        AuthnCurrentRefreshTokenRevoked,
        AuthnInputValidationFail,
        AuthnLoginFail,
        AuthnLoginSuccess,
        AuthnLogoutFail,
        AuthnLogoutSuccess,
        AuthnMfaMethodCreated,
        AuthnMfaMethodDisableFail,
        AuthnMfaMethodDisabled,
        AuthnPasswordChange,
        AuthnPasswordChangeFail,
        AuthnRefreshTokenRevokeFail,
        AuthnRefreshTokensRevoked,
        AuthzFail,
        TetAuthEvent,
    )

    assert dataclasses.is_dataclass(TetAuthEvent)
    for cls in (
        AuthnLoginSuccess,
        AuthnLoginFail,
        AuthnLogoutSuccess,
        AuthnLogoutFail,
        AuthnPasswordChange,
        AuthnPasswordChangeFail,
        AuthnMfaMethodCreated,
        AuthnMfaMethodDisabled,
        AuthnMfaMethodDisableFail,
        AuthnRefreshTokensRevoked,
        AuthnRefreshTokenRevokeFail,
        AuthnCurrentRefreshTokenRevoked,
        AuthnCurrentRefreshTokenRevokeFail,
        AuthzFail,
        AuthnInputValidationFail,
    ):
        assert dataclasses.is_dataclass(cls), f"{cls.__name__} is not a dataclass"


# ── tet.security.models ─────────────────────────────────────────────


def test_tet_security_models_exports():
    from tet.security.models import (
        MultiFactorAuthenticationMethodMixin,
        RateLimitAttemptMixin,
        TOTPReplayStateMixin,
        TokenMixin,
        insert_row,
    )

    assert callable(insert_row)
    for mixin in (
        MultiFactorAuthenticationMethodMixin,
        RateLimitAttemptMixin,
        TOTPReplayStateMixin,
        TokenMixin,
    ):
        assert hasattr(mixin, "__tablename__"), f"{mixin.__name__} missing __tablename__"


# ── tet.security.payload ────────────────────────────────────────────


def test_tet_security_payload_exports():
    from pyramid.httpexceptions import HTTPBadRequest

    from tet.security.payload import bad_request, json_object, string_field

    assert callable(json_object)
    assert string_field({"name": "value"}, "name") == "value"
    assert string_field({}, "name", required=False) is None
    assert isinstance(bad_request("message"), HTTPBadRequest)


# ── tet.security.config (dataclasses & enums) ───────────────────────


def test_tet_security_config_exports():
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

    claims = JWTRegisteredClaims()
    assert isinstance(claims.to_dict(), dict)

    cookie = CookieAttributes()
    assert cookie.secure is True
    assert cookie.httponly is True

    totp = TOTPData(secret="JBSWY3DPEHPK3PXP", issuer="test")
    assert isinstance(totp.to_dict(), dict)

    result = AuthLoginResult(user_id=None)
    assert not bool(result)

    assert MultiFactorAuthMethodType.TOTP.value == "totp"


# ── tet.security.policy ─────────────────────────────────────────────


def test_tet_security_policy_exports():
    from tet.security.policy import TokenAuthenticationPolicy

    policy = TokenAuthenticationPolicy()
    assert callable(getattr(policy, "authenticated_userid", None))
    assert callable(getattr(policy, "permits", None))
    assert callable(getattr(policy, "effective_principals", None))
    assert callable(getattr(policy, "forget", None))


# ── Service classes ──────────────────────────────────────────────────


def test_service_classes_importable():
    from tet.security.tokens import TetTokenService
    from tet.security.auth import TetAuthService
    from tet.security.mfa import TetMultiFactorAuthenticationService
    from tet.security.rate_limit import TetRateLimitService

    for svc in (
        TetTokenService,
        TetAuthService,
        TetMultiFactorAuthenticationService,
        TetRateLimitService,
    ):
        assert isinstance(svc, type), f"{svc} is not a class"
