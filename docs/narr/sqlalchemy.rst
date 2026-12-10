======================
SQLAlchemy Integration
======================

Tet provides enhanced SQLAlchemy integration with a custom traversal root
factory, a simple session/transaction setup keyed on the ``pyramid_di``
service registry, and a password-hashing mixin for user models.

These features target Tet 0.6, SQLAlchemy 2.0 and Python 3.10+.
``tet.sqlalchemy.simple`` also needs ``pyramid_tm`` and ``zope.sqlalchemy``;
install them with Tet's ``sqlalchemy`` extra::

    uv add "tet[sqlalchemy]"

The examples on this page use this model, written in the SQLAlchemy 2.0
declarative style. Table names are singular: a table is named for what one
row is.

.. code-block:: python

    from sqlalchemy import MetaData, String
    from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
    from tet.sqlalchemy.simple import DEFAULT_NAMING_CONVENTION


    class Base(DeclarativeBase):
        # Alembic-friendly constraint names
        metadata = MetaData(naming_convention=DEFAULT_NAMING_CONVENTION)


    class Parrot(Base):
        __tablename__ = "parrot"

        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(String(100), unique=True)
        species: Mapped[str] = mapped_column(String(100), default="Norwegian Blue")
        alive: Mapped[bool]

Root Factories
==============

Tet's ``SQLARootFactory`` provides a robust foundation for traversal-based
applications by turning common SQLAlchemy lookup failures into ``KeyError``.

Basic Root Factory
------------------

``SQLARootFactory`` is a base class whose ``__getitem__`` delegates to a
``supplier`` method that you implement. The constructor takes the current
request, which is stored as ``self.request``:

.. code-block:: python

    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from tet.sqlalchemy.factory import SQLARootFactory


    class ParrotFactory(SQLARootFactory):
        def supplier(self, item):
            """Override this method to provide object lookup logic."""
            session = self.request.find_service(Session)
            return session.scalars(select(Parrot).where(Parrot.name == item)).one()

When ``supplier`` raises ``MultipleResultsFound``, ``NoResultFound``, or
``DataError``, ``SQLARootFactory.__getitem__`` re-raises it as
``KeyError(item)`` (with the original exception chained via ``from``). You do
not need to catch these exceptions yourself.

Using the Root Factory
----------------------

Register your factory with a route (or as the global root factory). A route
pattern needs ``*traverse``: with a plain placeholder such as ``{name}``,
Pyramid does not traverse, so ``supplier`` is never called and the context is
the factory itself.

.. code-block:: python

    from tet.config import Configurator


    def main():
        with Configurator() as config:
            # As a per-route factory
            config.add_route("parrot", "/parrot/*traverse", factory=ParrotFactory)

            # Or as the global traversal root factory
            config.set_root_factory(ParrotFactory)

            return config.make_wsgi_app()

A view on that route gets the ``Parrot`` as its context.

Exception Handling
------------------

``SQLARootFactory`` automatically converts these SQLAlchemy exceptions to
``KeyError``:

* ``sqlalchemy.orm.exc.NoResultFound``: when a query returns no results
* ``sqlalchemy.orm.exc.MultipleResultsFound``: when ``one()`` finds multiple
  rows
* ``sqlalchemy.exc.DataError``: when there is a data-related SQL error (for
  example an invalid value passed to the database)

Because Pyramid traversal treats ``KeyError`` as "not found", this conversion
yields a clean HTTP 404 response instead of exposing a SQL error to the user.

Advanced Root Factory Example
-----------------------------

A more sophisticated factory dispatching on the key shape. Note that you only
need to handle exceptions that are *not* already mapped (for example
``ValueError`` from ``uuid.UUID()``); turn those into ``KeyError`` so a
malformed key is a 404. The SQLAlchemy lookup exceptions are mapped for you:

