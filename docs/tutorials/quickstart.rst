==========
Quickstart
==========

This tutorial will guide you through creating your first Tet application from scratch.

Installation
============

Create a project and add Tet to it with `uv <https://docs.astral.sh/uv/>`_::

    uv init myapp
    cd myapp
    uv add tet tonnikala

Tet brings Pyramid, pyramid_di and SQLAlchemy with it. The Tonnikala template
engine is a separate package; this tutorial includes ``ALL_FEATURES``, whose
Tonnikala renderer needs it. ``uv add`` records each dependency in
``pyproject.toml`` and pins it in ``uv.lock``.

Creating Your First Application
===============================

Let's create a simple web application using Tet's enhanced features.

Basic Application Structure
---------------------------

You *can* keep an entire Tet application in a single module -- it is the
quickest way to get a feel for the framework, and this tutorial does exactly
that to keep each step short. A single file is perfectly fine for spikes,
examples, and very small services.

For anything you intend to maintain, though, organise the application as a
Python **package** instead of a single file or one growing module. A package
gives you a place for each concern (models, views, services, templates,
migrations, tests) and makes ``config.scan()`` and asset specifications such as
``"myapp:templates/home.tk"`` resolve cleanly. A typical layout looks like:

.. code-block:: text

    myapp/
        myapp/
            __init__.py        # main() application factory
            models.py          # or a models/ package
            views.py           # or a views/ package
            services.py
            templates/
                home.tk
            static/
        development.ini
        pyproject.toml
        tests/

The examples below use a flat ``app.py``/``models.py`` for brevity; when you
move to a package, the same code lives in ``myapp/__init__.py``,
``myapp/models.py`` and so on, and you start the app through the ``.ini`` file
with ``pserve`` rather than a ``__main__`` block.

Create a new directory for your project and add the following files:

**app.py**

.. code-block:: python

    from pyramid.response import Response
    from tet.config import ALL_FEATURES, application_factory
    from tet.view import ServiceViews, view_config


    class HomeViews(ServiceViews):
        @view_config(route_name="home")
        def hello_world(self):
            return Response("Hello, Tet!")

        @view_config(route_name="api", renderer="json")
        def json_api(self):
            return {
                "message": "Hello from Tet API!",
                "features": ["CSRF Protection", "Safe JSON", "Enhanced Auth"],
            }


    @application_factory(included_features=ALL_FEATURES)
    def main(config):
        """Tet application factory."""
        # Add routes
        config.add_route("home", "/")
        config.add_route("api", "/api")

        # Register the @view_config views in this module
        config.scan()


    if __name__ == "__main__":
        from wsgiref.simple_server import make_server

        app = main({})  # Empty global_config
        # Listen on loopback only: a development server is not for the network
        server = make_server("127.0.0.1", 6543, app)
        print("Server running on http://localhost:6543")
        server.serve_forever()

Views are methods of a ``ServiceViews`` class; ``config.scan()`` finds their
``@view_config`` decorators. Run your application::

    uv run python app.py

Visit http://localhost:6543 to see your application running!

Adding Database Support
=======================

Let's enhance our application with database support using SQLAlchemy and
PostgreSQL. Add the PostgreSQL driver and Tet's ``sqlalchemy`` extra, which
brings the transaction packages ``tet.sqlalchemy.simple`` uses. Point
``DATABASE_URL`` at an existing PostgreSQL database, and generate a key for
signing the session cookie, which holds the CSRF token::

    uv add "tet[sqlalchemy]" "psycopg[binary]"
    export DATABASE_URL=postgresql+psycopg://localhost/tutorial
    export SESSION_SECRET="$(uv run python -c 'import secrets; print(secrets.token_urlsafe(32))')"

**models.py**

.. code-block:: python

    from datetime import datetime, timezone

    from sqlalchemy import DateTime, MetaData, String
    from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
    from tet.sqlalchemy.simple import DEFAULT_NAMING_CONVENTION


    class Base(DeclarativeBase):
        metadata = MetaData(naming_convention=DEFAULT_NAMING_CONVENTION)


    class UserAccount(Base):
        __tablename__ = "user_account"

        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(String(50))
        email: Mapped[str] = mapped_column(String(100), unique=True)
        created: Mapped[datetime] = mapped_column(
            DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
        )

        def __json__(self, request):
            """JSON serialization for Tet's JSON renderer."""
            return {
                "id": self.id,
                "name": self.name,
                "email": self.email,
                "created": self.created,  # Automatically converted by Tet
            }

Table names are singular, named for what one row is; ``user`` itself is a
reserved word in PostgreSQL, hence ``user_account``.

**create_tables.py**

