import json
import logging
import typing as tp

from pyramid.httpexceptions import (
    HTTPForbidden,
    HTTPUnauthorized,
    HTTPBadRequest,
    HTTPException,
    HTTPInternalServerError,
    HTTPTooManyRequests,
)
from pyramid.request import Request
from pyramid.response import Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from tet.services import autowired
import tet.security.events as security_events
from tet.security.config import (
    CookieAttributes,
    PasswordChangeData,
    AuthLoginResult,
    MultiFactorAuthMethodType,
    DEFAULT_UNAUTHORIZED_MESSAGE,
)
from tet.security.payload import NOT_JSON_MESSAGE, bad_request, json_object, string_field
from tet.security.tokens import TetTokenService
from tet.security.auth import TetAuthService
from tet.security.mfa import TetMultiFactorAuthenticationService
from tet.security.rate_limit import TetRateLimitService

logger = logging.getLogger(__name__)

TRANSACTION_HEADER = "X-Tm"


def _remove_transaction_header(request: Request, response: Response) -> None:
    response.headers.pop(TRANSACTION_HEADER, None)


def _one_time_code(value: tp.Any) -> str:
    """Return the TOTP code a client sent as a string or, as some do, as a number."""
    if isinstance(value, str):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    raise bad_request("The one-time code must be a string.")