.. code-block:: python

    import re
    import uuid

    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from tet.sqlalchemy.factory import SQLARootFactory


    class ArticleRoot(SQLARootFactory):
        def supplier(self, item):
            session = self.request.find_service(Session)

            if re.fullmatch(r"[0-9]+", item):
                # Numeric primary key
                query = select(Article).where(Article.id == int(item))
            elif re.fullmatch(r"[a-f0-9-]{36}", item):
                # UUID; a malformed one becomes a 404
                try:
                    public_id = uuid.UUID(item)
                except ValueError:
                    raise KeyError(item) from None
                query = select(Article).where(Article.public_id == public_id)
            else:
                # Fall back to slug lookup
                query = select(Article).where(Article.slug == item)

            return session.scalars(query).one()

Session Management
==================

Tet provides session and transaction management through the
``tet.sqlalchemy.simple`` module.

Tet's SQLAlchemy Simple Integration
-----------------------------------

Including ``tet.sqlalchemy.simple`` adds a ``setup_sqlalchemy`` directive and
wires up dependency injection and transaction management. The ``includeme``
performs an availability check for ``sqlalchemy`` (raising ``RuntimeError`` if
it cannot be imported), includes ``pyramid_di`` and ``pyramid_tm``, and sets
``tm.manager_hook`` to ``pyramid_tm.explicit_manager``. The database URL comes
from the environment, never from an ``.ini`` file:

.. code-block:: python

    import os

    from tet.config import application_factory, ALL_FEATURES


    @application_factory(included_features=ALL_FEATURES)
    def main(config):
        # Adds the setup_sqlalchemy directive and includes
        # pyramid_di and pyramid_tm
        config.include("tet.sqlalchemy.simple")

        config.add_settings({"sqlalchemy.url": os.environ["DATABASE_URL"]})

        # Build the engine from settings (sqlalchemy.* by default) and
        # register the request-scoped session service
        config.setup_sqlalchemy()

        # Services are registered by scan_services(); scan() finds views
        config.scan_services("myapp.services")
        config.scan()

The ``Base`` class above uses ``DEFAULT_NAMING_CONVENTION``, an Alembic-friendly
naming convention, so autogenerated constraint names (``pk_parrot``,
``uq_parrot_name``) are stable across database backends.
``tet.sqlalchemy.simple.declarative_base()``, which built a legacy base with
the same convention, is deprecated; subclass ``DeclarativeBase`` instead.

The ``setup_sqlalchemy`` Directive
----------------------------------

``setup_sqlalchemy`` is registered as a configurator directive. Its
keyword-only parameters are:

``settings``
  Optional settings dictionary used to build the engine. If omitted, the
  registry settings are used. Mutually exclusive with ``engine``.

``prefix``
  Settings key prefix passed to ``engine_from_config`` (default
  ``"sqlalchemy."``).

``engine``
  An existing SQLAlchemy ``Engine`` to bind the session factory to. Mutually
  exclusive with ``settings``; supplying both raises ``ValueError``.

``name``
  An optional alternate name under which to register the session service
  (useful for binding more than one database). Defaults to ``""``.

Internally ``setup_sqlalchemy``:

* builds (or accepts) the engine and configures a ``sessionmaker`` bound to it;
* registers a request-scoped service factory for the ``sqlalchemy.orm.Session``
  type (via ``config.register_service_factory``), which returns a transaction-
  managed session built with ``get_tm_session(session_factory, request.tm)``;
* registers a ``scoped_session`` under the name
  ``"scoped_session"`` (or ``"scoped_session:<name>"`` when ``name`` is given);
* defers ``sqlalchemy.orm.configure_mappers`` via a config action.

Call ``setup_sqlalchemy`` *after* importing all of your model modules so the
mappers are fully populated.

Transaction-managed Sessions
----------------------------

``get_tm_session(session_factory, transaction_manager)`` creates a session and
hooks it to a transaction manager. It imports ``zope.sqlalchemy`` lazily (so
the dependency is only required when this function actually runs) and calls
``zope.sqlalchemy.register(dbsession, transaction_manager=...)``.

Inside a request, ``setup_sqlalchemy`` passes ``request.tm`` (provided by
``pyramid_tm``) as the transaction manager, so commits and rollbacks are tied
to the request lifecycle automatically.

In scripts, where there is no ``pyramid_tm`` request, wrap the session in a
transaction manager yourself:

.. code-block:: python

    import transaction
    from tet.sqlalchemy.simple import get_tm_session

    with transaction.manager:
        dbsession = get_tm_session(session_factory, transaction.manager)
        # ... use dbsession ...

Using the Session
-----------------

The session is registered as a ``pyramid_di`` service keyed on the
``sqlalchemy.orm.Session`` type. Queries and writes belong in a service, which
gets the session with ``autowired``:

.. code-block:: python

    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from tet.services import RequestScopedBaseService, autowired, service


    @service()
    class ParrotService(RequestScopedBaseService):
        # Resolved from the request-scoped Session service
        db_session = autowired(Session)

        def list_alive(self):
            return self.db_session.scalars(select(Parrot).where(Parrot.alive)).all()

Views stay thin and call the service:

.. code-block:: python

    from tet.services import autowired
    from tet.view import ServiceViews, view_config


    class ParrotViews(ServiceViews):
        parrots = autowired(ParrotService)

        @view_config(route_name="parrot_list", renderer="json")
        def list_alive(self):
            return {"parrots": self.parrots.list_alive()}

Register services with ``config.scan_services("myapp.services")``; a plain
``config.scan()`` does not register them. Where ``autowired`` is not available,
such as in root factories and scripts, resolve the session with
``request.find_service(Session)``.

If you registered a named database (``setup_sqlalchemy(name="reports")``), pass
the same name when resolving: ``autowired(Session, name="reports")`` or
``request.find_service(Session, name="reports")``.

Automatic Features
------------------

When you include ``tet.sqlalchemy.simple`` and call
``config.setup_sqlalchemy()``, you get:

**Dependency Injection (pyramid_di)**
  The session is registered as a request-scoped service keyed on the
  ``Session`` type, resolvable via ``autowired`` or ``find_service``.

**Transaction Management (pyramid_tm)**
  ``pyramid_tm`` is included and configured with the
  ``pyramid_tm.explicit_manager`` hook. The session is joined to
  ``request.tm`` via ``zope.sqlalchemy``, so the transaction is committed on a
  successful response and aborted when an exception propagates -- no manual
  commit or rollback needed.

Password Hashing
================

