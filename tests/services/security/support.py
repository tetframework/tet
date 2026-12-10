"""Helpers for tests that drive the auth views over HTTP and then read the database.

The tests commit their own setup and read the outcome on fresh connections, so
what they assert is what the request's transaction left behind.
"""

import dataclasses
import secrets
import time
import typing as tp

import pyotp
from pyramid.request import Request
from sqlalchemy import delete, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from webtest import TestApp
from webtest.response import TestResponse

from tests.models.accounts import (
    AuditEntry,
    ConstructorToken,
    MultiFactorAuthenticationMethod,
    OwnerToken,
    RateLimitAttempt,
    Token,
    TOTPReplayState,
    User,
)
from tests.services.utils.urls import auth_url
from tet.config import Configurator
from tet.security.compat import Allow, Authenticated
from tet.security.config import TOKEN_ID_BYTE_LENGTH, AuthLoginResult
from tet.security.events import TetAuthEvent
from tet.security.payload import json_object, string_field

PROJECT_PREFIX = "tet"
REFRESH_COOKIE_NAME = "refresh-token"
FAILED_ATTEMPT = "failed-attempt"
TOTP_STEP_SECONDS = 30
SIGNING_KEY = secrets.token_urlsafe(32)


@dataclasses.dataclass
class Account:
    id: int
    email: str
    password: str


class RootFactory:
    __acl__ = [(Allow, Authenticated, "view")]

    def __init__(self, request: Request):
        self.request = request


def login_callback_for(user_model: type) -> tp.Callable[[Request], AuthLoginResult]:
    """Return a login callback for the users of *user_model*."""

    def login_callback(request: Request) -> AuthLoginResult:
        """Check the password and record a failed attempt, as an application's callback does."""
        payload = json_object(request)
        identity = string_field(payload, "user_identity")
        password = string_field(payload, "password")
        session = request.find_service(Session)
        user = session.scalars(select(user_model).where(user_model.email == identity)).one_or_none()
        if user is None or not user.validate_password(password):
            session.add(AuditEntry(event=FAILED_ATTEMPT, identity=identity))
            return AuthLoginResult(user_id=None, named_identity=identity)
        return AuthLoginResult(
            user_id=user.id, named_identity=identity, totp_token=payload.get("totp_token")
        )

    return login_callback


login_callback = login_callback_for(User)


def record_event(event: TetAuthEvent) -> None:
    """Write an audit row in the request's transaction, as an audit subscriber does."""
    identities = (
        getattr(event, field, None)
        for field in ("named_identity", "authenticated_userid", "user_id")
    )
    identity = next((value for value in identities if value is not None), None)
    session = event.request.find_service(Session)
    session.add(
        AuditEntry(
            event=type(event).__name__,
            identity=None if identity is None else str(identity),
        )
    )
    session.flush()


def make_auth_app(
    engine: Engine,
    database_url: str,
    *,
    commit_veto: bool = False,
    subscribers: tuple = (),
    **token_authentication,
) -> TestApp:
    """Build an application with the auth views and an audit subscriber.

    ``commit_veto`` sets ``tm.commit_veto = pyramid_tm.default_commit_veto``.
    ``subscribers`` are ``(handler, event_class)`` pairs registered after the
    audit subscriber.
    """
    settings = {"sqlalchemy.url": database_url}
    if commit_veto:
        settings["tm.commit_veto"] = "pyramid_tm.default_commit_veto"
    arguments = dict(
        long_term_token_model=Token,
        multi_factor_auth_method_model=MultiFactorAuthenticationMethod,
        user_model=User,
        project_prefix=PROJECT_PREFIX,
        login_callback=login_callback,
        jwk_resolver=lambda request: SIGNING_KEY,
        totp_replay_state_model=TOTPReplayState,
        rate_limit_model=RateLimitAttempt,
    )
    arguments.update(token_authentication)
    with Configurator(settings=settings) as config:
        config.include("tet.sqlalchemy.simple")
        config.include("pyramid_tm")
        config.setup_sqlalchemy(engine=engine)
        config.set_root_factory(RootFactory)
        config.include("tet.security.authentication", route_prefix=auth_url())
        config.set_token_authentication(**arguments)
        config.add_subscriber(record_event, TetAuthEvent)
        for handler, event_class in subscribers:
            config.add_subscriber(handler, event_class)
        return TestApp(config.make_wsgi_app())