.. code-block:: python

    import os

    from sqlalchemy import create_engine

    from models import Base

    engine = create_engine(os.environ["DATABASE_URL"])
    Base.metadata.create_all(engine)

Run it once with ``uv run python create_tables.py``. A real application manages
its schema with Alembic migrations instead; see the :doc:`database_tutorial`.

**services.py**

The business logic lives in a service. Views stay thin: they read the request,
call the service and return.

.. code-block:: python

    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from tet.services import RequestScopedBaseService, autowired, service

    from models import UserAccount


    @service()
    class UserAccountService(RequestScopedBaseService):
        # The request's database session, injected by Tet
        db_session = autowired(Session)

        def create(self, name, email):
            user = UserAccount(name=name, email=email)
            self.db_session.add(user)
            self.db_session.flush()  # assigns user.id
            return user

        def list_all(self):
            return self.db_session.scalars(
                select(UserAccount).order_by(UserAccount.id)
            ).all()

**Enhanced app.py**

.. code-block:: python

    import os

    from pyramid.response import Response
    from pyramid.session import SignedCookieSessionFactory
    from tet.config import ALL_FEATURES, application_factory
    from tet.services import autowired
    from tet.view import ServiceViews, view_config

    import models  # noqa: F401  (import every model before setup_sqlalchemy)
    from services import UserAccountService


    class HomeViews(ServiceViews):
        @view_config(route_name="home")
        def hello_world(self):
            return Response("Hello, Tet!")


    class UserAccountViews(ServiceViews):
        """User management views."""

        users = autowired(UserAccountService)

        @view_config(route_name="create_user", request_method="POST", renderer="json")
        def create_user(self):
            data = self.request.json_body
            user = self.users.create(name=data["name"], email=data["email"])
            # No need to commit - pyramid_tm commits when the view returns
            return {"message": "User created", "user": user}

        @view_config(route_name="list_users", renderer="json")
        def list_users(self):
            return {"users": self.users.list_all()}


    @application_factory(included_features=ALL_FEATURES)
    def main(config):
        """Tet application factory with database support."""
        # Request-scoped sessions, committed or rolled back by pyramid_tm
        config.include("tet.sqlalchemy.simple")
        config.add_settings({"sqlalchemy.url": os.environ["DATABASE_URL"]})
        config.setup_sqlalchemy()

        # The CSRF check of security.csrf keeps its token in the session
        config.set_session_factory(
            SignedCookieSessionFactory(
                os.environ["SESSION_SECRET"], httponly=True, samesite="Strict"
            )
        )

        # Routes
        config.add_route("home", "/")
        config.add_route("create_user", "/users/create")
        config.add_route("list_users", "/users")

        # Services need scan_services(); config.scan() registers only the views
        config.scan_services("services")
        config.scan()


    if __name__ == "__main__":
        from wsgiref.simple_server import make_server

        app = main({})
        server = make_server("127.0.0.1", 6543, app)
        print("Server running on http://localhost:6543")
        server.serve_forever()

Adding Security Features
========================

Let's add some security features to our application.

**Enhanced Views with CSRF Protection**

The ``security.csrf`` feature checks the CSRF token of every POST before the
view runs, and rejects a missing or wrong token with a 400 response. Clients
send the token in the ``X-CSRF-Token`` header; the template below puts it in a
``<meta>`` tag for them. The view itself only checks its input:

.. code-block:: python

    from pyramid.httpexceptions import HTTPBadRequest
    from tet.services import autowired
    from tet.view import ServiceViews, view_config

    from services import UserAccountService


    class UserAccountViews(ServiceViews):
        users = autowired(UserAccountService)

        @view_config(route_name="create_user", request_method="POST", renderer="json")
        def create_user(self):
            # The CSRF token has already been checked at this point
            name = self.request.json_body.get("name")
            email = self.request.json_body.get("email")

            if not name or not email:
                raise HTTPBadRequest("Name and email are required")

            user = self.users.create(name=name, email=email)
            return {"message": "User created successfully", "user": user}

**Safe JSON for Frontend**

Create a template that safely embeds JSON:

**templates/users.tk** (Tonnikala template)

.. code-block:: html

    <!DOCTYPE html>
    <html>
    <head>
        <title>Users</title>
        <meta name="csrf-token" content="$request.session.get_csrf_token()">
    </head>
    <body>
        <h1>Users</h1>
        <div id="users"></div>

        <script>
            // Safe JSON embedding using Tet's js_safe_dumps
            var users = $literal(users_json);

            // Display users
            var container = document.getElementById('users');
            users.forEach(function(user) {
                var div = document.createElement('div');
                div.textContent = user.name + ' (' + user.email + ')';
                container.appendChild(div);
            });
        </script>
    </body>
    </html>

