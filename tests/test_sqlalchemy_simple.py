"""Tests for tet.sqlalchemy.simple: the request's SQLAlchemy session."""

from sqlalchemy.orm import Session

from tet.services import RequestScopedBaseService, autowired


class SessionUser(RequestScopedBaseService):
    db_session: Session = autowired(Session)


class Context:
    pass


def test_request_has_one_session_with_and_without_a_context(pyramid_request, db_engine):
    pyramid_request.context = Context()

    in_a_service = SessionUser(request=pyramid_request).db_session
    in_a_subscriber = pyramid_request.find_service(Session)

    assert in_a_subscriber is in_a_service


def test_request_has_one_session_across_contexts(pyramid_request, db_engine):
    pyramid_request.context = Context()
    first = pyramid_request.find_service(Session)
    pyramid_request.context = Context()

    assert pyramid_request.find_service(Session) is first
    assert pyramid_request.find_service(Session, context=Context()) is first