class AuthViews:
    """The auth views.

    A view that fails *returns* its error response instead of raising it: the
    failure is what an audit trail must record, and what the application's
    subscribers and login callback wrote about it (an audit row, a
    failed-attempt counter) is committed only when the view returns.

    So each view does its own writes inside :meth:`_undoable`, which rolls them
    back to a savepoint when the view fails, and answers through
    :meth:`_failure`.  A failed request then commits the record of the failure
    and nothing else.
    """

    token_service: TetTokenService = autowired(TetTokenService)
    auth_service: TetAuthService = autowired(TetAuthService)
    multi_factor_auth_service: TetMultiFactorAuthenticationService = autowired(
        TetMultiFactorAuthenticationService
    )
    rate_limit_service: TetRateLimitService = autowired(TetRateLimitService)
    db_session: Session = autowired(Session)

    def __init__(self, request: Request):
        self.request = request
        self.registry = request.registry
        self.response = request.response
        self.project_prefix = self.registry.tet_auth_project_prefix
        self.long_term_token_cookie_name = self.registry.tet_auth_long_term_token_cookie_name
        self.long_term_token_expiration_mins = (
            self.registry.tet_auth_long_term_token_expiration_mins
        )
        self.route_prefix = self.registry.tet_auth_route_prefix
        self.login_callback = self.registry.tet_auth_login_callback
        self.cookie_attributes: tp.Optional[CookieAttributes] = (
            self.registry.tet_auth_cookie_attributes
        )
        self.login_rate_limit_max_attempts: int = (
            self.registry.tet_auth_login_rate_limit_max_attempts
        )
        self.login_rate_limit_window_seconds: int = (
            self.registry.tet_auth_login_rate_limit_window_seconds
        )

    def _undoable(self) -> tp.ContextManager:
        """Return a savepoint that takes the view's writes with it when the block raises.

        Events fired inside the block belong to it: when a subscriber of the
        success event fails, the change it was to record is undone too.
        """
        return self.db_session.begin_nested()

    def _failure(self, response: Response) -> Response:
        """Answer with *response* and commit what was recorded about the failure.

        pyramid_tm commits when a view returns.  ``X-Tm: commit`` keeps that
        true when the application vetoes commits on 4xx and 5xx responses
        (``tm.commit_veto = pyramid_tm.default_commit_veto``); the header is
        removed again before the response leaves the application.

        Call this only once the view's own writes are rolled back, that is
        outside :meth:`_undoable`.
        """
        response.headers[TRANSACTION_HEADER] = "commit"
        self.request.add_response_callback(_remove_transaction_header)
        return response

    def _require_authenticated_userid(self) -> tp.Any:
        user_id = self.request.authenticated_userid
        if user_id is None:
            raise HTTPUnauthorized(json_body={"message": DEFAULT_UNAUTHORIZED_MESSAGE})
        return user_id

    def _client_address(self) -> str:
        """Name the client for the rate limit, without trusting what the client sent.

        ``request.client_addr`` is the first entry of ``X-Forwarded-For``, which
        the client writes: a new value for each attempt would be a new bucket
        for each attempt.
        """
        callback = self.registry.tet_auth_client_address_callback
        address = callback(self.request) if callback else self.request.remote_addr
        return address or "unknown"

    def login(self) -> dict[str, tp.Any]:
        rate_limit_key = f"login:{self._client_address()}"
        max_attempts = self.login_rate_limit_max_attempts
        window = self.login_rate_limit_window_seconds
        if self.rate_limit_service.check_rate_limit(rate_limit_key, max_attempts, window):
            raise HTTPTooManyRequests(
                json_body={"message": "Too many login attempts. Please try again later."}
            )

        try:
            auth_result: AuthLoginResult = self.login_callback(self.request)
        except (HTTPBadRequest, json.JSONDecodeError, UnicodeDecodeError) as e:
            # The callback could not read the request: it said so itself, or
            # ``request.json_body`` did.  Nobody was identified, but it was an
            # attempt, and it is recorded as one.
            self.registry.notify(
                security_events.AuthnLoginFail(request=self.request, named_identity=None)
            )
            return self._failure(
                e if isinstance(e, HTTPBadRequest) else bad_request(NOT_JSON_MESSAGE)
            )
        user_id = auth_result.user_id
        named_identity = auth_result.named_identity
        response_payload: dict[str, tp.Any] = {"success": True}

        # The login callback ran outside the savepoint: what it recorded about
        # the attempt stays, whatever happens to the tokens below.
        try:
            with self._undoable():
                if not auth_result:
                    raise HTTPUnauthorized(json_body={"message": DEFAULT_UNAUTHORIZED_MESSAGE})

                if self.multi_factor_auth_service.is_totp_mfa_enabled(user_id):
                    totp_token = auth_result.totp_token
                    if totp_token is not None:
                        totp_token = _one_time_code(totp_token)
                    if not totp_token:
                        response_payload[auth_result.mfa_required_key] = True
                        return response_payload

                    return self.multi_factor_auth_service.handle_totp_challenge(
                        user_id=user_id,
                        totp_token=totp_token,
                        cookie_attributes=self.cookie_attributes,
                        named_identity=named_identity,
                    )

                refresh_token = self.token_service.create_long_term_token(
                    user_id=user_id, project_prefix=self.project_prefix
                )
                access_token = self.token_service.create_short_term_jwt(user_id)

                self.auth_service.set_cookies(
                    cookie_attributes=self.cookie_attributes,
                    refresh_token=refresh_token,
                )
                response_payload["access_token"] = access_token
                response_payload["refresh_token"] = refresh_token

                self.registry.notify(
                    security_events.AuthnLoginSuccess(
                        request=self.request, named_identity=named_identity
                    )
                )
                return response_payload

        except KeyError as e:
            self.registry.notify(
                security_events.AuthnLoginFail(request=self.request, named_identity=named_identity)
            )
            logger.exception(f"Missing required field during login: {str(e)}")
            return self._failure(HTTPBadRequest(json_body={"message": "Missing required field."}))
        except HTTPException as e:
            self.registry.notify(
                security_events.AuthnLoginFail(request=self.request, named_identity=named_identity)
            )
            return self._failure(e)
        except Exception as e:
            logger.exception(f"Error during login: {str(e)}")
            self.registry.notify(
                security_events.AuthnLoginFail(request=self.request, named_identity=named_identity)
            )
            return self._failure(HTTPInternalServerError(json_body={"message": "Login failed"}))

    def mfa_verify(self) -> dict:
        """
        Verifies the TOTP code for the currently authenticated user.

        Raises:
            HTTPUnauthorized: If no authenticated user ID is found in the request.

        Returns:
            dict: Result of the TOTP verification for the user.
        """
        user_id = self._require_authenticated_userid()
        payload = json_object(self.request)
        if payload.get("token") is None:
            raise bad_request("Missing required field: token.")
        token = _one_time_code(payload["token"])
        try:
            return self.multi_factor_auth_service.handle_totp_verify(user_id=user_id, token=token)
        except HTTPException as e:
            raise e
        except Exception as e:
            logger.exception(f"Error verifying MFA: {e}")
            raise HTTPInternalServerError(json_body={"message": "Failed to verify MFA"}) from e

    def _presented_refresh_token(self) -> tp.Any:
        """Return the refresh token of the request: the cookie, else the JSON body's."""
        refresh_token = self.request.cookies.get(self.long_term_token_cookie_name)
        if not refresh_token:
            try:
                body = self.request.json_body
            except ValueError:  # no body, or not JSON
                body = None
            if isinstance(body, dict) and isinstance(body.get("refresh_token"), str):
                refresh_token = body["refresh_token"]
        return refresh_token

    def refresh_token(self) -> tp.Union[tp.Dict[str, tp.Any], HTTPUnauthorized]:
        refresh_token = self._presented_refresh_token()
        if not refresh_token:
            raise HTTPUnauthorized(json_body={"message": DEFAULT_UNAUTHORIZED_MESSAGE})

        access_token = self.auth_service.validate_and_create_jwt(refresh_token=refresh_token)
        return {"success": True, "access_token": access_token}

    def change_password(self):
        user_id = None
        try:
            with self._undoable():
                user_id = self._require_authenticated_userid()
                data = json_object(self.request)
                payload = PasswordChangeData(
                    current_password=string_field(data, "currentPassword"),
                    new_password=string_field(data, "newPassword"),
                )
                user = self.auth_service.get_current_user(user_id)
                is_valid = self.auth_service.change_password(payload=payload, user=user)
                self.token_service.delete_other_tokens(user=user)
                self.registry.notify(
                    security_events.AuthnPasswordChange(
                        request=self.request, authenticated_userid=user_id
                    )
                )
                return {"success": is_valid}
        except ValueError as e:
            self.registry.notify(
                security_events.AuthnPasswordChangeFail(
                    request=self.request, authenticated_userid=user_id
                )
            )
            logger.error(f"Error while validating password change: {e}")
            return self._failure(
                HTTPForbidden(
                    json_body={"message": "Invalid password change request", "success": False}
                )
            )
        except HTTPException as e:
            self.registry.notify(
                security_events.AuthnPasswordChangeFail(
                    request=self.request, authenticated_userid=user_id
                )
            )
            return self._failure(e)
        except Exception as e:
            logger.exception(f"Error changing password: {e}")
            self.registry.notify(
                security_events.AuthnPasswordChangeFail(
                    request=self.request, authenticated_userid=user_id
                )
            )
            return self._failure(
                HTTPForbidden(json_body={"message": "Failed to change password", "success": False})
            )

    def logout(self) -> tp.Union[tp.Dict[str, tp.Any], HTTPForbidden, Response]:
        user_id = None
        try:
            with self._undoable():
                # The refresh token is the credential of a logout: it names the
                # session, and holding it is all the right needed to end it.
                # The access token may well have expired by now.
                user_id = self.request.authenticated_userid
                token = self.token_service.find_token(self._presented_refresh_token())
                if token is None:
                    raise self._nothing_to_log_out(user_id)
                user_id = getattr(token, self.token_service.user_id_column)
                self.token_service.delete_token(token=token)
                self.registry.notify(
                    security_events.AuthnCurrentRefreshTokenRevoked(
                        request=self.request, authenticated_userid=user_id
                    )
                )
                self.registry.notify(
                    security_events.AuthnLogoutSuccess(request=self.request, user_id=user_id)
                )
            self.auth_service.forget_refresh_cookie(self.request.response)
            return {"success": True}
        except HTTPException as e:
            self.registry.notify(
                security_events.AuthnLogoutFail(request=self.request, user_id=user_id)
            )
            return self._failure(e)
        except SQLAlchemyError as e:
            logger.exception(f"Database error during logout: {e}")
            self.registry.notify(
                security_events.AuthnCurrentRefreshTokenRevokeFail(
                    request=self.request, authenticated_userid=user_id
                )
            )
            return self._failure(
                HTTPForbidden(json_body={"message": "Failed to logout", "success": False})
            )
        except Exception as e:
            logger.exception(f"Error logging out: {e}")
            self.registry.notify(
                security_events.AuthnLogoutFail(request=self.request, user_id=user_id)
            )
            return self._failure(
                HTTPForbidden(json_body={"message": "Failed to logout", "success": False})
            )

    def _nothing_to_log_out(self, user_id: tp.Any) -> HTTPException:
        """Build the error of a logout that presented no valid refresh token."""
        if user_id is None:
            error = HTTPUnauthorized(json_body={"message": DEFAULT_UNAUTHORIZED_MESSAGE})
        else:
            error = HTTPForbidden(json_body={"message": "Failed to logout", "success": False})
        if self.long_term_token_cookie_name in self.request.cookies:
            self.auth_service.forget_refresh_cookie(error)
        return error

    @staticmethod
    def _method_type(payload: dict[str, tp.Any]) -> MultiFactorAuthMethodType:
        name = string_field(payload, "method_type")
        try:
            return MultiFactorAuthMethodType(name)
        except ValueError:
            raise bad_request(f"Unsupported MFA method type: {name}") from None

    def disable_mfa_method(self):
        user_id = None
        mfa_method_type = None
        try:
            with self._undoable():
                user_id = self._require_authenticated_userid()
                payload = json_object(self.request)
                mfa_method_type = self._method_type(payload)
                # An access token is not enough to remove the second factor.
                password = string_field(payload, "password", required=False)
                user = self.auth_service.get_current_user(user_id=user_id)
                if (
                    user is None
                    or password is None
                    or not self.auth_service.verify_password(user=user, password=password)
                ):
                    raise HTTPForbidden(json_body={"message": "Invalid password."})
                self.multi_factor_auth_service.disable_method(
                    user_id=user_id, method_type=mfa_method_type
                )
                self.registry.notify(
                    security_events.AuthnMfaMethodDisabled(
                        request=self.request,
                        authenticated_userid=user_id,
                        method=mfa_method_type.value,
                    )
                )
                return {"success": True}
        except HTTPException as e:
            self.registry.notify(
                security_events.AuthnMfaMethodDisableFail(
                    request=self.request,
                    authenticated_userid=user_id,
                    method=mfa_method_type.value if mfa_method_type else None,
                )
            )
            return self._failure(e)
        except Exception as e:
            logger.exception(f"Error disabling MFA method: {e}")
            self.registry.notify(
                security_events.AuthnMfaMethodDisableFail(
                    request=self.request,
                    authenticated_userid=user_id,
                    method=mfa_method_type.value if mfa_method_type else None,
                )
            )
            return self._failure(
                HTTPForbidden(json_body={"message": "Failed to disable MFA method"})
            )

    def revoke_other_tokens(self):
        user_id = None
        try:
            with self._undoable():
                user_id = self._require_authenticated_userid()
                password = string_field(json_object(self.request), "password", required=False)
                user = self.auth_service.get_current_user(user_id=user_id)
                if user is None:
                    raise HTTPUnauthorized(json_body={"message": "Unauthorized", "success": False})

                if not self.auth_service.verify_password(user=user, password=password or ""):
                    raise HTTPUnauthorized(json_body={"message": "Unauthorized", "success": False})

                self.token_service.delete_other_tokens(user=user)
                self.registry.notify(
                    security_events.AuthnRefreshTokensRevoked(
                        request=self.request,
                        authenticated_userid=user_id,
                    )
                )
                return {"success": True}
        except HTTPException as e:
            self.registry.notify(
                security_events.AuthnRefreshTokenRevokeFail(
                    request=self.request,
                    authenticated_userid=user_id,
                )
            )
            return self._failure(e)
        except Exception as e:
            logger.exception(f"Error revoking other tokens: {e}")
            self.registry.notify(
                security_events.AuthnRefreshTokenRevokeFail(
                    request=self.request,
                    authenticated_userid=user_id,
                )
            )
            return self._failure(
                HTTPForbidden(
                    json_body={"message": "Failed to revoke other tokens", "success": False}
                )
            )

    def get_mfa_methods(self) -> dict[str, tp.List[tp.Any]]:
        user_id = self._require_authenticated_userid()
        try:
            mfa_methods: tp.List[tp.Any] = (
                self.multi_factor_auth_service.get_active_methods_by_user_id(user_id=user_id)
            )
            return {"method_types": [mfa_method.method_type.value for mfa_method in mfa_methods]}
        except HTTPException as e:
            raise e
        except Exception as e:
            logger.exception(f"Error retrieving MFA methods: {e}")
            raise HTTPInternalServerError(
                json_body={"message": "Failed to retrieve MFA methods"}
            ) from e

    def generate_mfa_totp(self):
        user_id = self._require_authenticated_userid()
        method_type = self._method_type(json_object(self.request))
        user = self.auth_service.get_current_user(user_id=user_id)
        try:
            if method_type is MultiFactorAuthMethodType.TOTP:
                return self.multi_factor_auth_service.handle_totp_setup(
                    user=user, project_prefix=self.project_prefix
                )
            raise bad_request(f"Unsupported MFA method type: {method_type.value}")
        except HTTPException as e:
            raise e
        except Exception as e:
            logger.exception(f"Error generating TOTP method: {e}")
            raise HTTPInternalServerError(
                json_body={"message": "Failed to generate TOTP method"}
            ) from e
