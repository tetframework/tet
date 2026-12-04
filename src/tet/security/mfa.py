import base64
import io
import logging
import time
import typing as tp

import pyotp
import qrcode
import qrcode.image.svg
from pyramid.httpexceptions import (
    HTTPForbidden,
    HTTPBadRequest,
    HTTPConflict,
    HTTPException,
    HTTPInternalServerError,
)
from pyramid.request import Request
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from tet.services import RequestScopedBaseService, autowired
import tet.security.events as security_events
from tet.security.config import (
    CookieAttributes,
    TOTPData,
    MultiFactorAuthMethodType,
)
from tet.security.tokens import TetTokenService
from tet.security.auth import TetAuthService

logger = logging.getLogger(__name__)


class TetMultiFactorAuthenticationService(RequestScopedBaseService):
    session: Session = autowired(Session)
    token_service: TetTokenService = autowired(TetTokenService)
    auth_service: TetAuthService = autowired(TetAuthService)

    def __init__(self, request: Request):
        super().__init__(request=request)
        self.tet_multi_factor_auth_method_model: tp.Any = (
            self.registry.tet_multi_factor_auth_method_model
        )
        self.totp_replay_state_model: tp.Any = self.registry.tet_auth_totp_replay_state_model
        self.project_prefix: str = self.registry.tet_auth_project_prefix
        self.long_term_token_cookie_name = self.registry.tet_auth_long_term_token_cookie_name
        self.long_term_token_expiration_mins = (
            self.registry.tet_auth_long_term_token_expiration_mins
        )

    def create_method(self, *, method_type: MultiFactorAuthMethodType, user_id: tp.Any, data: dict):
        """
        Create a new multifactor authentication method for a user.
        """
        new_mfa_method = self.tet_multi_factor_auth_method_model(
            method_type=method_type, user_id=user_id, data=data
        )
        self.session.add(new_mfa_method)
        self.session.flush()
        return new_mfa_method

    def disable_method(self, user_id: tp.Any, method_type: MultiFactorAuthMethodType):
        """
        Disable a multifactor authentication method for a user.
        """
        model = self.tet_multi_factor_auth_method_model
        self.session.execute(
            update(model)
            .where(model.user_id == user_id, model.method_type == method_type.value)
            .values(is_active=False, verified=False, data={})
        )

    @staticmethod
    def verify_totp(secret: tp.Any, token: tp.Any) -> bool:
        """
        Verify a one-time password for multifactor authentication.
        """
        totp = pyotp.TOTP(secret)
        return totp.verify(token)

    def get_method(
        self,
        *,
        user_id: tp.Any,
        method_type: MultiFactorAuthMethodType,
        is_active: bool | None = True,
        verified: bool | None = True,
        for_update: bool = False,
    ):
        """
        Retrieve a multifactor authentication method for a user.

        ``is_active`` and ``verified`` each filter on the given value;
        ``None`` accepts both.  ``False`` is a filter too: the pending method
        of a setup is ``is_active=False, verified=False``, and must never
        match the method that is in use.
        """
        conditions = [
            self.tet_multi_factor_auth_method_model.user_id == user_id,
            self.tet_multi_factor_auth_method_model.method_type == method_type,
        ]
        if is_active is not None:
            conditions.append(self.tet_multi_factor_auth_method_model.is_active == is_active)
        if verified is not None:
            conditions.append(self.tet_multi_factor_auth_method_model.verified == verified)
        stmt = select(self.tet_multi_factor_auth_method_model).where(*conditions)
        if for_update:
            stmt = stmt.with_for_update()
        return self.session.scalars(stmt).one_or_none()

    def get_active_methods_by_user_id(self, *, user_id: tp.Any):
        """
        Retrieve all multifactor authentication methods by user id.
        """
        model = self.tet_multi_factor_auth_method_model
        return self.session.scalars(
            select(model).where(model.user_id == user_id, model.is_active, model.verified)
        ).all()

    def is_totp_mfa_enabled(self, user_id: tp.Any = None) -> bool:
        """
        Check if multifactor authentication is enabled for the user.
        """
        model = self.tet_multi_factor_auth_method_model
        active_count = self.session.scalar(
            select(func.count())
            .select_from(model)
            .where(model.user_id == user_id, model.is_active, model.verified)
        )
        return active_count > 0

    def handle_totp_verify(self, *, user_id: tp.Any, token: tp.Any) -> dict:
        try:
            totp_mfa_method = self.get_method(
                user_id=user_id,
                method_type=MultiFactorAuthMethodType.TOTP,
                is_active=False,
                verified=False,
            )
            if not totp_mfa_method:
                raise HTTPForbidden(
                    json_body={"message": "Two-factor authentication method not found."}
                )

            setup_key = totp_mfa_method.data.get("secret") if totp_mfa_method.data else None
            if not setup_key:
                raise HTTPBadRequest(json_body={"message": "Missing TOTP secret."})

            is_valid = self.verify_totp(secret=setup_key, token=token)

            if not is_valid:
                raise HTTPForbidden(json_body={"message": "Two-factor authentication failed."})

            totp_mfa_method.mark_used()
            totp_mfa_method.verified = True
            totp_mfa_method.is_active = True
            return {"success": is_valid}
        except KeyError as e:
            logger.exception(f"details {str(e)}")
            raise HTTPBadRequest(json_body={"message": "Missing required field."}) from e
        except HTTPException:
            raise
        except Exception as e:
            logger.exception(f"details {str(e)}")
            raise HTTPInternalServerError(json_body={"message": "TOTP verification failed."}) from e

    def _enforce_totp_replay(self, user_id: tp.Any, time_step: int) -> None:
        """Reject a TOTP code whose time-step has already been used.

        Keeps a single high-water-mark row per user in the (UNLOGGED) replay
        state table, updated in place -- no history, no cleanup.  The caller
        must already hold the method-row ``FOR UPDATE`` lock, which serialises
        concurrent challenges and makes the first-use insert race-free.
        """
        if not self.totp_replay_state_model:
            return

        model = self.totp_replay_state_model
        state = self.session.scalars(
            select(model).where(model.user_id == user_id).with_for_update()
        ).one_or_none()
        if state is None:
            self.session.add(model(user_id=user_id, last_used_time_step=time_step))
            self.session.flush()
            return

        if time_step <= state.last_used_time_step:
            raise HTTPForbidden(json_body={"message": "TOTP code already used."})
        state.last_used_time_step = time_step
        self.session.flush()

    def handle_totp_challenge(
        self,
        *,
        user_id: tp.Any,
        totp_token: str = None,
        cookie_attributes: CookieAttributes = None,
        named_identity: tp.Optional[str] = None,
    ) -> dict[str, tp.Any]:
        """Check the TOTP code of a login and issue the tokens.

        ``named_identity`` is the identity the login callback returned.  It is
        what the ``AuthnLoginSuccess`` event carries; without it the event
        carries the ``user_id``.  It is never read from the request body: the
        body is the client's, and its field names are the application's.
        """
        replay_protection = self.totp_replay_state_model is not None
        # When replay protection is on, lock the method row for the transaction
        # so two concurrent logins cannot both accept the same time-step.
        totp_mfa_method = self.get_method(
            user_id=user_id,
            method_type=MultiFactorAuthMethodType.TOTP,
            is_active=True,
            verified=True,
            for_update=replay_protection,
        )
        if not totp_mfa_method:
            raise HTTPForbidden(
                json_body={"message": "Two-factor authentication method not found."}
            )

        secret = totp_mfa_method.data.get("secret")

        if not secret:
            raise HTTPBadRequest(json_body={"message": "Missing TOTP secret."})

        is_valid = self.verify_totp(secret=secret, token=totp_token)

        if not is_valid:
            raise HTTPForbidden(json_body={"message": "Two-factor authentication failed."})

        current_time_step = int(time.time()) // 30
        self._enforce_totp_replay(user_id, current_time_step)

        totp_mfa_method.mark_used()

        refresh_token = self.token_service.create_long_term_token(
            user_id=user_id, project_prefix=self.project_prefix
        )
        access_token = self.token_service.create_short_term_jwt(user_id)

        self.auth_service.set_cookies(
            cookie_attributes=cookie_attributes,
            refresh_token=refresh_token,
        )
        self.registry.notify(
            security_events.AuthnLoginSuccess(
                request=self.request,
                named_identity=user_id if named_identity is None else named_identity,
            )
        )
        return {"success": is_valid, "access_token": access_token, "refresh_token": refresh_token}

    @staticmethod
    def _create_totp_data(issuer: str) -> TOTPData:
        secret = pyotp.random_base32()
        return TOTPData(
            secret=secret,
            issuer=issuer,
        )

    @staticmethod
    def generate_qr_img(user: tp.Any, mfa_secret: str, data: TOTPData) -> str:
        otp_uri = pyotp.totp.TOTP(mfa_secret).provisioning_uri(
            name=user.display_name, issuer_name=data.issuer
        )
        factory = qrcode.image.svg.SvgImage
        qr = qrcode.QRCode(box_size=15, border=4)
        qr.add_data(otp_uri)
        qr.make(fit=True)
        img = qr.make_image(image_factory=factory)
        buffer = io.BytesIO()
        img.save(buffer)
        return base64.b64encode(buffer.getvalue()).decode("utf-8")

    def handle_totp_setup(self, *, user: tp.Any, project_prefix: str) -> dict:
        """Create or replace the user's *pending* TOTP method and return its secret.

        A method that is in use is not replaced: that would let whoever holds
        an access token swap the second factor.  It has to be disabled first,
        which needs the password.
        """
        try:
            if self.get_method(user_id=user.id, method_type=MultiFactorAuthMethodType.TOTP):
                raise HTTPConflict(
                    json_body={
                        "message": "A TOTP method is already active. Disable it first.",
                    }
                )
            data: TOTPData = self._create_totp_data(issuer=project_prefix)
            existing_method = self.get_method(
                user_id=user.id,
                method_type=MultiFactorAuthMethodType.TOTP,
                is_active=False,
                verified=False,
            )
            if existing_method:
                existing_method.data = data.to_dict()
            else:
                self.create_method(
                    method_type=MultiFactorAuthMethodType.TOTP,
                    user_id=user.id,
                    data=data.to_dict(),
                )
                self.request.registry.notify(
                    security_events.AuthnMfaMethodCreated(
                        request=self.request,
                        authenticated_userid=user.id,
                        method=MultiFactorAuthMethodType.TOTP.value,
                    )
                )
            mfa_secret = data.secret
            img_str = self.generate_qr_img(user=user, mfa_secret=mfa_secret, data=data)
            return {"secret": mfa_secret, "qr_code": f"data:image/svg+xml;base64,{img_str}"}
        except HTTPException:
            raise
        except Exception as e:
            # Raised, not answered with success=False: a returned body commits,
            # and the pending secret would be replaced by one nobody was shown.
            logger.exception(e)
            raise HTTPInternalServerError(
                json_body={"message": "Error generating TOTP method"}
            ) from e
