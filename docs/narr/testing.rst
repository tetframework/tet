=======
Testing
=======

Tet applications and the Tet framework itself are tested with `pytest
<https://docs.pytest.org/>`_. This chapter documents the test layout actually
used in this project (Python 3.10+), the fixtures of Tet's own suite, and
practical patterns for testing your own Tet applications.

Running the Tests
=================

Install Tet together with its test dependencies from the committed
``uv.lock``, point ``TET_TEST_DB_URL`` at an empty PostgreSQL database, and
run ``pytest``::

    # Test dependencies (the security extra, pytest, pytest-cov, WebTest, ...)
    uv sync --locked --extra test

    # Full development toolchain (the test dependencies plus ruff and mypy)
    uv sync --locked --extra dev

    export TET_TEST_DB_URL=postgresql+psycopg2://test_tet:PASSWORD@localhost:5432/test_tet

    # Run the whole suite
    uv run --locked --extra test pytest

Tests that need the database fail with a clear message when
``TET_TEST_DB_URL`` is not set; the others still run.

The project configures pytest in ``pyproject.toml`` under
``[tool.pytest.ini_options]``. The relevant settings are::

    [tool.pytest.ini_options]
    testpaths = ["tests"]
    python_files = ["test_*.py", "*_test.py"]
    # The tests import shared models and helpers as the "tests" package
    pythonpath = ["."]
    addopts = "-ra -q --strict-markers"
    markers = [
        "slow: marks tests as slow (deselect with '-m \"not slow\"')",
        "integration: marks tests as integration tests",
    ]

Because ``testpaths`` is set to ``tests``, a bare ``pytest`` invocation
collects only the ``tests/`` directory. ``--strict-markers`` means every
marker must be declared in ``markers`` (above) or collection fails, so use the
declared markers rather than inventing new ones.

Two markers are available:

``slow``
  Mark long-running tests. Deselect them with ``pytest -m "not slow"``.

``integration``
  Mark integration tests. Run only these with ``pytest -m integration``.

.. code-block:: python

    import pytest


    @pytest.mark.slow
    def test_expensive_operation(): ...


    @pytest.mark.integration
    def test_full_request_cycle(app): ...

Coverage is available through ``pytest-cov`` (installed by both the ``test``
and ``dev`` extras)::

    uv run --locked pytest --cov=tet --cov-report=term-missing

Fixtures of Tet's Own Suite
===========================

Tet's ``tests/conftest.py`` builds a real application on PostgreSQL with
``tet.security`` included, using the models in ``tests/models/accounts.py``:

``database_url``
  The value of ``TET_TEST_DB_URL`` (session-scoped).

``db_engine``
  An engine for that database, with the tables created.

``pyramid_config``
  A Configurator with ``tet.sqlalchemy.simple``, ``pyramid_tm`` and
  ``tet.security.authentication`` set up; its ``jwk_resolver`` returns a key
  generated per test session (the ``jwt_signing_key`` fixture).

``pyramid_app`` and ``pyramid_request``
  The WSGI application, and a request bound to it.

``db_session``
  The request's ``Session``, inside the request's transaction.

Fixtures for Application Tests
==============================

Unit tests of an application's views and services rarely need a database.
These fixtures make a good start for the application's own
``tests/conftest.py``; the examples below use them:

``pyramid_config``
  A real :class:`pyramid.config.Configurator` with ``config.begin()`` already
  called; ``config.end()`` runs automatically on teardown. Use it to test
  ``includeme`` functions and configuration directives.

``pyramid_request``
  A :class:`pyramid.testing.DummyRequest` whose ``registry`` attribute is a
  :class:`unittest.mock.Mock`.

``pyramid_request_with_json``
  Like ``pyramid_request`` but with ``request.json_body`` set to an empty
  ``dict``.

``mock_db_session``
  A :class:`unittest.mock.Mock` with ``scalars``, ``execute``, ``get``,
  ``add``, ``commit``, ``rollback`` and ``flush`` attributes pre-created as
  mocks.