**Updated view**

Add a ``users_page`` method to ``UserAccountViews``, and its route,
``config.add_route("users_page", "/users/page")``, to ``main()``. Tonnikala
looks templates up by the name as written, so the renderer names the module
next to the ``templates`` directory: ``app:templates/users.tk``.

.. code-block:: python

    from tet.util.json import js_safe_dumps


    class UserAccountViews(ServiceViews):
        users = autowired(UserAccountService)

        @view_config(route_name="users_page", renderer="app:templates/users.tk")
        def users_page(self):
            users = self.users.list_all()

            # Only the fields the page shows
            users_data = [{"name": user.name, "email": user.email} for user in users]

            # Safe JSON for template embedding
            return {"users_json": js_safe_dumps(users_data)}

Adding Testing
==============

Let's add some tests for our application. The logic is in the service, so
test the service, against a PostgreSQL test database. Each test runs in a
transaction that is rolled back afterwards.

**test_app.py**

.. code-block:: python

    import os

    import pytest
    from pyramid.testing import DummyRequest
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from models import Base
    from services import UserAccountService


    @pytest.fixture(scope="session")
    def engine():
        """Engine for the test database, with the tables created."""
        engine = create_engine(os.environ["TEST_DATABASE_URL"])
        Base.metadata.create_all(engine)
        yield engine
        Base.metadata.drop_all(engine)
        engine.dispose()


    @pytest.fixture
    def db_session(engine):
        """A session whose work is rolled back after each test."""
        with engine.connect() as connection:
            transaction = connection.begin()
            session = Session(bind=connection)
            yield session
            session.close()
            transaction.rollback()


    @pytest.fixture
    def users(db_session):
        """UserAccountService using the test session."""
        service = UserAccountService(request=DummyRequest())
        service.db_session = db_session
        return service


    def test_create_user(users):
        user = users.create(name="Test User", email="test@example.com")

        assert user.id is not None
        assert user.name == "Test User"


    def test_list_users(users):
        users.create(name="User 1", email="user1@example.com")
        users.create(name="User 2", email="user2@example.com")

        assert [user.name for user in users.list_all()] == ["User 1", "User 2"]

Add pytest and run the tests against a separate, empty test database::

    uv add --dev pytest
    export TEST_DATABASE_URL=postgresql+psycopg://localhost/tutorial_test
    uv run pytest test_app.py

Production Configuration
========================

For production deployment, create a proper configuration file.

**production.ini**

.. code-block:: ini

    [app:main]
    use = call:app:main

    # No database URL or secrets here: main() reads DATABASE_URL and
    # SESSION_SECRET from the environment.

    # Logging
    [loggers]
    keys = root, myapp

    [handlers]
    keys = console

    [formatters]
    keys = generic

    [logger_root]
    level = WARN
    handlers = console

    [logger_myapp]
    level = WARN
    handlers =
    qualname = myapp

    [handler_console]
    class = StreamHandler
    args = (sys.stderr,)
    level = NOTSET
    formatter = generic

    [formatter_generic]
    format = %(asctime)s %(levelname)-5.5s [%(name)s:%(lineno)s][%(funcName)s()] %(message)s

**wsgi.py** for production deployment

.. code-block:: python

    import os

    from pyramid.paster import get_app, setup_logging

    here = os.path.dirname(os.path.abspath(__file__))
    config_file = os.path.join(here, "production.ini")

    setup_logging(config_file)
    application = get_app(config_file, "main")

Production is served over HTTPS, so also pass ``secure=True`` to
``SignedCookieSessionFactory`` in ``main()``. Cookie flags are arguments of the
session factory; Tet reads no ``session.*`` settings.

Deploy with gunicorn::

    uv add gunicorn
    uv run gunicorn --bind 0.0.0.0:8000 wsgi:application

Next Steps
==========

Congratulations! You've created a complete Tet application with:

- Enhanced JSON rendering with automatic type conversion
- CSRF protection for security
- Database integration with SQLAlchemy and PostgreSQL
- Request-scoped services from ``tet.services``, with thin views
- Safe JSON embedding for frontend integration
- Basic testing setup

**What's Next?**

1. **Explore Security Features**: Learn more about Tet's authorization system
2. **Advanced JSON Handling**: Create custom JSON adapters for your types
3. **Database Patterns**: Use Tet's root factories for traversal-based applications
4. **Utility Modules**: Explore Tet's cryptography, path, and other utilities
5. **Testing**: Add comprehensive tests using Tet's testing patterns

Check out the other tutorials and narrative documentation for more advanced topics!
