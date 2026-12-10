import functools

import pytest
from sqlalchemy import create_engine, inspect, text

from tests.services.security import support

TARGET_MODULE = "test_authentication.py"


def pytest_collection_modifyitems(config, items):
    """
    Pre-filter: split items into those in test_authentication.py and others.

    More detail about this hook https://docs.pytest.org/en/7.1.x/reference/reference.html#pytest.hookspec.pytest_collection
    """
    auth_items = [item for item in items if TARGET_MODULE in str(item.fspath)]
    other_items = [item for item in items if TARGET_MODULE not in str(item.fspath)]

    kept_items = other_items + auth_items
    items[:] = kept_items


@pytest.fixture(autouse=True, scope="session")
def _cleanup_mfa_from_previous_runs(database_url):
    """Remove MFA methods left over from a previous test run."""
    engine = create_engine(database_url)
    try:
        with engine.begin() as conn:
            # A fresh database has no tables yet
            if inspect(conn).has_table("multi_factor_authentication_method"):
                conn.execute(text("DELETE FROM multi_factor_authentication_method"))
    finally:
        engine.dispose()


@pytest.fixture()
def make_auth_app(db_engine, database_url):
    """Build an auth application: ``make_auth_app(commit_veto=True)``.

    The audit table is emptied before and after: the applications write to it
    on every request, and the tests assert on all of it.
    """
    support.clear_audit_entries(db_engine)
    yield functools.partial(support.make_auth_app, db_engine, database_url)
    support.clear_audit_entries(db_engine)


@pytest.fixture()
def account(db_engine):
    """A committed user of its own for the test, removed afterwards with what it left."""
    account = support.create_account(db_engine)
    yield account
    support.delete_account(db_engine, account)