.. code-block:: python

    # tests/conftest.py of your application
    from unittest.mock import Mock

    import pytest
    from pyramid import testing
    from tet.config import Configurator


    @pytest.fixture
    def pyramid_config():
        config = Configurator()
        config.begin()
        yield config
        config.end()


    @pytest.fixture
    def pyramid_request():
        request = testing.DummyRequest()
        request.registry = Mock()
        return request


    @pytest.fixture
    def mock_db_session():
        session = Mock()
        session.scalars = Mock()
        session.execute = Mock()
        session.get = Mock()
        session.add = Mock()
        session.commit = Mock()
        session.rollback = Mock()
        session.flush = Mock()
        return session

Testing ``includeme`` Functions
===============================

Most Tet modules expose an ``includeme(config)`` entry point. The
``pyramid_config`` fixture above makes these easy to exercise. For example, the
CSRF module sets ``require_csrf=True``:

.. code-block:: python

    from unittest.mock import Mock

    from tet.security.csrf import includeme


    def test_includeme_sets_csrf_defaults(pyramid_config):
        pyramid_config.set_default_csrf_options = Mock()

        includeme(pyramid_config)

        pyramid_config.set_default_csrf_options.assert_called_once_with(require_csrf=True)

Testing Views
=============

A view class can be instantiated directly with a dummy request and its view
method called. Use the ``pyramid_request`` fixture rather than constructing a
request by hand:

.. code-block:: python

    # tests/test_views.py
    from myapp.views import HomeViews


    def test_home_view(pyramid_request):
        response = HomeViews(pyramid_request).home()
        assert response["message"] == "Hello, World!"

Views are thin and delegate to services, so a view test replaces the
``autowired`` service with a mock and checks the call. When a view reads JSON
from the request body, use ``pyramid_request_with_json`` and set the body
content you need:

.. code-block:: python

    from unittest.mock import Mock

    from myapp.views import ParrotApiViews


    def test_create_view(pyramid_request_with_json):
        pyramid_request_with_json.json_body = {"name": "Polly"}
        views = ParrotApiViews(pyramid_request_with_json)
        views.parrots = Mock()  # replaces the autowired ParrotService

        views.create()

        views.parrots.create.assert_called_once_with(name="Polly")

Testing the JSON Renderer
=========================

Tet's JSON renderer lives in :mod:`tet.renderers.json`. The public surface is:

``construct_default_renderer(renderer_factory=JSON, **renderer_args)``
  Builds a Pyramid :class:`pyramid.renderers.JSON` renderer pre-loaded with
  adapters for :class:`datetime.datetime`, :class:`datetime.date`,
  :class:`uuid.UUID`, and SQLAlchemy result rows
  (:class:`sqlalchemy.engine.Row`).

``hook_json_renderer(config, *, renderer, name="json")``
  Registers a renderer under a name and records it in the per-registry
  renderer registry.

``add_json_adapter(config, *, for_, adapter, renderer="json")``
  Adds a type adapter to a named, already-registered renderer.

``includeme(config)``
  Registers the default renderer and adds the ``add_json_renderer`` and
  ``add_json_adapter`` directives.

Note that ``construct_default_renderer`` returns a Pyramid ``JSON`` renderer
*factory* instance. It is not a plain callable that turns data into a string;
to actually render, Pyramid calls it with renderer ``info`` to obtain the
render function. The simplest way to test serialization is therefore to test
the adapters and helpers directly, or to register the renderer on a
configurator. To check that the default adapters are present:

.. code-block:: python

    # tests/test_renderers_json.py
    from tet.renderers.json import construct_default_renderer


    def test_default_renderer_constructs():
        renderer = construct_default_renderer()
        # It is a Pyramid JSON renderer factory instance with adapters added.
        assert renderer is not None

To test the configuration directives, use ``pyramid_config`` and inspect the
per-registry renderer registry that ``hook_json_renderer`` maintains:

.. code-block:: python

    from unittest.mock import Mock

    from tet.renderers.json import hook_json_renderer


    def test_hook_json_renderer_default_name(pyramid_config):
        renderer = Mock()
        pyramid_config.add_renderer = Mock()
        pyramid_config.registry.tet_json_renderers = {}

        hook_json_renderer(pyramid_config, renderer=renderer)

        pyramid_config.add_renderer.assert_called_once_with("json", renderer)
        assert pyramid_config.registry.tet_json_renderers["json"] is renderer

