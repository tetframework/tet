import json
import logging
import os
import secrets
import typing as tp

import pytest
from pyramid.request import Request
from pyramid.response import Response
from tet.security.compat import Allow, Authenticated, Everyone, Deny
from pyramid.testing import setUp, tearDown
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from tests.models.accounts import (
    Base,
    Token,
    User,
    MultiFactorAuthenticationMethod,
    TOTPReplayState,
    RateLimitAttempt,
)
from tet.config import Configurator as tetConfigurator
from tet.security.authentication import (
    TokenAuthenticationPolicy,
    AuthLoginResult,
)
from tet.view import view_config

logger = logging.getLogger(__name__)


def create_test_database():
    # TODO: create the DB, but for now on we assume it must exists
    pass


@pytest.fixture(scope="session")
def database_url() -> str:
    """URL of the empty PostgreSQL test database, from ``TET_TEST_DB_URL``."""
    url = os.environ.get("TET_TEST_DB_URL")
    if not url:
        pytest.fail(
            "Set TET_TEST_DB_URL to the URL of an empty PostgreSQL test database, "
            "e.g. postgresql+psycopg2://test_tet:PASSWORD@localhost:5432/test_tet",
            pytrace=False,
        )
    return url


@pytest.fixture()
def database():
    create_test_database()
    yield
    # could drop the db here, but it's probably not necessary


@pytest.fixture()
def db_engine(database, database_url):
    engine = create_engine(database_url)
    Base.metadata.create_all(engine)
    yield engine
    with engine.begin() as conn:
        conn.execute(RateLimitAttempt.__table__.delete())
        conn.execute(TOTPReplayState.__table__.delete())
    engine.dispose()


@pytest.fixture()
def transaction_manager(pyramid_request):
    return pyramid_request.tm


@pytest.fixture()
def db_session(db_engine, pyramid_request, transaction_manager):
    with transaction_manager:
        session = pyramid_request.find_service(Session)
        yield session


def login_callback(request: Request) -> AuthLoginResult:
    """This is just an example of a login callback. It should be defined by the pyramid app."""
    if not request.content_length:
        return AuthLoginResult(user_id=None)

    db_session = request.find_service(Session)

    payload = request.json_body
    named_identity = payload.get("user_identity")
    totp_token = payload.get("totp_token")

    if not named_identity:
        return AuthLoginResult(user_id=None)

    user: User = db_session.scalars(select(User).where(User.email == named_identity)).one_or_none()
    if not user or not user.validate_password(payload.get("password", "")):
        return AuthLoginResult(
            user_id=None,
            named_identity=named_identity,
        )

    return AuthLoginResult(
        user_id=user.id,
        named_identity=named_identity,
        totp_token=totp_token,
    )


# A fresh signing key per test session; never a literal, never in settings
TEST_JWT_SIGNING_KEY = secrets.token_urlsafe(32)


def jwk_resolver(request: Request) -> str:
    """Return the JWT signing key; applications fetch theirs from a secret store."""
    return TEST_JWT_SIGNING_KEY


@pytest.fixture()
def jwt_signing_key() -> str:
    """The key the test app signs JWTs with."""
    return TEST_JWT_SIGNING_KEY


@pytest.fixture()
def pyramid_request(pyramid_app, db_engine):
    with pyramid_app.request_context({}) as request:
        setUp(registry=request.registry, request=request)
        yield request
    tearDown()


class RootFactory(object):
    __acl__ = [
        (Allow, Authenticated, "view"),
        (Allow, "group:editors", "edit"),
        (Allow, Everyone, "login"),
        (Deny, Everyone, "delete"),
    ]

    def __init__(self, request):
        self.request = request


@pytest.fixture()
def pyramid_config(db_engine, database_url):
    """Fixture to create and configure a Pyramid application."""
    settings = {
        "sqlalchemy.url": database_url,
        "project_prefix": "tet",
        "pyramid.includes": ["pyramid_tm"],
    }
    with tetConfigurator() as config:
        config.add_settings(settings)
        config.include("tet.sqlalchemy.simple")
        config.include("pyramid_tm")
        config.include("pyramid_di")
        config.setup_sqlalchemy(engine=db_engine)
        config.set_root_factory(RootFactory)
        config.include("tet.security.authentication", route_prefix="/api/v1/auth")
    yield config


@view_config(route_name="home", renderer="json", permission="view")
def home_view(request: Request):
    response: Response = request.response
    response.text = json.dumps({"message": "Hello, World!"})
    response.content_type = "application/json"
    return response


@pytest.fixture()
def pyramid_app(pyramid_config):
    pyramid_config.set_token_authentication(
        long_term_token_model=Token,
        project_prefix=pyramid_config.registry.settings["project_prefix"],
        login_callback=login_callback,
        jwk_resolver=jwk_resolver,
        security_policy=TokenAuthenticationPolicy(),
        user_model=User,
        multi_factor_auth_method_model=MultiFactorAuthenticationMethod,
        totp_replay_state_model=TOTPReplayState,
        rate_limit_model=RateLimitAttempt,
    )
    pyramid_config.add_route("home", "/")
    pyramid_config.add_view(
        home_view,
        route_name="home",
        renderer="json",
        permission="view",
    )
    pyramid_config.scan("tests.services.security.subscribers.auth_subscribers")
    app = pyramid_config.make_wsgi_app()
    yield app


@pytest.fixture()
def pyramid_event_request(pyramid_event_app, db_engine):
    with pyramid_event_app.request_context({}) as request:
        setUp(registry=request.registry, request=request)
        yield request
    tearDown()


@pytest.fixture()
def pyramid_event_app(pyramid_config):
    pyramid_config.set_token_authentication(
        long_term_token_model=Token,
        project_prefix=pyramid_config.registry.settings["project_prefix"],
        login_callback=login_callback,
        jwk_resolver=jwk_resolver,
        security_policy=TokenAuthenticationPolicy(),
        user_model=User,
        multi_factor_auth_method_model=MultiFactorAuthenticationMethod,
        totp_replay_state_model=TOTPReplayState,
        rate_limit_model=RateLimitAttempt,
    )
    pyramid_config.add_route("home", "/")
    pyramid_config.add_view(
        home_view,
        route_name="home",
        renderer="json",
        permission="view",
    )
    pyramid_config.scan("tests.services.security.subscribers.auth_subscribers")
    app = pyramid_config.make_wsgi_app()
    yield app