def create_account(engine: Engine) -> Account:
    email = f"{secrets.token_hex(8)}@failure-paths.invalid"
    password = secrets.token_urlsafe(16)
    with Session(engine) as session, session.begin():
        user = User(email=email, name=email, display_name="Failure Paths")
        user.password = password
        session.add(user)
        session.flush()
        return Account(id=user.id, email=email, password=password)


def clear_audit_entries(engine: Engine) -> None:
    with Session(engine) as session, session.begin():
        session.execute(delete(AuditEntry))


def delete_account(engine: Engine, account: Account) -> None:
    with Session(engine) as session, session.begin():
        session.execute(delete(Token).where(Token.user_id == account.id))
        session.execute(delete(OwnerToken).where(OwnerToken.owner_id == account.id))
        session.execute(delete(ConstructorToken).where(ConstructorToken.user_id == account.id))
        session.execute(
            delete(MultiFactorAuthenticationMethod).where(
                MultiFactorAuthenticationMethod.user_id == account.id
            )
        )
        session.execute(delete(TOTPReplayState).where(TOTPReplayState.user_id == account.id))
        session.execute(delete(User).where(User.id == account.id))


def log_in(
    app: TestApp,
    account: Account,
    *,
    status: int = 200,
    headers: dict[str, str] | None = None,
    **overrides,
) -> TestResponse:
    body = {"user_identity": account.email, "password": account.password, **overrides}
    return app.post_json(auth_url("login"), body, status=status, headers=headers)


def bearer(login_response: TestResponse) -> dict[str, str]:
    return {"Authorization": f"Bearer {login_response.json['access_token']}"}


def present_refresh_cookie(app: TestApp, refresh_token: str | None) -> None:
    """Make the next requests carry exactly this refresh cookie, or none.

    The cookie is ``Secure``, so WebTest would not send back the one the login
    response set over plain HTTP.
    """
    app.reset()
    if refresh_token is not None:
        app.set_cookie(REFRESH_COOKIE_NAME, refresh_token)


def token_id(refresh_token: str) -> int:
    payload = bytes.fromhex(refresh_token[len(PROJECT_PREFIX) :])
    return int.from_bytes(payload[:TOKEN_ID_BYTE_LENGTH], "little")


def stored_token_ids(engine: Engine, account: Account) -> set[int]:
    with Session(engine) as session:
        return set(session.scalars(select(Token.id).where(Token.user_id == account.id)))


def audit_events(engine: Engine) -> list[str]:
    with Session(engine) as session:
        return list(session.scalars(select(AuditEntry.event).order_by(AuditEntry.id)))


def audit_entries(engine: Engine) -> list[tuple[str, str | None]]:
    """Return ``(event, identity)`` of every audit row, oldest first."""
    with Session(engine) as session:
        rows = session.execute(
            select(AuditEntry.event, AuditEntry.identity).order_by(AuditEntry.id)
        )
        return [tuple(row) for row in rows]


def password_is(engine: Engine, account: Account, password: str) -> bool:
    with Session(engine) as session:
        return session.get(User, account.id).validate_password(password)


def totp_code(secret: str) -> str:
    """Return the current code of *secret*, one the server will still accept.

    A code is valid for its 30-second step only.  In the last moments of a
    step, wait for the next one, so that the request arrives in the step the
    code was made in.
    """
    remaining = TOTP_STEP_SECONDS - time.time() % TOTP_STEP_SECONDS
    if remaining < 2:
        time.sleep(remaining + 0.05)
    return pyotp.TOTP(secret).now()


def enrol_totp(app: TestApp, login_response: TestResponse) -> str:
    """Set up and verify a TOTP method; return its secret."""
    headers = bearer(login_response)
    setup = app.post_json(auth_url("mfa", "app", "setup"), {"method_type": "totp"}, headers=headers)
    secret = setup.json["secret"]
    app.post_json(auth_url("mfa", "app", "verify"), {"token": totp_code(secret)}, headers=headers)
    return secret


def totp_methods(engine: Engine, account: Account) -> list[tuple[bool, bool, str | None]]:
    """Return ``(is_active, verified, secret)`` of each of the account's TOTP methods."""
    model = MultiFactorAuthenticationMethod
    with Session(engine) as session:
        methods = session.scalars(
            select(model).where(model.user_id == account.id).order_by(model.id)
        )
        return [
            (method.is_active, method.verified, (method.data or {}).get("secret"))
            for method in methods
        ]
