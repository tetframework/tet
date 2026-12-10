import dataclasses
import hashlib
import hmac
import logging
import secrets
import typing as tp
import uuid

from datetime import datetime, timedelta

import jwt
from pyramid.request import Request
from sqlalchemy.orm import Session
from sqlalchemy.sql import delete, select

from tet.services import RequestScopedBaseService, autowired
from tet.security.config import JWTRegisteredClaims, TOKEN_ID_BYTE_LENGTH
from tet.security.models import insert_row
from tet.util.clock import utc_now

logger = logging.getLogger(__name__)


class TetTokenService(RequestScopedBaseService):
    db_session: Session = autowired(Session)

    def __init__(self, request: Request):
        super().__init__(request=request)
        self.project_prefix: str = self.registry.tet_auth_project_prefix
        self.long_term_token_model: tp.Any = self.registry.tet_auth_long_term_token_model
        self.long_term_token_cookie_name: str = self.registry.tet_auth_long_term_token_cookie_name
        self.user_id_column: str = self.registry.tet_auth_user_id_column
        self.jwt_expiration_mins: int = self.registry.tet_auth_jwt_expiration_mins
        self.long_term_token_expiration_mins: int = (
            self.registry.tet_auth_long_term_token_expiration_mins
        )
        self.jwt_algorithm: str = self.registry.tet_auth_jwt_algorithm
        self.jwt_claims: JWTRegisteredClaims = self.registry.tet_auth_jwt_claims

    def create_long_term_token(
        self,
        *,
        user_id: tp.Any,
        project_prefix: str,
        expire_timestamp: tp.Optional[datetime] = None,
    ) -> str:
        """
        Generates a long-term token for a user with a project-specific prefix and stores it in the database.

        Args:
            user_id: The ID of the user for whom the token is generated.
            project_prefix: A prefix indicating the project this token is for.
            expire_timestamp: (Optional) Expiration timestamp for the token.

        Returns:
            The plaintext long-term token with the project-specific prefix.
        """
        if not expire_timestamp:
            expire_timestamp = utc_now() + timedelta(minutes=self.long_term_token_expiration_mins)

        secret = secrets.token_bytes(32)
        hashed_secret = hashlib.sha256(secret).digest()

        stored_token = insert_row(
            self.db_session,
            self.long_term_token_model,
            secret_hash=hashed_secret.hex(),
            created_at=utc_now(),
            expires_at=expire_timestamp,
            **{self.user_id_column: user_id},
        )

        token_id = stored_token.id.to_bytes(TOKEN_ID_BYTE_LENGTH, "little")
        payload = token_id + secret
        token = f"{project_prefix}{payload.hex().upper()}"

        return token

    def retrieve_and_validate_token(self, *, token: str, prefix: str) -> tp.Any:
        """
        Retrieves and validates a long-term token from the database.

        Args:
            token: The token string to validate.
            prefix: The expected project-specific prefix for the token.

        Returns:
            The validated Token object from the database.

        Raises:
            ValueError: If the token is invalid, expired, or not found.
        """
        if not token.startswith(prefix):
            raise ValueError("Invalid token prefix")

        payload_hex = token[len(prefix) :]
        payload = bytes.fromhex(payload_hex)
        token_id_bytes = payload[:TOKEN_ID_BYTE_LENGTH]
        secret = payload[TOKEN_ID_BYTE_LENGTH:]

        token_id = int.from_bytes(token_id_bytes, "little")

        token_model = self.long_term_token_model
        token_from_db = self.db_session.scalars(
            select(token_model).where(token_model.id == token_id)
        ).one_or_none()

        if not token_from_db:
            raise ValueError("Token not found")

        if not hmac.compare_digest(
            token_from_db.secret_hash, hashlib.sha256(secret).digest().hex()
        ):
            raise ValueError("Invalid token")

        if token_from_db.expires_at and token_from_db.expires_at < utc_now():
            raise ValueError("Token expired")

        return token_from_db

    def create_short_term_jwt(self, user_id: tp.Any) -> str:
        """
        Generates a short-term JWT with a configurable expiration.

        Args:
            user_id: The ID of the user for whom the JWT is generated.
        Returns:
            The encoded JWT as a string.
        """
        if not user_id:
            raise ValueError("User ID is required")

        payload = dataclasses.replace(self.jwt_claims)
        # JSON has no UUID: the claim carries its string form, and
        # user_id_from_claim() turns it back.
        payload.user_id = str(user_id) if isinstance(user_id, uuid.UUID) else user_id
        payload.iat = utc_now()
        payload.exp = payload.iat + timedelta(minutes=self.jwt_expiration_mins)
        return jwt.encode(
            payload.to_dict(),
            self.registry.tet_auth_jwk_resolver(self.request),
            algorithm=self.jwt_algorithm,
        )

    def verify_jwt(self, token: str) -> tp.Optional[tp.Dict[str, tp.Any]]:
        """
        Verifies and decodes a JWT, ensuring it is valid and not expired.

        Args:
            token (str): The JWT to verify.

        Returns:
            - The ``decoded payload`` if the JWT is valid
            - ``None`` if the JWT is invalid or expired
        """
        try:
            payload = jwt.decode(
                token,
                self.registry.tet_auth_jwk_resolver(self.request),
                algorithms=[self.jwt_algorithm],
                # PyJWT checks exp only when the claim is there: a token
                # without one would be valid for as long as the key is.
                options={"require": ["exp"]},
                leeway=self.jwt_claims.leeway,
                audience=self.jwt_claims.aud,
                subject=self.jwt_claims.sub,
                issuer=self.jwt_claims.iss,
            )
            return payload
        except jwt.InvalidTokenError:
            return None

    def user_id_from_claim(self, claim: tp.Any) -> tp.Any:
        """Return the ``user_id`` claim of a JWT as the type of the user's key.

        The claim of a UUID key is a string.  Compared with a ``uuid.UUID`` it
        would never be equal, so an ownership check written as
        ``record.owner_id == request.authenticated_userid`` would refuse every
        owner.  Whether to convert is read from the token model's user column.
        """
        if not isinstance(claim, str):
            return claim
        try:
            is_uuid = self._user_id_attribute.type.python_type is uuid.UUID
        except NotImplementedError:
            return claim
        if not is_uuid:
            return claim
        try:
            return uuid.UUID(claim)
        except ValueError:
            return None

    def find_token(self, token: tp.Any) -> tp.Any:
        """Return the stored refresh token that *token* names, or ``None``.

        ``None`` for anything that is not a valid token: nothing, something
        that is not a string, a garbled, unknown, revoked or expired token.
        """
        if not token or not isinstance(token, str):
            return None
        try:
            return self.retrieve_and_validate_token(token=token, prefix=self.project_prefix)
        except ValueError:
            return None

    def _current_token_or_none(self) -> tp.Any:
        return self.find_token(self.request.cookies.get(self.long_term_token_cookie_name))

    @property
    def _user_id_attribute(self) -> tp.Any:
        return getattr(self.long_term_token_model, self.user_id_column)

    def _delete_execution(self, condition: list) -> None:
        stmt = delete(self.long_term_token_model).where(*condition)
        self.db_session.execute(stmt)
        self.db_session.flush()

    def delete_other_tokens(self, *, user: tp.Any = None) -> None:
        """Delete the user's refresh tokens, sparing the one in the request's cookie.

        Without a valid cookie nothing tells which session is the caller's, so
        every token of the user is deleted: revoking too much costs one login,
        revoking nothing leaves a thief's session alive.
        """
        condition = [self._user_id_attribute == user.id]
        current_token = self._current_token_or_none()
        if current_token is not None:
            condition.append(self.long_term_token_model.id != current_token.id)
        self._delete_execution(condition)

    def cleanup_expired_tokens(self) -> int:
        """Delete all expired long-term tokens. Returns the number deleted."""
        stmt = delete(self.long_term_token_model).where(
            self.long_term_token_model.expires_at < utc_now()
        )
        result = self.db_session.execute(stmt)
        self.db_session.flush()
        return result.rowcount

    def delete_token(self, *, user: tp.Any = None, token: tp.Any = None) -> None:
        """Delete one refresh token.

        Either *token*, a stored token from :meth:`find_token`, or else the
        token of the request's cookie, provided it is *user*'s.
        """
        if token is not None:
            self._delete_execution([self.long_term_token_model.id == token.id])
            return
        current_token = self.retrieve_and_validate_token(
            token=self.request.cookies.get(self.long_term_token_cookie_name),
            prefix=self.project_prefix,
        )
        condition = [
            self._user_id_attribute == user.id,
            self.long_term_token_model.id == current_token.id,
        ]
        self._delete_execution(condition)