``tet.sqlalchemy.password`` provides ``UserPasswordMixin``, a mixin for user
models that stores a hashed password and verifies plaintext against it. It
delegates hashing and verification to ``tet.util.crypt`` (``crypt`` and
``verify``, using passlib's ``sha256_crypt``).

The mixin defines a ``_password`` column (named ``password`` in the database,
typed ``sqlalchemy.Unicode``, nullable) and exposes it through a ``password``
synonym property: assigning to ``password`` hashes the value, and reading it
returns the stored hash.

.. code-block:: python

    from sqlalchemy import String
    from sqlalchemy.orm import Mapped, mapped_column
    from tet.sqlalchemy.password import UserPasswordMixin


    class UserAccount(UserPasswordMixin, Base):
        __tablename__ = "user_account"  # "user" is reserved in PostgreSQL

        id: Mapped[int] = mapped_column(primary_key=True)
        username: Mapped[str] = mapped_column(String(100), unique=True)

Using the mixin:

.. code-block:: python

    user = UserAccount(username="john")
    user.password = "secret123"  # hashed automatically on assignment

    user.password  # -> the stored hash, not the plaintext

    if user.validate_password("secret123"):
        print("Password correct!")

``validate_password(password)`` returns ``False`` when no password has been set
(the stored hash is ``None``), and otherwise returns the result of
``tet.util.crypt.verify``.

The mixin also works on a model whose base is ``MappedAsDataclass``. The hash
is not a dataclass field there: it is neither an argument of the generated
``__init__()`` nor part of ``repr()``. Set the password by assignment, as
above.

Model Serialization
===================

Tet's JSON renderer can serialize SQLAlchemy model objects. See the JSON
renderer documentation for full details; the patterns below summarize the two
common approaches.

Custom ``__json__`` Method
--------------------------

.. code-block:: python

    from datetime import datetime

    from sqlalchemy import DateTime, String
    from sqlalchemy.orm import Mapped, mapped_column


    class UserAccount(Base):
        __tablename__ = "user_account"

        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(String(50))
        email: Mapped[str] = mapped_column(String(100))
        created: Mapped[datetime] = mapped_column(DateTime(timezone=True))

        def __json__(self, request):
            return {
                "id": self.id,
                "name": self.name,
                "email": self.email,
                "created": self.created,  # datetime handled by Tet's renderer
            }

JSON Adapter
------------

.. code-block:: python

    from tet.config import Configurator


    def user_account_adapter(user, request):
        return {
            "id": user.id,
            "name": user.name,
            "email": user.email,
            "created": user.created,
        }


    def main():
        with Configurator() as config:
            config.include("tet.renderers.json")
            config.add_json_adapter(for_=UserAccount, adapter=user_account_adapter)

            return config.make_wsgi_app()

Query Result Handling
---------------------

Tet's JSON renderer also handles SQLAlchemy result rows
(``sqlalchemy.engine.Row``), rendering each as an object keyed by column
label, so column-projection queries can be returned directly:

.. code-block:: python

    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from tet.services import RequestScopedBaseService, autowired, service
    from tet.view import ServiceViews, view_config


    @service()
    class UserAccountService(RequestScopedBaseService):
        db_session = autowired(Session)

        def summaries(self):
            query = select(UserAccount.name, UserAccount.email)
            return self.db_session.execute(query).all()


    class UserAccountViews(ServiceViews):
        users = autowired(UserAccountService)

        @view_config(route_name="user_account_summary", renderer="json")
        def summary(self):
            # Each row renders as {"name": ..., "email": ...}
            return {"users": self.users.summaries()}

Testing with Databases
======================

Testing Patterns
----------------

Use pytest fixtures for database testing against a real PostgreSQL database,
never SQLite: applications depend on PostgreSQL behaviour and types such as
JSONB. Point ``TEST_DATABASE_URL`` at a throwaway database. Each test runs in
a transaction that is rolled back afterwards; ``create_savepoint`` lets the
code under test call ``commit()`` without ending that outer transaction:

.. code-block:: python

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

Testing Root Factories
----------------------

Because the factory resolves its session via ``request.find_service(Session)``,
mock ``find_service`` accordingly:

.. code-block:: python

    import pytest
    from unittest.mock import Mock

    from myapp.models import Parrot
    from myapp.root import ParrotFactory


    def test_root_factory_success(dbsession):
        parrot = Parrot(name="Polly", alive=False)
        dbsession.add(parrot)
        dbsession.commit()

        request = Mock()
        request.find_service.return_value = dbsession

        root = ParrotFactory(request)
        assert root["Polly"] == parrot


    def test_root_factory_not_found(dbsession):
        request = Mock()
        request.find_service.return_value = dbsession

        root = ParrotFactory(request)
        with pytest.raises(KeyError):
            root["Nobody"]

Best Practices
==============

**Use the Registered Session Service**
  Get the session with ``autowired(Session)`` in services (or
  ``request.find_service(Session)`` in root factories and scripts) rather than
  creating ad-hoc sessions, so it participates in the request transaction.

**Keep Views Thin**
  Queries and writes belong in services; views read the request, call a
  service and return.

**Let the Factory Map Exceptions**
  Use ``SQLARootFactory`` and let it convert ``NoResultFound``,
  ``MultipleResultsFound``, and ``DataError`` into ``KeyError`` / 404.

**Implement Custom Serialization**
  Use ``__json__`` methods or JSON adapters for model serialization.

**Rely on pyramid_tm**
  Let ``pyramid_tm`` and ``zope.sqlalchemy`` manage commit/rollback; avoid
  manual transaction control inside views and services.

**Test Database Code**
  Test against PostgreSQL, never SQLite, with fixtures that roll back.

Security Considerations
=======================

**Parameterized Queries**
  The SQLAlchemy ORM uses parameterized queries, preventing SQL injection.

**Input Validation**
  Validate input before using it in queries; the factory's ``DataError``
  mapping is a safety net, not a substitute for validation.

**Sensitive Data**
  Never serialize the ``password`` hash (or other secrets) into JSON output.

**Database Permissions and Transport**
  Use least-privilege database users and SSL/TLS connections in production.