Testing Safe JSON Serialization
===============================

:func:`tet.util.json.js_safe_dumps` escapes characters that are dangerous
inside inline ``<script>`` blocks. Unlike the renderer above, it *is* a plain
callable that returns a string:

.. code-block:: python

    # tests/test_util_json.py
    from tet.util.json import js_safe_dumps


    def test_escapes_less_than():
        result = js_safe_dumps("test<script>")
        assert result == '"test\\u003cscript\\u003e"'
        assert "<" not in result
        assert ">" not in result

The ``<``, ``>`` and ``/`` characters are escaped to their ``\uXXXX`` forms,
so the output is safe to embed directly in HTML.

Testing the SQLAlchemy Root Factory
===================================

:class:`tet.sqlalchemy.factory.SQLARootFactory` converts SQLAlchemy lookup
exceptions into :class:`KeyError`. It can be tested with the
``pyramid_request`` fixture and a mocked ``supplier`` method, mirroring the
real test suite:

.. code-block:: python

    # tests/test_sqlalchemy_factory.py
    from unittest.mock import Mock

    import pytest
    from sqlalchemy.orm.exc import NoResultFound

    from tet.sqlalchemy.factory import SQLARootFactory


    def test_getitem_success(pyramid_request):
        factory = SQLARootFactory(pyramid_request)
        expected = Mock()
        factory.supplier = Mock(return_value=expected)

        assert factory["test_id"] is expected
        factory.supplier.assert_called_once_with("test_id")


    def test_getitem_raises_keyerror_on_noresult(pyramid_request):
        factory = SQLARootFactory(pyramid_request)
        factory.supplier = Mock(side_effect=NoResultFound("No result found"))

        with pytest.raises(KeyError) as exc_info:
            _ = factory["missing_id"]

        # NoResultFound is preserved as the cause of the KeyError.
        assert isinstance(exc_info.value.__cause__, NoResultFound)

The factory also converts :class:`sqlalchemy.orm.exc.MultipleResultsFound` and
:class:`sqlalchemy.exc.DataError` into ``KeyError`` in the same way.

Testing with a Real Database
============================

The ``mock_db_session`` fixture above is enough for unit tests that only
need to assert how a session is used. When you need real persistence, define
your own SQLAlchemy fixtures in your application's ``conftest.py``. Test
against PostgreSQL, never SQLite: point ``TEST_DATABASE_URL`` at a throwaway
database. Each test runs in a transaction that is rolled back afterwards;
``create_savepoint`` lets the code under test call ``commit()`` without ending
that outer transaction:

.. code-block:: python

    # conftest.py (in your application)
    import os

    import pytest
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from myapp.models import Base


    @pytest.fixture(scope="session")
    def engine():
        engine = create_engine(os.environ["TEST_DATABASE_URL"])
        Base.metadata.create_all(engine)
        yield engine
        Base.metadata.drop_all(engine)
        engine.dispose()


    @pytest.fixture
    def dbsession(engine):
        with engine.connect() as connection:
            transaction = connection.begin()
            session = Session(bind=connection, join_transaction_mode="create_savepoint")
            yield session
            session.close()
            transaction.rollback()

Integration Testing with WebTest
================================

For full request/response cycles, build your WSGI application and wrap it in a
`WebTest <https://docs.pylonsproject.org/projects/webtest/>`_ ``TestApp``.
WebTest is not a dependency of Tet, so add it to your own test dependencies
(``uv add --dev webtest``). The application reads its database URL from
``DATABASE_URL``; point it at the test database while the app is built:

.. code-block:: python

    # conftest.py (in your application)
    import os

    import pytest
    from webtest import TestApp

    from myapp import main


    @pytest.fixture(scope="session")
    def app():
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
            yield TestApp(main({}))


    # test_integration.py
    import pytest


    @pytest.mark.integration
    def test_home_page(app):
        response = app.get("/")
        assert response.status_code == 200

Mock Testing
============

Use :mod:`unittest.mock` to isolate views and services from their
dependencies. The ``mock_db_session`` fixture provides a ready-made mocked
session; a service resolves its ``autowired(Session)`` through
``request.find_service``, so stub that:

.. code-block:: python

    from unittest.mock import Mock

    from myapp.services import UserAccountService


    def test_service_lists_users(pyramid_request, mock_db_session):
        mock_db_session.scalars.return_value.all.return_value = [
            Mock(id=1, username="polly"),
            Mock(id=2, username="joey"),
        ]
        pyramid_request.find_service = Mock(return_value=mock_db_session)

        users = UserAccountService(request=pyramid_request).list_all()
        assert len(users) == 2

Patch external calls at the point where they are used:

.. code-block:: python

    from unittest.mock import patch


    @patch("myapp.services.external_api_call")
    def test_external_service(mock_api_call):
        mock_api_call.return_value = {"status": "success"}

        from myapp.services import process_external_data

        result = process_external_data("test_data")
        assert result["status"] == "success"
        mock_api_call.assert_called_once_with("test_data")

Test Organization
=================

The Tet test suite keeps its tests in ``tests/`` at the repository root, with
module names that mirror the package layout, for example::

    tests/
    ├── conftest.py                      # Shared fixtures (PostgreSQL app)
    ├── models/
    │   └── accounts.py                  # Models the security tests use
    ├── services/
    │   └── security/
    │       ├── conftest.py
    │       ├── test_authentication.py   # tests src/tet/security/authentication.py
    │       └── test_auth_events.py
    ├── test_public_api.py               # every public name still importable
    ├── test_renderers_json.py
    ├── test_security_csrf.py
    ├── test_sqlalchemy_factory.py
    ├── test_util_clock.py
    └── test_util_crypt.py

Tests are grouped into classes (``class TestSomething:``) with descriptive
method names. Because ``python_files`` is ``["test_*.py", "*_test.py"]``, both
``test_foo.py`` and ``foo_test.py`` are collected.

Continuous Integration
======================

A minimal GitHub Actions workflow that installs the locked test
dependencies and runs the suite against PostgreSQL across the supported
Python versions. Every action is pinned to a full commit SHA, the tools and
Python versions are exact, and the database image has a tag and a digest:

.. code-block:: yaml

    # .github/workflows/test.yml
    name: Tests

    on: [push, pull_request]

    permissions:
      contents: read

    jobs:
      test:
        runs-on: ubuntu-24.04
        strategy:
          matrix:
            python-version:
              - "3.10.22"
              - "3.11.18"
              - "3.12.16"
              - "3.13.18"
              - "3.14.10"
              - "3.15.2"
        services:
          postgres:
            image: postgres:18@sha256:74935e72241653ca55e0414067e6d8763aceb8a810eb51b452253ec3dcfc4336
            env:
              POSTGRES_HOST_AUTH_METHOD: trust
            ports:
              - 5432:5432
            options: >-
              --health-cmd pg_isready
              --health-interval 5s
              --health-timeout 5s
              --health-retries 10
        env:
          TEST_DATABASE_URL: postgresql+psycopg://postgres@localhost:5432/postgres

        steps:
          - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1  # v7.0.1
            with:
              persist-credentials: false
          - uses: astral-sh/setup-uv@1db35dd8eee11c5894872e0b383ae6c406cf738d  # v10.4.0
            with:
              version: "0.13.9"
              python-version: ${{ matrix.python-version }}
          - run: uv sync --locked --extra test
          - run: uv run --locked pytest

Best Practices
==============

**Share fixtures through conftest.py**
  Define ``pyramid_config``, ``pyramid_request`` and ``mock_db_session`` once
  in ``conftest.py`` rather than in every test module.

**Respect strict markers**
  Only ``slow`` and ``integration`` are declared. With ``--strict-markers`` an
  undeclared marker fails collection; declare new markers in ``pyproject.toml``
  before using them.

**Test the public API**
  Import from documented entry points such as
  :func:`tet.util.json.js_safe_dumps` and
  :class:`tet.sqlalchemy.factory.SQLARootFactory`.

**Test edge cases**
  Cover error conditions explicitly, for example the ``KeyError`` conversion in
  ``SQLARootFactory``.

**Keep tests independent**
  Each test should run on its own; the function-scoped fixtures help enforce
  this.

**Measure coverage**
  Use ``uv run --locked pytest --cov=tet`` (via ``pytest-cov``) to find
  untested code paths.
