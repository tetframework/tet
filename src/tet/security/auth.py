import dataclasses
import hashlib
import logging
import typing as tp

import requests
from pyramid.httpexceptions import HTTPUnauthorized
from pyramid.request import Request
from pyramid.response import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from tet.services import RequestScopedBaseService, autowired
from tet.security.config import (
    CookieAttributes,
    PasswordChangeData,
    DEFAULT_UNAUTHORIZED_MESSAGE,
    MIN_PASSWORD_LENGTH,
    MAX_PASSWORD_LENGTH,
    MIN_SCORE,
    KEY_PREFIX_PROFILE_CHANGE_PASSWORD_FORM,
)
from tet.security.tokens import TetTokenService

logger = logging.getLogger(__name__)


class TetAuthService(RequestScopedBaseService):
    db_session: Session = autowired(Session)
    token_service = autowired(TetTokenService)

    def __init__(self, request: Request):
        super().__init__(request=request)
        self.project_prefix: str = self.registry.tet_auth_project_prefix
        self.long_term_token_cookie_name = self.registry.tet_auth_long_term_token_cookie_name
        self.long_term_token_expiration_mins = (
            self.registry.tet_auth_long_term_token_expiration_mins
        )
        self.user_model: tp.Any = self.registry.tet_auth_user_model
        self.route_prefix: str = self.registry.tet_auth_route_prefix
        self.pwned_passwords_api_url: tp.Optional[str] = (
            self.registry.tet_auth_pwned_passwords_api_url
        )

    @property
    def _cookie_path(self) -> str:
        return f"/{self.route_prefix}/" if self.route_prefix else "/"

    def set_cookies(
        self,
        *,
        cookie_attributes: CookieAttributes,
        refresh_token: str,
        **kwargs,
    ):
        if cookie_attributes:
            cookie_attributes = dataclasses.replace(
                cookie_attributes,
                name=cookie_attributes.name or self.long_term_token_cookie_name,
                value=refresh_token,
                max_age=cookie_attributes.max_age or self.long_term_token_expiration_mins * 60,
            )

        cookie_attrs = cookie_attributes or CookieAttributes(
            name=self.long_term_token_cookie_name,
            value=refresh_token,
            max_age=self.long_term_token_expiration_mins * 60,
            path=self._cookie_path,
        )
        self.request.response.set_cookie(
            **cookie_attrs.__dict__,
            **kwargs,
        )

    def delete_cookie(self, *, name: str, path: str = None, **kwargs):
        self.request.response.delete_cookie(
            name=name,
            path=path or self._cookie_path,
            **kwargs,
        )

    def forget_refresh_cookie(self, response: Response) -> None:
        """Make *response* delete the refresh-token cookie.

        A browser deletes a cookie only when the path and domain match the ones
        it was set with, so these are the ones :meth:`set_cookies` used.  Pass
        the response that is actually sent: an error response that is raised or
        returned is not ``request.response``.
        """
        cookie_attributes = self.registry.tet_auth_cookie_attributes
        if cookie_attributes:
            name = cookie_attributes.name or self.long_term_token_cookie_name
            path = cookie_attributes.path
            domain = cookie_attributes.domain
        else:
            name = self.long_term_token_cookie_name
            path = self._cookie_path
            domain = None
        response.delete_cookie(name, path=path, domain=domain)

    def validate_and_create_jwt(self, *, refresh_token: str) -> str:
        try:
            token_from_db = self.token_service.retrieve_and_validate_token(
                token=refresh_token, prefix=self.project_prefix
            )
        except ValueError as e:
            logger.exception(f"Error validating token: {e}")
            unauthorized = HTTPUnauthorized(json_body={"message": DEFAULT_UNAUTHORIZED_MESSAGE})
            self.forget_refresh_cookie(unauthorized)
            raise unauthorized from e

        user_id = getattr(token_from_db, self.token_service.user_id_column)

        return self.token_service.create_short_term_jwt(user_id)

    def verify_password(self, user: tp.Any, password: str) -> bool:
        return user.validate_password(password)

    def is_password_breached(self, password: str) -> bool:
        # The breach check is opt-in: when no API URL was configured at setup
        # time we skip it entirely rather than requiring an external service.
        if not self.pwned_passwords_api_url:
            return False

        # The Pwned Passwords range API is keyed by SHA-1 (k-anonymity: only the
        # first five hex digits are sent); the hash protects nothing here.
        sha1_hash = (
            hashlib.sha1(password.encode("utf-8"), usedforsecurity=False).hexdigest().upper()
        )
        prefix, suffix = sha1_hash[:5], sha1_hash[5:]
        url = f"{self.pwned_passwords_api_url}{prefix}"
        try:
            response = requests.get(url, timeout=5)
            response.raise_for_status()
        except requests.RequestException as e:
            # Only the kind of failure: the message and the traceback of a
            # requests error contain the URL, and with it the hash prefix of
            # the password the user is about to have.
            logger.warning("Password breach check unavailable: %s", type(e).__name__)
            return False

        # A line is SUFFIX:COUNT. Anything else (the login page of a proxy,
        # an error body with status 200) matches nothing, so the check fails
        # open for it as it does for an outage. A count of 0 is a padding
        # entry, not a breach.
        for line in response.text.splitlines():
            hash_suffix, _, count = line.partition(":")
            if hash_suffix.strip().upper() == suffix and count.strip() != "0":
                return True
        return False

    @staticmethod
    def assess_password_strength(password: str) -> int:
        strength = 0
        if len(password) > 0:
            strength += 1
        if len(password) >= MIN_PASSWORD_LENGTH:
            strength += 4
        return strength

    def get_current_user(self, user_id: tp.Any) -> tp.Optional[tp.Any]:
        return self.db_session.scalars(
            select(self.user_model).where(self.user_model.id == user_id)
        ).one_or_none()

    def change_password(self, payload: PasswordChangeData, user: tp.Any) -> bool:
        is_valid = self.password_change_validation(payload=payload, user=user)
        user.password = payload.new_password
        self.db_session.flush()
        return is_valid

    def password_change_validation(self, payload: PasswordChangeData, user: tp.Any) -> bool:
        # The current password first: nothing about the new one is checked,
        # let alone sent to another service, for someone who does not know it.
        validations = [
            (
                self.verify_password(user=user, password=payload.current_password),
                f"{KEY_PREFIX_PROFILE_CHANGE_PASSWORD_FORM}.INVALID_CREDENTIALS",
            ),
            (
                self.assess_password_strength(payload.new_password) >= MIN_SCORE,
                f"{KEY_PREFIX_PROFILE_CHANGE_PASSWORD_FORM}.PASSWORD_STRENGTH_TOO_WEAK",
            ),
            (
                MIN_PASSWORD_LENGTH <= len(payload.new_password) <= MAX_PASSWORD_LENGTH,
                f"{KEY_PREFIX_PROFILE_CHANGE_PASSWORD_FORM}.INCORRECT_PASSWORD_LENGTH",
            ),
        ]
        for condition, error_message in validations:
            if not condition:
                raise ValueError(error_message)

        if self.is_password_breached(payload.new_password):
            raise ValueError(
                f"{KEY_PREFIX_PROFILE_CHANGE_PASSWORD_FORM}.PASSWORD_LEAKED_EASY_TO_GUESS"
            )
        return True
